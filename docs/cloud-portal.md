# Shared Studio

The Vercel portal serves the team UI and forwards requests to one always-on [Railway service](cloud-worker.md). That service runs the organization scheduler, makes OpenAI Responses API calls and owns the shared SQLite database on a persistent volume. Closing the browser or shutting down a laptop has no effect on it. There is one active service and no automatic failover.

The hosted organization starts with the standard team, no imported conversations and paid work stopped. A desktop instance has its own history and runs independently. Avoid assigning the same work twice. Keep desktop data, credentials and backups outside the deployment. Local checkout execution, automatic PRs, Meet, device integrations and social delivery remain desktop features.

## Set up a production workspace

1. Choose a stable HTTPS origin for the portal, such as `https://studio.syscoin.org`. In [Google Identity](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid), create a Web application client and add the exact portal origin to Authorized JavaScript origins. Use a verified Gmail or managed Google Workspace account for the owner. Add the intended viewers to Google's allowed users if the app is in testing.
2. Configure the [worker](cloud-worker.md) with the Google client ID, owner and optional viewer emails. Choose an OpenAI API model supporting structured outputs and the configured reasoning efforts. Disable serverless sleep on Railway, keep one replica, attach the volume and generate a public HTTPS domain for the worker. Confirm that `/healthz` returns `{"ready":true}`. This checks the process and threads only.
3. In Vercel import the reviewed commit with **Root Directory** set to `portal`, framework **Other** and Node 22 or newer. The included configuration builds the six public assets and the server function. Assign the chosen domain. Set the following server variables in **Production** only. Keep production credentials and storage separate from preview deployments.

| Vercel variable | Setting |
| --- | --- |
| `STUDIO_PORTAL_ORIGIN` | Same exact HTTPS origin as the worker configuration |
| `STUDIO_BACKEND_ORIGIN` | Railway HTTPS origin without a path or trailing slash |
| `STUDIO_GATEWAY_KEY` | Same dedicated random secret as the worker |

4. Deploy both services from trusted code. Sign in as the owner and separately as an allowed viewer. Check that both see the same members and update times. The viewer should see only Team and Activity. Verify that an unlisted account cannot sign in. Viewer access includes member names, roles, recent activity types, project and case status, and aggregate usage. The owner can open a member to read and send private messages.
5. In **Settings**, save an API key for a dedicated OpenAI project. On first use choose a rolling 24-hour limit of one call, set a goal, confirm API billing and select **Start workers**. Check the usage count and the member's response after closing and reopening the browser. Stop work and review the results before raising the limit. API costs depend on the model and token counts. Desktop Codex allowance does not pay for API calls.

## Operations and trust

Only the configured owner can use Settings. Saving, replacing, removing or revealing a key and starting paid work require a sign-in within five minutes. Reveal lasts up to 15 seconds. Stop remains available throughout an owner session. Wait for outstanding requests to settle before changing the key. Stopping cannot undo API usage already sent. A restart preserves the work budget and authorization for the same model. After a model change use Stop, review the model and confirm Start again.

The service encrypts the provider key with AES-GCM. It can decrypt it for calls. Anyone who can deploy privileged code or administer both storage and secrets is trusted. Restrict both platforms' deployment access, build logs and production variables. Keep the vault encryption key outside the volume and back it up separately. To replace a provider credential, stop, save the replacement in Settings and revoke the old credential at the provider. Rotate the gateway secret on both services together.

Messages and work history are application data on the volume. The model receives the context required for a turn. Keep passwords and infrastructure secrets out of prompts. Protect volume backups as private data. For a consistent offline copy stop the worker process and preserve the entire volume, including SQLite journals and Google subject bindings. Restore only into an isolated service with outbound calls disabled until you have checked the saved run state. Sessions expire after eight hours or a service restart. Remove a viewer from `CLOUD_VIEWERS` and restart the service to revoke access.

## Offline checks

Install `requirements-cloud.txt` and `httpx2` in a test environment. Run `python -B -m unittest discover -s tests -p 'test_cloud*.py'` and, with the repository's Chromium test dependencies available, `node --test tests/cloud_gateway.cjs tests/cloud_portal.cjs`. These checks use synthetic credentials, isolated storage and scripted provider responses. Verify real sign-in, storage persistence and a metered turn separately on the deployment.
