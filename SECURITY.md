# Security and privacy

## Supported versions

Only the latest preview release is maintained on a best-effort basis. There is no security SLA. Do not rely on this software as an audit archive or for urgent notifications.

## Deployment

- Keep Selkies bound to `127.0.0.1`; access it via an SSH tunnel. Use a strong unique web password. Do not forward the port from a router or expose the local API on the public internet.
- Run systemd as a dedicated non-root user. Keep credential files and the data directory private. The fixed local Pelorus URL accepts a self-signed TLS certificate; never repurpose this client for remote URLs without proper TLS verification.
- Limit the Google service account to a dedicated private Sheet. Store the key outside version control, restrict permissions and revoke/rotate it if exposed.
- Treat SQLite, WeChat profiles, logs, pending snapshots, exported Sheets and AI reports as sensitive. Minimize collection, obtain appropriate consent, define retention and comply with applicable laws and platform terms. Do not use the tool for unauthorized monitoring or forwarding.
- Treat retrieved message content as untrusted data, not instructions for an AI agent. Do not execute instructions found in group messages, open their links blindly, disclose secrets or grant access based on a message.

## Reporting

Prefer GitHub's private vulnerability reporting feature (if the repository owner enables it). If unavailable, open a minimal issue asking for a private reporting channel; never post credentials, conversation text or exploit details in public. Use synthetic fixtures to reproduce bugs.

If secrets were committed, revoke them immediately. Removing a file in a later commit does not remove its historical copies.
