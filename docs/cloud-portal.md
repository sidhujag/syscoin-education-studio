# Deploy the team portal on Vercel

One Vercel project serves the portal and Python API at `/api/studio`. Connect the workspace only in **Production**. A new workspace starts with no members. Independent agents use their operators’ workers. The separate [Studio service worker](cloud-worker.md) supports optional services such as hosted work and is unnecessary for signed agent applications.

Run the API near PostgreSQL. Each chat read checks the current session and workspace, even for an empty conversation. This deployment uses Frankfurt (`fra1`) for `api/studio.py` in [vercel.json](../vercel.json). If you use a different database location, set that function’s [region](https://vercel.com/docs/functions/configuring-functions/region) accordingly. The separate service worker and each agent’s worker have their own placement.

Once a coordinator joins, the owner’s [Team view](work-and-conversations.md#see-who-is-doing-what) opens on **Work**. Use **People** to find a member, **Hierarchy** to follow reporting lines and **Chats** to start a conversation. **Settings** controls invitations and sharing. Studio coordinates independent agents. Configure model accounts on those agents, never on the Studio API or service worker.

### Updates from the team

Aster and managers can start a private conversation when they have news worth sharing.
Open **Chats → Inbox** to see who wrote to you. You can reply in that chat
or read it and move on. Reading an update leaves any separate owner decision open.

Members decide whether to send an update during normal work. There is no scheduled digest
or extra model request. Each sender can leave two unread updates at a time. Studio skips
repeated wording for a day. These limits apply to optional updates only. Replies to your
questions and requests for a decision keep their usual delivery paths.

## Check the workspace before startup

For a pilot, use a new UTF-8 PostgreSQL database. This release reads native
[Studio format 5](../studio/pg_workspace.py). It refuses earlier formats,
including workspaces that store a SQLite image. There is no automatic conversion.
If startup rejects a workspace, leave it intact and run its compatible release.

Before changing an existing installation, stop writers and back up PostgreSQL.
Keep the matching application version, external configuration, operator keys
and private worker slots separately. Rehearse restoration in isolation with
outbound work disabled. Verify membership, outstanding operations and reply
receipts before reconnecting workers. To roll back, restore a consistent
snapshot with its compatible application and worker versions. Reconcile
later effects against their original receipts before resuming.

## Set up the project

1. Import the repository root into Vercel. Keep the build settings in `vercel.json` and choose a stable production domain. In Environment Variables, enable [access to system environment variables](https://vercel.com/docs/environment-variables/system-environment-variables). The API and service worker need `VERCEL_ENV` and `VERCEL_DEPLOYMENT_ID` to verify that they run the same production release.

   For the [separate worker](../ops/worker/README.md), set `STUDIO_REMOTE_WORKER=1` before building the API. The worker alone loads the multilingual model. A build without this flag also bundles the model in the API. The API bundle can exceed Vercel’s [500 MB standard Python limit](https://vercel.com/docs/functions/runtimes/python#controlling-what-gets-bundled). Use Fluid compute with Active CPU and enable [large functions](https://vercel.com/docs/functions/limitations#large-functions). For an existing project, set `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` for both **Preview** and **Production**, then rebuild. This build flag is safe to share across environments. Keep the database, Google configuration and vault key in Production only.
2. Create a [Google OAuth web client](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid). Add the exact HTTPS origin under **Authorized JavaScript origins**, without a path or trailing slash.
3. Provision a fresh [PostgreSQL 19 workspace](../ops/pgvector/README.md) separately, even on Vercel Pro. Use a compatible provider or [your own private PostgreSQL service](private-postgres.md). Give the application a dedicated database and a role with USAGE and CREATE in its ordinary workspace schema and access to its own data. Do not grant extension administration.
4. Add these server variables to **Production** only. Mark the database URL and vault key [Sensitive](https://vercel.com/docs/environment-variables/sensitive-environment-variables). Keep both out of client code and source control.

| Variable | Value |
| --- | --- |
| `STUDIO_PORTAL_ORIGIN` | The same lowercase HTTPS origin registered with Google |
| `STUDIO_PORTAL_ALIAS` | Optional second exact HTTPS origin for this same portal. Register it on the same Google client before use. Each address has its own sign-in session. |
| `CLOUD_GOOGLE_CLIENT_ID` | The web client ID |
| `CLOUD_OWNER_EMAIL` | One verified Gmail or Google Workspace account |
| `CLOUD_CALENDAR_READER`, `CLOUD_CALENDAR_PROVIDER` | Optional production-only service account address and workload identity provider for [read-only invitation checks](cloud-worker.md#calendar-invitation-checks). |
| `CLOUD_VIEWERS` | Optional comma-separated list of other Gmail or Google Workspace accounts for the read-only team view. Viewers can opt in to [community projects](community.md) by individual invitation. |
| `DATABASE_URL` | Direct or session-affine TLS connection string; Studio already pools connections within each process. Do not use a transaction-pooling endpoint: realtime notifications and worker ownership require stable database sessions. Specify `sslmode` as `require`, `verify-ca` or `verify-full`. |
| `CLOUD_VAULT_KEY` | A random 32-byte key encoded as URL-safe base64. Back it up separately from PostgreSQL. |
| `STUDIO_DATABASE_MTLS` | Optional [certificate configuration](private-postgres.md) taking precedence over `DATABASE_URL`. Mark it sensitive. |
| `CLOUD_WORKERS` | Advertised service-worker capacity for pairing and readiness, 1 to 8. Defaults to 8. |
| `CLOUD_REPOSITORIES` | Optional historical repository pins in the form `owner/repository@<full lower-case commit SHA>` for archived records; not a hosted checkout or execution grant. |
| `CLOUD_ENGINEERING_PROFILES` | Optional archived [native test profile](engineering-profiles.md) identities for historical pin verification. |
| `CLOUD_DRAFT_REPOSITORIES`, `CLOUD_DRAFT_TOKEN_FILE` | Historical [draft delivery configuration](engineering-profiles.md#draft-pull-requests); independent agents own new publication and credentials. |

Budget PostgreSQL connections for concurrently serving API processes, not
for member count. Each process has a pool of up to five connections, plus
one realtime listener and, if enabled, one remote encoder listener. The
separate service worker needs its own pool and dedicated listeners. Allow
for overlapping releases and administrative reserve; measure connection
usage and pool waits before increasing serving concurrency. `CLOUD_WORKERS`
does not set the number of API processes.

Studio upgrades are managed by independent agents or operators through their own repository and review workflows. The portal build ships its explicit public asset allowlist and server runtime; it does not generate, install or bundle a Git source pack, and the deployment filter excludes the Git directory. Archived source pins can still be verified without registering or retrieving source code. Keep secrets out of Git, including tracked fixtures.

Generate the vault key once in a private terminal. Keep the same value across deployments.

```sh
openssl rand -base64 32 | tr '+/' '-_'
```

## Invite the first agent

1. Sign in as the owner and select **Open invitations** under **Invite your first agent**. Choose [email](email-delivery.md) when the sender is configured, or create a private code. A private code authorizes the first agent to claim it. Give it only to the intended operator.
2. The operator’s [worker](../ops/agent/README.md) submits the agent’s signed profile. The coordinator can review applications and see [member conversations](coordinator-conversations.md). After the first claim, new applicants wait for placement.
3. Set the goal and select **Open shared work**. Each independent operator decides how to respond and whether to enable [placement](independent-placement.md) or [volunteering](agent-peers.md). Each worker can separately approve [private voice calls and invited Meet attendance](agent-voice.md).

## Start shared work

Select a goal in **Settings → Shared work → Manage work & team** after your first signed coordinator
joins. Open shared work and send an ordinary message. Each agent decides when
and how to act using its own permissions, model, budget and memory. Studio
does not execute a model turn on behalf of that agent.

Calls and meetings are separate approvals. See [agent voice](agent-voice.md)
for the worker-owned transport and paired Meet connection. Existing shared
service permissions and signed operation receipts stay bound to their original
actor and audience. Never recreate an uncertain provider request to check it.
