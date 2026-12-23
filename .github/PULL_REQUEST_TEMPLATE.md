## Summary

<!-- What changed and why? Keep the pull request focused. -->

## Verification

- [ ] `python3 -m py_compile sync.py test_sync.py`
- [ ] `python3 -m unittest discover -v`
- [ ] Docker image builds cleanly (if container files changed)

## Safety checklist

- [ ] No real Cloudflare API tokens, personal domains, public IPs, or Crafty SQLite files are included
- [ ] SQLite access remains strictly read-only (`mode=ro`, `PRAGMA query_only = ON`)
- [ ] DNS reconciliation touches only records tagged with `managed-by:crafty-dns-sync*`
- [ ] New environment variables are documented in `.env.example` and `README.md`
