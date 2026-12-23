# Changelog

All notable changes are documented here. This project follows [Semantic Versioning](https://semver.org/) and [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.0] - 2026-12-23

### Added

- Automatic Cloudflare DNS sync for Crafty Controller Minecraft Java (`SRV`) and Bedrock (`A`) servers via strict read-only SQLite access.
- Safe record ownership using `managed-by:crafty-dns-sync` Cloudflare record comments so unmanaged DNS entries are never modified.
- Automatic enforcement of the base DNS-only (`proxied=false`) `A` record (`ENSURE_TARGET_A`).
- Cyrillic/Unicode slugification with deterministic collision resolution.
- Optional atomic `servers.json` live status export reading Crafty server stats without exposing player names, plus Minecraft Server List Ping support (`EXTRA_STATUS_HOSTS`).
- Optional secondary remote Crafty synchronization (`HOME_CRAFTY_URL`) with separate ownership prefix, offline persistence, relay ping verification, and multi-miss deletion protection.
- Docker Compose deployment files, CI/CodeQL/Dependabot automation, and unit tests.
