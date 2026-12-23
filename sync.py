#!/usr/bin/env python3
"""Sync Crafty Controller Minecraft servers to Cloudflare DNS (SRV + A records).

Reads Crafty's SQLite database strictly in read-only mode (PRAGMA query_only=ON)
and keeps Cloudflare DNS records synchronized under `<slug>.<subzone>.<zone>`.
Only records tagged with `managed-by:crafty-dns-sync` in Cloudflare's record
comment field are ever modified or deleted.

A second Crafty that runs elsewhere (a home machine behind a relay) can be added
with HOME_CRAFTY_URL. It is read through Crafty's public status API, needs no
credentials, and its records carry their own tag, so neither side can touch the other.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import socket
import sqlite3
import struct
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANAGED_PREFIX = "managed-by:crafty-dns-sync"
HOME_PREFIX = f"{MANAGED_PREFIX}-home"
HEALTH_FILE = Path("/tmp/healthy")

CYRILLIC_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


@dataclass(frozen=True)
class CraftyServer:
    server_id: str
    server_name: str
    server_port: int
    server_type: str
    created: str


@dataclass(frozen=True)
class DesiredRecord:
    server_id: str
    server_name: str
    record_type: str  # "SRV" or "A"
    fqdn: str         # Full Cloudflare DNS record name
    display_addr: str # What players type in Minecraft
    port: int
    target: str       # Target hostname (SRV) or IPv4 (A)
    ttl: int
    comment: str

    def to_cf_payload(self) -> dict[str, Any]:
        if self.record_type == "SRV":
            return {
                "type": "SRV",
                "name": self.fqdn,
                "ttl": self.ttl,
                "comment": self.comment,
                "data": {
                    "priority": 0,
                    "weight": 5,
                    "port": self.port,
                    "target": self.target,
                },
            }
        return {
            "type": "A",
            "name": self.fqdn,
            "content": self.target,
            "ttl": self.ttl,
            "proxied": False,
            "comment": self.comment,
        }


def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def slugify_name(name: str, server_id: str) -> str:
    """Convert an arbitrary Crafty server name to a valid RFC 1035 DNS label."""
    lowered = name.strip().lower()
    translit = "".join(CYRILLIC_MAP.get(ch, ch) for ch in lowered)
    normalized = unicodedata.normalize("NFKD", translit)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug:
        short_id = re.sub(r"[^a-z0-9]", "", server_id.lower())[:6] or "srv"
        slug = f"mc-{short_id}"
    return slug[:63].rstrip("-")


def build_desired_records(
    servers: list[CraftyServer],
    zone_name: str,
    subzone: str,
    target_host: str,
    target_ip: str,
    ttl: int = 120,
    prefix: str = MANAGED_PREFIX,
) -> list[DesiredRecord]:
    """Compute desired Cloudflare DNS records with deterministic collision handling."""
    base_domain = f"{subzone}.{zone_name}".strip(".") if subzone else zone_name.strip(".")
    used_slugs: set[str] = set()
    desired: list[DesiredRecord] = []

    # Sort by creation date then server_id so older servers keep the clean slug
    ordered = sorted(servers, key=lambda s: (s.created or "", s.server_id))
    for srv in ordered:
        if not (1 <= srv.server_port <= 65535):
            log(f"[WARN] Skipping server '{srv.server_name}' ({srv.server_id}): invalid port {srv.server_port}")
            continue

        base_slug = slugify_name(srv.server_name, srv.server_id)
        slug = base_slug
        if slug in used_slugs:
            suffix = re.sub(r"[^a-z0-9]", "", srv.server_id.lower())[:4] or "2"
            slug = f"{base_slug[:58].rstrip('-')}-{suffix}"
        used_slugs.add(slug)

        host_fqdn = f"{slug}.{base_domain}"
        comment = f"{prefix} server_id={srv.server_id}"
        is_bedrock = "bedrock" in (srv.server_type or "").lower()

        if is_bedrock:
            desired.append(
                DesiredRecord(
                    server_id=srv.server_id,
                    server_name=srv.server_name,
                    record_type="A",
                    fqdn=host_fqdn,
                    display_addr=f"{host_fqdn}:{srv.server_port}",
                    port=srv.server_port,
                    target=target_ip,
                    ttl=ttl,
                    comment=comment,
                )
            )
        else:
            srv_fqdn = f"_minecraft._tcp.{host_fqdn}"
            desired.append(
                DesiredRecord(
                    server_id=srv.server_id,
                    server_name=srv.server_name,
                    record_type="SRV",
                    fqdn=srv_fqdn,
                    display_addr=host_fqdn,
                    port=srv.server_port,
                    target=target_host,
                    ttl=ttl,
                    comment=comment,
                )
            )
    return desired


def read_crafty_servers(db_path: str) -> list[CraftyServer]:
    """Read Crafty servers table in strict read-only mode."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Crafty SQLite DB not found: {db_path}")

    uri = f"file:{urllib.parse.quote(db_path)}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        rows = conn.execute(
            "SELECT server_id, server_name, server_port, type, created FROM servers"
        ).fetchall()
    finally:
        conn.close()

    servers: list[CraftyServer] = []
    for row in rows:
        servers.append(
            CraftyServer(
                server_id=str(row[0]),
                server_name=str(row[1] or ""),
                server_port=int(row[2] or 25565),
                server_type=str(row[3] or "minecraft-java"),
                created=str(row[4] or ""),
            )
        )
    return servers


