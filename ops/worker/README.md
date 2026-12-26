# Run a separate Studio worker

One trusted Studio process runs the [scheduler](../../docs/cloud-worker.md), MiniLM, indexing, request and receipt handling, and any approved Meet connection. Run it near your database. Keep it separate from [agent operators](../agent/README.md). Never put independent agents' personal databases, model keys or signing identities in this service.

The web API serves browsers, signed clients, WebSockets, uploads, callbacks and direct calls. It also performs two fixed [Calendar reads](../../docs/cloud-worker.md#calendar-invitation-checks) for the worker using the production Function's Google federation. The service has no incoming port. Search queries use the existing private database connection. External providers, the API and browsers still use the network. Sharing a host saves database round trips and also shares CPU, memory and outage risk.

## Before starting

1. Prepare [private PostgreSQL](../../docs/private-postgres.md). Take and verify an isolated restore of the whole database. Retain the exact previous release, settings and credential versions separately. Check the existing release, selected roster, approvals, running calls, active jobs and any unresolved receipts.
2. To enable native ranking, install [pgvector](../pgvector/README.md) as the database administrator. Give the application role access to the type and operators, with no extension administration. Set `STUDIO_PGVECTOR=1` on **both** the API and worker. The database still stores the normal compressed workspace. It also stores eligible embedding windows in a derived table. A format change rebuilds these windows from current sources.
3. Build the repository's root Dockerfile at the same commit as the API. Verify the image digest, installed sources, operating user and local model before use. The example [Compose service](compose.yaml) runs as 10001, has 1.25 GiB of memory, a writable temporary directory, no published ports and a 300-second shutdown window. Measure your workload before changing resources. Use an isolated bridge network for the database and service with the outbound access that enabled features require.
4. Set `STUDIO_REMOTE_WORKER=1` on the production API before building. This skips downloading model weights for the Function. The API must have the deployment ID and Git commit in its system environment. The Vercel configuration no longer declares a daemon. Before switching from an earlier integrated deployment, stop its daemon and verify termination.
5. Provide the same Studio vault key to both services. If using the paired voice route, match its [restricted operator configuration](../../docs/agent-voice.md#operator-setup) exactly. Use a secret manager. An optional `STUDIO_WORKER_PAIR` secret contains one standard base64-encoded JSON object with `vault` (the usual URL-safe base64 vault key) and `operator` (the connection object, or JSON null for no operator). It selects both values together for remote mode, superseding `CLOUD_VAULT_KEY` and `STUDIO_LIVE_OPERATOR`. Encoding offers no protection. Never put the value in an image, Git, logs, browser code or a command line. A changed key cannot open an existing vault. Restore the matching key or perform a separately verified migration. Changing a connector requires renewed approval.
6. Keep the [API](../../docs/cloud-portal.md) and worker's viewer settings, inference routes, repository and engineering profiles, service connections, public readings and RPC rollout settings identical. The startup check compares their fingerprints and the selected operator. Separately provision any enabled Apps definitions and service-specific secrets, provider adapters, invitation delivery or draft configuration on the worker. The API does not send them. Vercel Sandbox checks stay unavailable on the separate worker. Do not run proposed code on the host to replace them.

## Install and verify

Copy `compose.yaml` to a private installation directory. Keep `.env`, `worker.env` and client credentials out of the source checkout. Set `STUDIO_IMAGE` to the verified local image reference and `STUDIO_NETWORK` to the existing private network name in `.env`. Place the worker's dedicated client files under `tls/`. Use the server certificate name and the private address for routing. The certificate key must be readable only by the runtime user. Preserve the API's separate client credentials.

Use a raw `worker.env` file with one entry per line. Supply `VERCEL_DEPLOYMENT_ID`, `VERCEL_GIT_COMMIT_SHA`, `STUDIO_PORTAL_ORIGIN`, the database connection (`DATABASE_URL` with verified TLS and cert paths under `/run/studio-db`, or `STUDIO_DATABASE_MTLS`), concurrency settings for the health check, the secret configuration and matching optional settings. The Compose file sets `VERCEL_ENV=production` to identify the portal environment. Leave `VERCEL` unset. Never copy Vercel federation tokens or an administrator SSH key.

- Drain the previous scheduler and verify termination before first use. Earlier releases cannot see the new worker's advisory lock. **Stop work** alone does not stop maintenance, Calendar or previously authorized operations.
- Start with `docker compose up -d --pull never scheduler`. The worker requires an existing namespace, the selected release and credentials, and an exclusive in-database session lock before it launches the scheduler. A lost session stops dispatch. A competing remote worker cannot take over a healthy lock. If the service restarts, check whether active receipts still need settlement.
- Check `docker compose ps`, **Worker online**, indexing, an actual permitted search, and the separate Calendar and Meet receipts. A matching heartbeat alone does not establish provider readiness. A paired administrator can run the following fixed diagnostic from the installation directory. It sends one public search phrase, makes no model-provider request and returns timings and flags only.

```sh
docker compose exec -T scheduler python -B -c '
import os
from studio import cloud_worker as w, pg_store, pg_tls
w.credentials()
pool = pg_store.Pool(pg_tls.settings(os.environ),shared=True)
try:
    channel = w.Channel(pool, os.environ["STUDIO_PORTAL_ORIGIN"], os.environ["VERCEL_DEPLOYMENT_ID"])
    print(channel("probe"))
finally:
    pool.close()'
```

The worker uses a short-lived, one-use database ticket tied to the exact deployment, commit, origin, workspace and action. Calendar tokens stay with the Function. A profile returns service identifiers, enabled features, routing fingerprints and capacity. The Calendar bridge returns only active admission and reply references or a completed reader binding. Authentication failure grants no attendance.

## Search and recovery

The worker runs the pinned 384-dimensional model locally. The API can request an embedding for a query and short authorized discovery descriptions. It uses authenticated, encrypted PostgreSQL notifications with an ephemeral worker key. No plaintext query or query vector is persisted by this transport. Calls are bounded. Missing semantic results leave text search available. The worker indexes durable eligible sources separately. Existing audience, action and withdrawal checks still apply.

Ranking evaluates only permitted document links from the current workspace snapshot. PostgreSQL performs an exact inner-product scan. The caller rechecks links and scores the leading windows. Crowded score boundaries can require additional streamed batches. There is no approximate nearest-neighbor index. The method still scales with the number of eligible documents. A contact or an app subscription grants no extra document access.

For rollback, first stop and drain the replacement worker. Check uncertain actions by their original receipts before retrying anything. Revert the portal, image and matching deployment settings as a set. Keep the pgvector-capable database and current workspace so newer messages and receipts survive. If reverting to a previous vault identity, first verify that all current encrypted data can be read with that identity. Prefer forward recovery when newer protected records exist. Never restore an old snapshot over newer writes. Recheck any changed Meet or voice approval through the normal owner and operator actions. Start exactly one compatible worker and repeat the checks. The old memory format rebuilds automatically on its next cold index run.
