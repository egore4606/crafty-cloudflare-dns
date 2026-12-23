import json
import socket
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sync import (
    MANAGED_PREFIX,
    HOME_PREFIX,
    CraftyServer,
    HomeCrafty,
    build_desired_records,
    load_known_home,
    parse_hosts,
    ping_java,
    plan_changes,
    read_server_status,
    server_rows,
    slugify_name,
    write_servers_json,
)


class TestCraftyCloudflareDNS(unittest.TestCase):
    def test_slugify_basic_and_cyrillic(self) -> None:
        self.assertEqual(slugify_name("Appalachia", "id1"), "appalachia")
        self.assertEqual(slugify_name("my server", "id2"), "my-server")
        self.assertEqual(slugify_name("Выживание 2026!", "id3"), "vyzhivanie-2026")
        self.assertEqual(slugify_name("   ___   ", "abcdef12"), "mc-abcdef")

    def test_collision_handling_is_deterministic(self) -> None:
        servers = [
            CraftyServer("aaaa1111", "My Server", 25565, "minecraft-java", "2026-01-01"),
            CraftyServer("bbbb2222", "my-server", 25566, "minecraft-java", "2026-01-02"),
        ]
        desired = build_desired_records(servers, "example.eu", "mc", "minecraft.example.eu", "1.2.3.4")
        self.assertEqual(desired[0].display_addr, "my-server.mc.example.eu")
        self.assertEqual(desired[1].display_addr, "my-server-bbbb.mc.example.eu")

    def test_bedrock_uses_a_record_java_uses_srv(self) -> None:
        servers = [
            CraftyServer("1", "JavaWorld", 25566, "minecraft-java", "2026-01-01"),
            CraftyServer("2", "BedrockWorld", 19132, "minecraft-bedrock", "2026-01-02"),
        ]
        desired = build_desired_records(servers, "example.eu", "mc", "minecraft.example.eu", "1.2.3.4")
        self.assertEqual(desired[0].record_type, "SRV")
        self.assertEqual(desired[0].fqdn, "_minecraft._tcp.javaworld.mc.example.eu")
        self.assertEqual(desired[1].record_type, "A")
        self.assertEqual(desired[1].fqdn, "bedrockworld.mc.example.eu")

    def test_plan_never_deletes_unmanaged_records_and_fixes_proxied_target(self) -> None:
        servers = [
            CraftyServer("s1", "Verity", 25567, "minecraft-java", "2026-01-01"),
        ]
        desired = build_desired_records(servers, "example.eu", "mc", "minecraft.example.eu", "1.2.3.4")
        existing = [
            {
                "id": "rec-a",
                "type": "A",
                "name": "minecraft.example.eu",
                "content": "1.2.3.4",
                "proxied": True,
                "ttl": 1,
            },
            {
                "id": "rec-unmanaged",
                "type": "SRV",
                "name": "_minecraft._tcp.home-mc.example.eu",
                "ttl": 1,
                "comment": "",
                "data": {"priority": 0, "weight": 0, "port": 25601, "target": "home-mc.example.eu"},
            },
            {
                "id": "rec-orphan",
                "type": "SRV",
                "name": "_minecraft._tcp.old.mc.example.eu",
                "ttl": 120,
                "comment": f"{MANAGED_PREFIX} server_id=old",
                "data": {"priority": 0, "weight": 5, "port": 25565, "target": "minecraft.example.eu"},
            },
        ]
        plan = plan_changes(existing, desired, "minecraft.example.eu", "1.2.3.4", ensure_target_a=True)
        self.assertIsNotNone(plan["target_fix"])
        self.assertEqual(plan["target_fix"][0], "rec-a")
        self.assertEqual(len(plan["creates"]), 1)
        self.assertEqual(plan["creates"][0].fqdn, "_minecraft._tcp.verity.mc.example.eu")
        self.assertEqual([r["id"] for r in plan["deletes"]], ["rec-orphan"])


