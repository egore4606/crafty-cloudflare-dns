# Security policy

## Supported versions

Security fixes are applied to the latest release and the `main` branch.

## Reporting a vulnerability

Please use GitHub's **Report a vulnerability** action under the Security tab. Do not open a public issue for vulnerabilities or accidentally exposed credentials.

Include:

- the affected version or commit;
- the impact and prerequisites;
- minimal reproduction steps using synthetic hostnames and test IPs;
- suggested mitigations, if known.

Never include real Cloudflare API tokens, personal domains, production IP addresses, or `crafty.sqlite` exports.

## Credential exposure

If a Cloudflare API token is ever committed or leaked, revoke and recreate it immediately in the Cloudflare dashboard and inspect Git history, logs, and container images.
