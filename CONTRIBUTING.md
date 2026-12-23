# Contributing

Contributions are welcome! Please keep changes focused, tested, and free of third-party runtime dependencies unless clearly justified.

## Local development

Requirements: Python 3.11+ (standard library only).

```bash
python3 -m py_compile sync.py test_sync.py
python3 -m unittest discover -v
```

## Pull request guidelines

1. Fork the repository and create a short-lived branch from `main`.
2. Preserve strict read-only SQLite access and safe DNS ownership boundaries (`managed-by:crafty-dns-sync*` comments only).
3. Add or update unit tests in `test_sync.py` using synthetic domains (`example.com`, `example.eu`) and RFC 5737 test IP addresses (`203.0.113.x`, `198.51.100.x`).
4. Update `.env.example`, `README.md`, and `docs/README.ru.md` whenever configuration or behavior changes.
5. Never commit real Cloudflare tokens, personal domains, public server IPs, or Crafty database files.