def read_server_status(db_path: str, server_id: str, max_age: int = 120) -> dict[str, Any]:
    """Latest state Crafty itself recorded for one server (written every 30 s while it runs).

    Servers may share a port, so probing the port cannot tell which one is up.
    A "running" row that stopped being refreshed means Crafty died: treat it as offline.
    Player names are deliberately not exported.
    """
    stats_db = Path(db_path).parent / "servers" / server_id / "crafty_server_stats.sqlite"
    if not re.fullmatch(r"[A-Za-z0-9-]+", server_id) or not stats_db.is_file():
        return {"state": "unknown"}
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(stats_db))}?mode=ro", uri=True, timeout=2.0)
        try:
            conn.execute("PRAGMA query_only = ON;")
            row = conn.execute(
                "SELECT created, running, int_ping_results, online, max, version"
                " FROM server_stats ORDER BY stats_id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return {"state": "unknown"}
        if not int(row[1]):
            return {"state": "offline"}
        # Crafty stores naive local time; both containers use the same TZ
        age = (datetime.now() - datetime.fromisoformat(str(row[0]))).total_seconds()
        if age > max_age:
            return {"state": "offline"}
        if str(row[2]) not in ("True", "1"):
            return {"state": "starting"}
        return online_status(row[3], row[4], row[5])
    except (sqlite3.Error, ValueError, TypeError):
        return {"state": "unknown"}


def online_status(online: Any, maximum: Any, version: Any) -> dict[str, Any]:
    status: dict[str, Any] = {"state": "online"}
    try:
        status["players"], status["max_players"] = int(online), int(maximum)
    except (TypeError, ValueError):
        pass
    if isinstance(version, str) and version not in ("", "False"):
        status["version"] = version[:60]
    return status


def ping_java(host: str, port: int, timeout: float = 3.0) -> dict[str, Any]:
    """Minecraft Server List Ping. A TCP relay accepts connections even when the
    game server behind it is down, so only a real status reply counts as online."""
    def varint(n: int) -> bytes:
        out = b""
        while True:
            n, low = n >> 7, n & 0x7F
            out += bytes([low | (0x80 if n else 0)])
            if not n:
                return out

    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection((host, port), timeout) as sock:
            name = host.encode("idna")
            hello = b"\x00" + varint(767) + varint(len(name)) + name + struct.pack(">H", port) + b"\x01"
            sock.sendall(varint(len(hello)) + hello + b"\x01\x00")

            def read(size: int) -> bytes:
                buf = b""
                while len(buf) < size:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError
                    sock.settimeout(left)
                    chunk = sock.recv(size - len(buf))
                    if not chunk:
                        raise ConnectionError("closed")
                    buf += chunk
                return buf

            def read_varint() -> int:
                value = 0
                for shift in range(0, 35, 7):
                    byte = read(1)[0]
                    value |= (byte & 0x7F) << shift
                    if byte < 0x80:
                        return value
                raise ValueError("bad varint")

            read_varint()
            read_varint()
            size = read_varint()
            if not 0 < size <= 1_000_000:
                raise ValueError("bad length")
            info = json.loads(read(size))
            players = info.get("players") or {}
            return online_status(players.get("online"), players.get("max"), (info.get("version") or {}).get("name"))
    except (OSError, ValueError, AttributeError, UnicodeError):
        return {"state": "offline"}


def parse_hosts(value: str) -> list[tuple[str, int]]:
    """Parse "host:port,host:port" from EXTRA_STATUS_HOSTS."""
    hosts = []
    for item in filter(None, (x.strip() for x in value.split(","))):
        host, _, port = item.partition(":")
        hosts.append((host, int(port or 25565)))
    return hosts


class HomeCrafty:
    """A remote Crafty that is often switched off, read through its public status API.

    `GET /api/v2/servers/status` needs no login and lists every server that has
    "show on status page" enabled (Crafty's default). It does not contain ports:
    the relay forwards a single game port, so all addresses point to that one.

    The last known list survives an unreachable machine: its DNS records must stay.
    """

    MISSES_BEFORE_REMOVAL = 4

    def __init__(self, url: str, port: int, known: list[CraftyServer] | None = None) -> None:
        self.url = url.rstrip("/") + "/api/v2/servers/status"
        self.port = port
        self.servers: list[CraftyServer] = known or []
        self.running: dict[str, dict[str, Any]] = {}
        self.reachable = False
        self._misses = 0

    def fetch(self) -> list[dict[str, Any]]:
        req = urllib.request.Request(self.url, headers={"User-Agent": "crafty-dns-sync"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read(8_000_000).decode("utf-8"))
        if data.get("status") != "ok" or not isinstance(data.get("data"), list):
            raise ValueError("unexpected status reply")
        return data["data"]

    def refresh(self) -> bool:
        """Update list and states. True only if the home Crafty really answered."""
        try:
            items = self.fetch()
            servers, running = [], {}
            for i, item in enumerate(items):
                server_id, name = str(item["id"]), str(item["world_name"]).strip()
                if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", server_id) or not name:
                    continue
                # Crafty lists servers in creation order; keep it for stable slugs
                servers.append(CraftyServer(server_id, name[:100], self.port, "minecraft-java", f"{i:06d}"))
                if not item.get("running"):
                    running[server_id] = {"state": "offline"}
                elif str(item.get("version")) in ("False", "None", ""):
                    running[server_id] = {"state": "starting"}
                else:
                    running[server_id] = online_status(item.get("online"), item.get("max"), item.get("version"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.reachable, self.running = False, {}
            return False

        self.reachable, self.running = True, running
        # A Crafty that is still starting may answer with a partial list
        gone = {s.server_id for s in self.servers} - {s.server_id for s in servers}
        self._misses = self._misses + 1 if gone else 0
        if gone and self._misses < self.MISSES_BEFORE_REMOVAL:
            return False
        self.servers, self._misses = servers, 0
        return True

    def statuses(self, relay: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """"online" also requires a game reply through the relay: that is the path players take."""
        out = {}
        for srv in self.servers:
            st = self.running.get(srv.server_id, {"state": "offline"})
            if st["state"] == "online" and relay.get("state") != "online":
                st = {"state": "starting"}
            out[srv.server_id] = st
        return out


def load_known_home(json_path: str, port: int) -> list[CraftyServer]:
    """Restore the last home list from our own export, so a restart does not forget it."""
    try:
        rows = json.loads(Path(json_path).read_text(encoding="utf-8"))["home"]["servers"]
        return [
            CraftyServer(str(r["id"]), str(r["name"]), port, "minecraft-java", f"{i:06d}")
            for i, r in enumerate(rows)
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return []


class CloudflareClient:
    def __init__(self, api_token: str, zone_name: str, zone_id: str | None = None) -> None:
        self.api_token = api_token
        self.zone_name = zone_name
        self._zone_id = zone_id

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"https://api.cloudflare.com/client/v4{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloudflare API {method} {path} -> HTTP {exc.code}: {err_body}") from exc

        if not parsed.get("success"):
            raise RuntimeError(f"Cloudflare API {method} {path} failed: {parsed.get('errors')}")
        return parsed

    @property
    def zone_id(self) -> str:
        if not self._zone_id:
            q = urllib.parse.urlencode({"name": self.zone_name})
            res = self._request("GET", f"/zones?{q}").get("result", [])
            if not res:
                raise RuntimeError(f"Cloudflare zone not found: {self.zone_name}")
            self._zone_id = res[0]["id"]
        return self._zone_id

    def list_dns_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page = 1
        while True:
            res = self._request("GET", f"/zones/{self.zone_id}/dns_records?per_page=100&page={page}")
            batch = res.get("result", [])
            records.extend(batch)
            info = res.get("result_info") or {}
            total_pages = int(info.get("total_pages") or 1)
            if page >= total_pages or not batch:
                break
            page += 1
        return records

    def create_dns_record(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/zones/{self.zone_id}/dns_records", payload)["result"]

    def update_dns_record(self, record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", f"/zones/{self.zone_id}/dns_records/{record_id}", payload)["result"]

    def delete_dns_record(self, record_id: str) -> None:
        self._request("DELETE", f"/zones/{self.zone_id}/dns_records/{record_id}")


def record_matches(existing: dict[str, Any], desired: DesiredRecord) -> bool:
    if existing.get("type") != desired.record_type:
        return False
    if (existing.get("name") or "").lower() != desired.fqdn.lower():
        return False
    if int(existing.get("ttl") or 0) != desired.ttl:
        return False
    if (existing.get("comment") or "") != desired.comment:
        return False

    if desired.record_type == "SRV":
        data = existing.get("data") or {}
        return (
            int(data.get("priority", -1)) == 0
            and int(data.get("weight", -1)) == 5
            and int(data.get("port", -1)) == desired.port
            and (data.get("target") or "").rstrip(".").lower() == desired.target.rstrip(".").lower()
        )
    return (
        (existing.get("content") or "") == desired.target
        and bool(existing.get("proxied")) is False
    )


def plan_changes(
    existing_records: list[dict[str, Any]],
    desired_records: list[DesiredRecord],
    target_host: str,
    target_ip: str,
    ensure_target_a: bool = True,
    prefix: str = MANAGED_PREFIX,
) -> dict[str, Any]:
    """Compute exact creates, updates, deletes, and target A-record fix."""
    target_fix: tuple[str | None, dict[str, Any]] | None = None
    if ensure_target_a:
        existing_a = [
            r for r in existing_records
            if r.get("type") == "A" and (r.get("name") or "").lower() == target_host.lower()
        ]
        desired_target_payload = {
            "type": "A",
            "name": target_host,
            "content": target_ip,
            "ttl": 120,
            "proxied": False,
        }
        if not existing_a:
            target_fix = (None, desired_target_payload)
        else:
            rec = existing_a[0]
            if rec.get("content") != target_ip or bool(rec.get("proxied")) is not False:
                # Preserve any existing comment on the base A record
                if rec.get("comment"):
                    desired_target_payload["comment"] = rec["comment"]
                target_fix = (rec["id"], desired_target_payload)

    managed_existing = [
        r for r in existing_records
        if (r.get("comment") or "").startswith(f"{prefix} ")
    ]

    # Map existing managed records by (type, fqdn_lower)
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for rec in managed_existing:
        key = (str(rec.get("type")), str(rec.get("name") or "").lower())
        if key in by_key:
            duplicates.append(rec)
        else:
            by_key[key] = rec

    creates: list[DesiredRecord] = []
    updates: list[tuple[str, DesiredRecord]] = []
    kept_keys: set[tuple[str, str]] = set()

    for des in desired_records:
        key = (des.record_type, des.fqdn.lower())
        kept_keys.add(key)
        cur = by_key.get(key)
        if cur is None:
            creates.append(des)
        elif not record_matches(cur, des):
            updates.append((cur["id"], des))

    deletes: list[dict[str, Any]] = list(duplicates)
    for key, rec in by_key.items():
        if key not in kept_keys:
            deletes.append(rec)

    return {
        "target_fix": target_fix,
        "creates": creates,
        "updates": updates,
        "deletes": deletes,
    }


def apply_sync(
    cf: CloudflareClient,
    desired_records: list[DesiredRecord],
    target_host: str,
    target_ip: str,
    ensure_target_a: bool = True,
    dry_run: bool = False,
    prefix: str = MANAGED_PREFIX,
) -> bool:
    existing = cf.list_dns_records()
    plan = plan_changes(existing, desired_records, target_host, target_ip, ensure_target_a, prefix)

    changed = False
    prefix = "[DRY-RUN] " if dry_run else ""

    if plan["target_fix"] is not None:
        rec_id, payload = plan["target_fix"]
        action = "UPDATE" if rec_id else "CREATE"
        log(f"{prefix}{action} base A {payload['name']} -> {payload['content']} (proxied=False)")
        if not dry_run:
            if rec_id:
                cf.update_dns_record(rec_id, payload)
            else:
                cf.create_dns_record(payload)
        changed = True

    for des in plan["creates"]:
        log(f"{prefix}CREATE {des.record_type} {des.fqdn} -> {des.target}:{des.port} (connect: {des.display_addr})")
        if not dry_run:
            cf.create_dns_record(des.to_cf_payload())
        changed = True

    for rec_id, des in plan["updates"]:
        log(f"{prefix}UPDATE {des.record_type} {des.fqdn} -> {des.target}:{des.port} (connect: {des.display_addr})")
        if not dry_run:
            cf.update_dns_record(rec_id, des.to_cf_payload())
        changed = True

    for rec in plan["deletes"]:
        log(f"{prefix}DELETE {rec['type']} {rec['name']} (orphan managed record)")
        if not dry_run:
            cf.delete_dns_record(rec["id"])
        changed = True

    return changed


def fingerprint_servers(servers: list[CraftyServer]) -> str:
    payload = [
        (s.server_id, s.server_name, s.server_port, s.server_type, s.created)
        for s in sorted(servers, key=lambda x: x.server_id)
    ]
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()


def server_rows(
    servers: list[CraftyServer], desired: list[DesiredRecord], statuses: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    type_by_id = {s.server_id: s.server_type for s in servers}
    return [
        {
            "id": d.server_id,
            "name": d.server_name,
            "address": d.display_addr,
            "port": d.port,
            "type": type_by_id.get(d.server_id, "minecraft-java"),
            "record_type": d.record_type,
            "status": statuses.get(d.server_id, {"state": "unknown"}),
        }
        for d in desired
    ]


def write_servers_json(
    out_path: str,
    servers: list[CraftyServer],
    desired: list[DesiredRecord],
    zone_name: str,
    subzone: str,
    target_host: str,
    statuses: dict[str, dict[str, Any]],
    hosts: dict[str, dict[str, Any]],
    home: dict[str, Any] | None = None,
) -> None:
    """Atomically write public server address list JSON for the /mc/ cheat-sheet page."""
    payload: dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "pattern": f"<name>.{subzone}.{zone_name}" if subzone else f"<name>.{zone_name}",
        "target_host": target_host,
        "hosts": hosts,
        "servers": server_rows(servers, desired, statuses),
    }
    if home is not None:
        payload["home"] = home
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, p)


def touch_healthy() -> None:
    try:
        HEALTH_FILE.write_text(datetime.now(timezone.utc).isoformat() + "\n", encoding="utf-8")
    except OSError:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Crafty Minecraft servers to Cloudflare DNS")
    parser.add_argument("--once", action="store_true", help="Run one sync cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Show planned changes without modifying Cloudflare")
    parser.add_argument("--list", action="store_true", help="List Crafty servers and their DNS addresses")
    args = parser.parse_args()

    db_path = os.environ.get("CRAFTY_DB_PATH", "/crafty-db/crafty.sqlite")
    zone_name = os.environ.get("CF_ZONE_NAME", "").strip(".")
    effective_zone = zone_name or ("example.com" if args.list else "")
    zone_id = os.environ.get("CF_ZONE_ID", "").strip() or None
    subzone = os.environ.get("MC_SUBZONE", "mc").strip(".")
    target_host = os.environ.get("MC_TARGET_HOST", f"minecraft.{effective_zone}" if effective_zone else "").strip(".")
    target_ip = os.environ.get("MC_TARGET_IP", "").strip()
    ttl = int(os.environ.get("DNS_TTL", "120"))
    sync_interval = int(os.environ.get("SYNC_INTERVAL_SECONDS", "60"))
    reconcile_interval = int(os.environ.get("RECONCILE_INTERVAL_SECONDS", "900"))
    ensure_target_a = os.environ.get("ENSURE_TARGET_A", "true").lower() not in ("0", "false", "no")
    servers_json_out = os.environ.get("SERVERS_JSON_OUT", "").strip()
    status_interval = max(5, int(os.environ.get("STATUS_INTERVAL_SECONDS", "15")))
    extra_hosts = parse_hosts(os.environ.get("EXTRA_STATUS_HOSTS", ""))

    home_url = os.environ.get("HOME_CRAFTY_URL", "").strip()
    home_subzone = os.environ.get("HOME_MC_SUBZONE", "home-mc").strip(".")
    home_target = os.environ.get("HOME_MC_TARGET_HOST", f"home-mc.{effective_zone}" if effective_zone else "").strip(".")
    home_port = int(os.environ.get("HOME_MC_PORT", "25565"))
    home = HomeCrafty(home_url, home_port, load_known_home(servers_json_out, home_port)) if home_url else None

    def home_records() -> list[DesiredRecord]:
        return build_desired_records(
            home.servers, effective_zone, home_subzone, home_target, "", ttl, prefix=HOME_PREFIX
        ) if home else []

    if args.list:
        servers = read_crafty_servers(db_path)
        desired = build_desired_records(servers, effective_zone, subzone, target_host, target_ip or "0.0.0.0", ttl)
        print(f"{'SERVER':<22} {'TYPE':<16} {'PORT':<6} {'CONNECT ADDRESS'}")
        print("-" * 76)
        for d in desired:
            srv_type = next((s.server_type for s in servers if s.server_id == d.server_id), "")
            print(f"{d.server_name:<22} {srv_type:<16} {d.port:<6} {d.display_addr}")
        if home:
            home.refresh()
            print(f"\nHOME ({'online' if home.reachable else 'unreachable, last known list'})")
            for d in home_records():
                print(f"{d.server_name:<22} {'minecraft-java':<16} {d.port:<6} {d.display_addr}")
        return 0

    api_token = os.environ.get("CF_API_TOKEN", "").strip()
    if not api_token:
        log("[ERROR] CF_API_TOKEN is required")
        return 2
    if not zone_name:
        log("[ERROR] CF_ZONE_NAME is required")
        return 2
    if not target_ip:
        log("[ERROR] MC_TARGET_IP is required")
        return 2

    cf = CloudflareClient(api_token=api_token, zone_name=zone_name, zone_id=zone_id)

    stop = False
    def _handle_signal(signum: int, _frame: Any) -> None:
        nonlocal stop
        log(f"Received signal {signum}, shutting down cleanly...")
        stop = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    log(
        f"Crafty Cloudflare DNS sync started | zone={zone_name} subzone={subzone} "
        f"target={target_host} ({target_ip}) interval={sync_interval}s reconcile={reconcile_interval}s"
    )

    last_fp: str | None = None
    last_reconcile = 0.0
    published: tuple[list[CraftyServer], list[DesiredRecord]] | None = None
    last_status_error = ""
    home_fp: str | None = None
    home_reconcile = 0.0
    home_was: bool | None = None

    def sync_home() -> None:
        """Same as the main sync, but only while the home Crafty answers."""
        nonlocal home_fp, home_reconcile, home_was
        if home is None:
            return
        try:
            fresh = home.refresh()
            if home.reachable != home_was:
                log(f"Home Crafty is {'reachable' if home.reachable else 'unreachable, keeping its records'}"
                    f" ({len(home.servers)} known server(s))")
                home_was = home.reachable
            fp, now = fingerprint_servers(home.servers), time.monotonic()
            if not fresh or (fp == home_fp and now - home_reconcile < reconcile_interval):
                return
            apply_sync(cf, home_records(), home_target, "", ensure_target_a=False,
                       dry_run=args.dry_run, prefix=HOME_PREFIX)
            home_fp, home_reconcile = fp, now
        except Exception as exc:
            log(f"[ERROR] Home sync failed: {exc}")

    def publish_status() -> None:
        """Refresh addresses and live state for the web page; never disturbs the DNS sync."""
        nonlocal last_status_error
        if not servers_json_out or args.dry_run or published is None:
            return
        try:
            hosts = {host: ping_java(host, port) for host, port in extra_hosts}
            home_json = None
            if home is not None:
                relay = hosts.get(home_target) or ping_java(home_target, home_port)
                home_json = {
                    "reachable": home.reachable,
                    "pattern": f"<name>.{home_subzone}.{zone_name}",
                    "servers": server_rows(home.servers, home_records(), home.statuses(relay)),
                }
            write_servers_json(
                servers_json_out, *published, zone_name, subzone, target_host,
                {s.server_id: read_server_status(db_path, s.server_id) for s in published[0]},
                hosts, home_json,
            )
            last_status_error = ""
        except Exception as exc:
            if str(exc) != last_status_error:
                log(f"[ERROR] Status export failed: {exc}")
                last_status_error = str(exc)

    while not stop:
        try:
            servers = read_crafty_servers(db_path)
            fp = fingerprint_servers(servers)
            now = time.monotonic()

            if fp != last_fp or (now - last_reconcile) >= reconcile_interval:
                desired = build_desired_records(servers, zone_name, subzone, target_host, target_ip, ttl)
                published = (servers, desired)
                changed = apply_sync(
                    cf,
                    desired,
                    target_host=target_host,
                    target_ip=target_ip,
                    ensure_target_a=ensure_target_a,
                    dry_run=args.dry_run,
                )
                if changed:
                    log(f"Sync complete: {len(desired)} Crafty server(s) active in DNS.")
                elif last_fp is None:
                    log(f"Initial check OK: {len(desired)} Crafty server(s) already in sync.")
                last_fp = fp
                last_reconcile = now

            touch_healthy()
        except Exception as exc:
            log(f"[ERROR] Sync cycle failed: {exc}")
            if args.once:
                return 1

        sync_home()
        publish_status()
        if args.once:
            break

        next_sync = time.monotonic() + sync_interval
        next_status = time.monotonic() + status_interval
        while not stop and time.monotonic() < next_sync:
            time.sleep(1)
            if time.monotonic() >= next_status and not stop:
                sync_home()
                publish_status()
                next_status = time.monotonic() + status_interval

    return 0


if __name__ == "__main__":
    sys.exit(main())
