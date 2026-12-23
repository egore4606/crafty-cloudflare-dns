<div align="center">

# 🌐 Crafty Cloudflare DNS

**Automatic Cloudflare DNS (`SRV` / `A`) synchronization and live status export for Crafty Controller Minecraft servers.**

[English](README.md) · [Русский](docs/README.ru.md)

[![CI](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/ci.yml/badge.svg)](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/ci.yml)
[![CodeQL](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/codeql.yml/badge.svg)](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/codeql.yml)
[![Container](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/publish-container.yml/badge.svg)](https://github.com/egore4606/crafty-cloudflare-dns/actions/workflows/publish-container.yml)
[![Release](https://img.shields.io/github/v/release/egore4606/crafty-cloudflare-dns?display_name=tag)](https://github.com/egore4606/crafty-cloudflare-dns/releases)
[![GHCR](https://img.shields.io/badge/GHCR-container-2496ED?logo=docker&logoColor=white)](https://github.com/egore4606/crafty-cloudflare-dns/pkgs/container/crafty-cloudflare-dns)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

> [!NOTE]
> Zero external Python dependencies — runs purely on the Python 3.11+ standard library inside a tiny Docker container (~64 MB memory limit).

## What it does

`crafty-cloudflare-dns` watches your **Crafty Controller** server list and automatically creates, updates, and cleans up **Cloudflare DNS** records so players can connect to Java servers by clean hostnames (`<slug>.mc.example.com`) without typing port numbers.

| Capability | Behavior |
| --- | --- |
| 🎮 Java `SRV` records | Creates `_minecraft._tcp.<slug>.<MC_SUBZONE>.<CF_ZONE_NAME>` pointing to `<MC_TARGET_HOST>:<server_port>` so players join without a port |
| 🧱 Bedrock `A` records | Creates DNS-only (`proxied=false`) `A` records `<slug>.<MC_SUBZONE>.<CF_ZONE_NAME>` pointing to `<MC_TARGET_IP>` |
| 🔒 Strict read-only DB | Reads `crafty.sqlite` and per-server stats databases with `mode=ro` and `PRAGMA query_only = ON` |
| 🛡️ Safe DNS ownership | Only touches records tagged with `managed-by:crafty-dns-sync` in Cloudflare record comments — unmanaged DNS records are never modified or deleted |
| 🔤 Deterministic slugs | Transliterates Cyrillic and Unicode names to RFC 1035 labels with deterministic collision suffixes ordered by server creation date |
| 📊 Live status JSON | Optionally exports `servers.json` with `online` / `starting` / `offline` / `unknown` state, player counts, and versions (player names are never exported) |
| 🏠 Secondary home Crafty | Optionally syncs a second Crafty instance behind a single-port relay via Crafty's public status API, keeping DNS records intact while the home host is powered off |
| 🩺 Container healthcheck | Writes a heartbeat file checked by Docker `HEALTHCHECK` |

```mermaid
flowchart LR
    A[Crafty Controller SQLite<br/>read-only] --> B[crafty-dns-sync]
    H[Optional Remote Crafty<br/>public status API] -.-> B
    B -->|Managed SRV & A records| C[Cloudflare DNS API]
    B -.->|Optional live status| D[servers.json]
    B -.->|Minecraft Server List Ping| E[Optional EXTRA_STATUS_HOSTS / Relay]
```

## Quick start with Docker Compose

### 1. Prepare the environment

```bash
git clone https://github.com/egore4606/crafty-cloudflare-dns.git
cd crafty-cloudflare-dns
cp .env.example .env
chmod 600 .env
```

Edit `.env` and set at least:

- `CF_API_TOKEN` — a scoped Cloudflare API token with **Zone:Read** and **DNS:Edit** permissions for your zone;
- `CF_ZONE_NAME` — your Cloudflare zone (e.g. `example.com`);
- `MC_TARGET_IP` — the public IPv4 address of your Minecraft host.

> [!IMPORTANT]
> Cloudflare's HTTP proxy blocks raw Minecraft TCP traffic. Keep the base target `A` record DNS-only (`proxied=false`). When `ENSURE_TARGET_A=true` (default), the service enforces this automatically.

### 2. Mount Crafty's database and run

Point the `/crafty-db` volume in `docker-compose.yml` to Crafty Controller's `config/db` directory (mounted read-only):

```bash
docker compose up -d --build
docker compose logs -f crafty-dns-sync
```

> [!TIP]
> If you run Crafty Controller and `crafty-dns-sync` in the same Compose stack, add the `crafty-dns-sync` service alongside `crafty` and mount `./docker/config/db:/crafty-db:ro`.

## Pre-built container

Multi-arch images (`linux/amd64`, `linux/arm64`) are published to GitHub Container Registry:

```bash
docker pull ghcr.io/egore4606/crafty-cloudflare-dns:latest
cp docker-compose.ghcr.yml docker-compose.yml
docker compose up -d
```

For production deployments, pin a release tag such as `0.1.0` instead of `latest`.

## Requirements

- **Docker** (recommended) or **Python 3.11+** (no third-party packages required)
- **Crafty Controller 4** with accessible `crafty.sqlite` (read-only mount)
- **Cloudflare account** with an API token scoped to `Zone:Read` and `DNS:Edit`

## Configuration

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `CF_API_TOKEN` | Yes | — | Cloudflare API token (`Zone:Read`, `DNS:Edit`) |
| `CF_ZONE_NAME` | Yes | — | Cloudflare DNS zone (e.g. `example.com`) |
| `CF_ZONE_ID` | No | auto-resolved | Optional zone ID to skip lookup on startup |
| `MC_SUBZONE` | No | `mc` | Subdomain prefix (`<slug>.<MC_SUBZONE>.<CF_ZONE_NAME>`) |
| `MC_TARGET_HOST` | No | `minecraft.<CF_ZONE_NAME>` | Base DNS-only `A` record used as the `SRV` target |
| `MC_TARGET_IP` | Yes | — | Public IPv4 address for `MC_TARGET_HOST` and Bedrock `A` records |
| `ENSURE_TARGET_A` | No | `true` | Automatically create/fix `MC_TARGET_HOST` with `proxied=false` |
| `CRAFTY_DB_PATH` | No | `/crafty-db/crafty.sqlite` | Path to Crafty's SQLite database inside the container |
| `DNS_TTL` | No | `120` | TTL in seconds for managed DNS records |
| `SYNC_INTERVAL_SECONDS` | No | `60` | How often `crafty.sqlite` is polled for changes |
| `RECONCILE_INTERVAL_SECONDS` | No | `900` | Full Cloudflare reconciliation interval even when the DB fingerprint is unchanged |
| `SERVERS_JSON_OUT` | No | empty | Optional output path for atomic live `servers.json` export |
| `STATUS_INTERVAL_SECONDS` | No | `15` | Status refresh interval in seconds (minimum `5`) |
| `EXTRA_STATUS_HOSTS` | No | empty | Comma-separated `host[:port]` list probed via Minecraft Server List Ping |
| `HOME_CRAFTY_URL` | No | empty | Base URL of an optional secondary Crafty instance (reads `/api/v2/servers/status`, no login needed) |
| `HOME_MC_SUBZONE` | No | `home-mc` | Subdomain prefix for the secondary Crafty instance |
| `HOME_MC_TARGET_HOST` | No | `home-mc.<CF_ZONE_NAME>` | `SRV` target hostname for the secondary Crafty instance |
| `HOME_MC_PORT` | No | `25565` | Forwarded relay port for the secondary Crafty instance |

## Useful CLI commands

```bash
# Inspect all Crafty servers and their generated connect addresses
docker exec crafty-dns-sync python3 /app/sync.py --list

# Preview planned Cloudflare DNS changes without applying them
docker exec crafty-dns-sync python3 /app/sync.py --once --dry-run

# Follow synchronization logs
docker logs -f crafty-dns-sync
```

## How secondary home Crafty sync works

When `HOME_CRAFTY_URL` is configured, servers visible on the secondary Crafty's public status page (`GET /api/v2/servers/status`) receive `<slug>.<HOME_MC_SUBZONE>.<CF_ZONE_NAME>` `SRV` records pointing to `HOME_MC_TARGET_HOST:HOME_MC_PORT`:

- **Separate ownership tag:** Records use `managed-by:crafty-dns-sync-home`, so local and remote sources can never delete each other's records.
- **Offline resilience:** When the home machine is powered off or unreachable, its DNS records are preserved and its servers appear as `offline` in `servers.json`. The last known server list is restored from `SERVERS_JSON_OUT` after container restarts.
- **Transient-removal protection:** A server must disappear from 4 consecutive successful API responses before its managed record is deleted.
- **Relay verification:** A home server is reported `online` only if it also answers a Minecraft Server List Ping through the relay; otherwise it is reported as `starting`.
- **Single-port relay caveat:** Because Crafty's public status API does not expose ports, all home Java servers share `HOME_MC_PORT` (Bedrock is not supported over the relay).

## Security and privacy

- Never commit `.env` or real Cloudflare API tokens.
- Scope the Cloudflare API token strictly to the single zone requiring DNS updates.
- Mount Crafty's database directory read-only (`:ro`); `sync.py` additionally opens SQLite with `mode=ro` and `PRAGMA query_only = ON`.
- Exported `servers.json` contains only server names, public connect addresses, player counts, and versions — player usernames are deliberately omitted.
- Report vulnerabilities privately according to [SECURITY.md](SECURITY.md).

## Development and testing

Run syntax verification and unit tests with Python 3.11+:

```bash
python3 -m py_compile sync.py test_sync.py
python3 -m unittest discover -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines before opening a pull request.

## Support and license

- Questions and troubleshooting: see [SUPPORT.md](SUPPORT.md).
- Released under the [MIT License](LICENSE).