class TestStatus(unittest.TestCase):
    def status(self, *rows):
        """rows: (age_seconds, running, ping_ok, online, max, version), oldest first."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "servers" / "abc-1"
            folder.mkdir(parents=True)
            conn = sqlite3.connect(folder / "crafty_server_stats.sqlite")
            conn.execute("CREATE TABLE server_stats (stats_id INTEGER PRIMARY KEY, created, running, int_ping_results, online, max, version)")
            for age, *rest in rows:
                conn.execute("INSERT INTO server_stats (created, running, int_ping_results, online, max, version) VALUES (?,?,?,?,?,?)",
                             (str(datetime.now() - timedelta(seconds=age)), *rest))
            conn.commit()
            conn.close()
            return read_server_status(str(Path(tmp) / "crafty.sqlite"), "abc-1")

    def test_states(self) -> None:
        up = (5, 1, "True", 2, 20, "Paper 1.21.4")
        self.assertEqual(self.status(up), {"state": "online", "players": 2, "max_players": 20, "version": "Paper 1.21.4"})
        self.assertEqual(self.status((5, 1, "False", 0, 0, "False")), {"state": "starting"})
        self.assertEqual(self.status((40, *up[1:]), (5, 0, "False", 0, 0, "False")), {"state": "offline"})
        self.assertEqual(self.status((90000, 0, "False", 0, 0, "False")), {"state": "offline"})
        # Crafty died while the server was running: the row is never refreshed
        self.assertEqual(self.status((600, *up[1:])), {"state": "offline"})
        self.assertEqual(self.status(), {"state": "unknown"})
        self.assertEqual(read_server_status("/nonexistent/crafty.sqlite", "abc"), {"state": "unknown"})
        self.assertEqual(read_server_status("/tmp/crafty.sqlite", "../abc"), {"state": "unknown"})

    def serve(self, reply):
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        def run():
            conn, _ = srv.accept()
            with conn:
                conn.recv(1024)
                if reply:
                    conn.sendall(reply)
                else:
                    threading.Event().wait(1.2)
        threading.Thread(target=run, daemon=True).start()
        return srv.getsockname()[1]

    def test_ping(self) -> None:
        body = json.dumps({"version": {"name": "1.21"}, "players": {"online": 3, "max": 10}}).encode().ljust(100)
        packet = b"\x00" + bytes([len(body)]) + body
        port = self.serve(bytes([len(packet)]) + packet)
        self.assertEqual(ping_java("127.0.0.1", port), {"state": "online", "players": 3, "max_players": 10, "version": "1.21"})
        # A relay that accepts the connection but has nothing behind it is offline
        self.assertEqual(ping_java("127.0.0.1", self.serve(b""), timeout=0.5), {"state": "offline"})
        self.assertEqual(ping_java("127.0.0.1", 1, timeout=0.5), {"state": "offline"})

    def test_parse_hosts(self) -> None:
        self.assertEqual(parse_hosts(" a.eu:25601, b.eu "), [("a.eu", 25601), ("b.eu", 25565)])


class TestHome(unittest.TestCase):
    UP = {"id": "aa-1", "world_name": "Loha", "running": True, "online": 1, "max": 20, "version": "Paper 1.21.4"}
    OFF = {"id": "bb-2", "world_name": "Дом", "running": False, "online": 0, "max": 0, "version": "False"}

    def home(self, *replies, known=None):
        home = HomeCrafty("https://home.invalid", 25601, known)
        queue = list(replies)

        def fetch():
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        home.fetch = fetch
        return home

    def records(self, home):
        return build_desired_records(home.servers, "example.eu", "home-mc", "home-mc.example.eu", "", prefix=HOME_PREFIX)

    def test_records_and_states(self) -> None:
        home = self.home([self.UP, self.OFF, {**self.OFF, "id": "../x"}])
        self.assertTrue(home.refresh())
        recs = self.records(home)
        self.assertEqual([r.display_addr for r in recs], ["loha.home-mc.example.eu", "dom.home-mc.example.eu"])
        self.assertEqual({(r.port, r.target, r.record_type) for r in recs}, {(25601, "home-mc.example.eu", "SRV")})
        up = home.statuses({"state": "online"})
        self.assertEqual(up["aa-1"], {"state": "online", "players": 1, "max_players": 20, "version": "Paper 1.21.4"})
        self.assertEqual(up["bb-2"], {"state": "offline"})
        # Running at home but not answering through the relay: players cannot join yet
        self.assertEqual(home.statuses({"state": "offline"})["aa-1"], {"state": "starting"})

    def test_unreachable_home_keeps_list(self) -> None:
        home = self.home([self.UP], OSError("502"), ValueError("html"))
        home.refresh()
        for _ in range(2):
            self.assertFalse(home.refresh())
            self.assertFalse(home.reachable)
            self.assertEqual([s.server_id for s in home.servers], ["aa-1"])
            self.assertEqual(home.statuses({"state": "offline"})["aa-1"], {"state": "offline"})

    def test_removal_needs_repeated_confirmation(self) -> None:
        home = self.home([self.UP, self.OFF], *[[self.UP]] * 4)
        home.refresh()
        self.assertEqual([home.refresh() for _ in range(4)], [False, False, False, True])
        self.assertEqual([s.server_id for s in home.servers], ["aa-1"])

    def test_known_list_survives_restart(self) -> None:
        home = self.home([self.OFF, self.UP])
        home.refresh()
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "servers.json")
            rows = server_rows(home.servers, self.records(home), {})
            write_servers_json(out, [], [], "example.eu", "mc", "t", {}, {}, {"servers": rows})
            restored = load_known_home(out, 25601)
        self.assertEqual(restored, home.servers)
        self.assertEqual(load_known_home("/nonexistent.json", 1), [])

    def test_sources_never_touch_each_other(self) -> None:
        def existing(prefix, name):
            return {"id": name, "type": "SRV", "name": f"_minecraft._tcp.{name}", "comment": f"{prefix} server_id=x"}
        records = [existing(MANAGED_PREFIX, "vps"), existing(HOME_PREFIX, "home")]
        for prefix, own in ((MANAGED_PREFIX, "vps"), (HOME_PREFIX, "home")):
            plan = plan_changes(records, [], "t", "", ensure_target_a=False, prefix=prefix)
            self.assertEqual([r["id"] for r in plan["deletes"]], [own])


if __name__ == "__main__":
    unittest.main()
