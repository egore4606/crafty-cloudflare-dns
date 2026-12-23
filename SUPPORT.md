# Support

- Open a structured issue for reproducible bugs or feature requests.
- Use GitHub's private vulnerability reporting for security issues (see [SECURITY.md](SECURITY.md)).

Before asking for help:

1. Run `docker exec crafty-dns-sync python3 /app/sync.py --once --dry-run` to inspect planned DNS changes.
2. Check `docker logs crafty-dns-sync` and redact all tokens, domains, and public IP addresses before posting.
