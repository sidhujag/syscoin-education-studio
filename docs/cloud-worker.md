# Studio worker on Railway

Create one service from the repository root. Use a single replica for the SQLite store and scheduler. Set [the Dockerfile path](https://docs.railway.com/builds/dockerfiles) with `RAILWAY_DOCKERFILE_PATH=Dockerfile.cloud`. Leave the start command blank so the image runs `python -B -m studio.cloud` through its entrypoint.

Attach a **new, dedicated [volume](https://docs.railway.com/volumes)** at `/data`. Set `CLOUD_DATA_DIR=/data` and `RAILWAY_RUN_UID=0`. Railway supplies `RAILWAY_VOLUME_MOUNT_PATH` and mounts the volume as root. The entrypoint sets ownership and mode on the mount directory only, then runs Studio as UID and GID 10001. Preserve the volume and vault key together across deployments.

Set the remaining service variables before starting.

| Variable | Value |
| --- | --- |
| `STUDIO_PORTAL_ORIGIN` | Exact HTTPS origin of the browser portal, without a trailing slash |
| `CLOUD_GOOGLE_CLIENT_ID` | Google web client ID configured for the portal origin |
| `CLOUD_OWNER_EMAIL` | Owner’s verified Google email |
| `CLOUD_API_MODEL` | Model ID available to the owner’s API account |
| `STUDIO_GATEWAY_KEY` | Random 32-byte URL-safe base64 secret shared with the portal server only |
| `CLOUD_VAULT_KEY` | Different random 32-byte URL-safe base64 secret kept on the worker only |
| `CLOUD_VIEWERS` | Optional comma-separated list of viewer email addresses |
| `CLOUD_WORKERS` | Optional thread count from 1 to 3, default 2 |

Generate each secret separately with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Keep both out of the repository and browser configuration. The owner enters the provider key in the portal.

Configure the [deployment health check](https://docs.railway.com/deployments/healthchecks) at `/healthz`. The worker listens on Railway’s injected `PORT`. A successful response confirms that the service started and its worker threads are alive. The first deployment starts with work stopped.
