# Private PostgreSQL connections

Use a dedicated database and least-privilege role for each deployment. The Studio API and its optional daemon use the Studio role. An independent operator uses a separate database, role and storage key. The [Docker operator template](../ops/agent/README.md) needs only its private Unix socket. External agents call Studio over HTTPS and never need its database connection.

## Client certificate option

For Studio, set the production secret `STUDIO_DATABASE_MTLS` instead of `DATABASE_URL`. A separate personal operator can use `AGENT_DATABASE_MTLS` instead of `AGENT_DATABASE_URL`. One variable contains one JSON object with exactly these fields.

| Field | Value |
| --- | --- |
| `host`, `port` | Single host matching the database certificate and an integer port |
| `user`, `dbname` | Dedicated PostgreSQL login and database |
| `ca`, `cert`, `key` | PEM text for the trusted CA certificate, client certificate and its private PKCS#8 key |
| `bridge` | Optional object for the private transport below |

Generate JSON with a serializer so PEM newlines are preserved. A present certificate setting always takes precedence, including when it is invalid. Removing it can reactivate an older connection string. Check the destination before switching or rolling back. Keep all identities server-side and out of the repository. Install the Python dependencies in `requirements.txt` or the personal package with `.[cloud,bridge]` for the bridge option.

Configure [certificate authentication](https://www.postgresql.org/docs/17/auth-cert.html) for the dedicated client and reject other connections. The client uses [verify-full](https://www.postgresql.org/docs/17/libpq-ssl.html), requires its client certificate and keeps temporary files private for the pool lifetime. Rotate certificates before expiry and verify a cold connection with the new identity before retiring the old one.

## Database-only transport

For a server with PostgreSQL on loopback, keep the database port closed to the public network. Set `bridge.user` to the transport login, `bridge.host_key` to the independently verified Ed25519 public host key without comments and `bridge.key` to a dedicated OpenSSH private key. The host must be the database host, reachable over SSH on port 22. The client always requests the fixed command `studio-database`. The server must bind that key to a [forced command with restrictions](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT) that connects only to the intended database socket. Set the destination port there. Supplying a different JSON port cannot change the forced destination. Disable interactive commands, agent forwarding, terminal allocation and port forwarding for this identity. Never use a server administrator key.

Only the local connection address changes. PostgreSQL still verifies the database host and authenticates the dedicated client. A severed connection discards that session. Check uncertain writes by their original receipt before submitting again.

## Operational checks

Confirm the intended role and database, TLS, lack of public listeners and access from both the production API and any active worker. Verify privileges with a disposable transaction before use. Keep backups and the vault or operator key separately. Test restore before decommissioning old storage. Sharing a machine between the two databases still shares its outage and host-administrator risk.
