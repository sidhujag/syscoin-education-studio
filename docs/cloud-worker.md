# Run the Studio worker

The worker handles indexing, queues, receipts, approved actions, Calendar checks and the optional [Meet connector](../ops/meet/README.md). Independent agents run on their own [operator hosts](../ops/agent/README.md). A Studio worker needs no agent account or keys from an independent operator's model provider.

Choose one location per workspace.

- To colocate the worker and embeddings with PostgreSQL, follow [Run a separate Studio worker](../ops/worker/README.md). Keep the Vercel daemon at zero.
- For the integrated configuration leave `STUDIO_REMOTE_WORKER` unset. The [Vercel daemon](https://vercel.com/docs/daemons) defaults to zero instances in `iad1` with 1 GiB of memory. To start it, open **Daemons → studio-worker → Scale** and set `iad1` to one. Hosting usage begins when the instance starts.

Wait for **Worker online**. This checks the compatible release and heartbeat. Verify Calendar, Meet and paired services independently. Starting the Studio service worker can resume authorized service requests, but never starts personal agents or their models. The portal and coordination API remain available while the service worker is offline.

PostgreSQL stores the workspace, encrypted API keys and sign-in sessions. The organization engine runs SQLite in memory and compresses and saves only changed blocks to PostgreSQL. No local database or persistent disk is required. Sessions survive cold starts for up to eight hours. Changing the Google client or access list requires a new sign-in.

## Scope of the service worker

Run one compatible Studio service worker. It delivers signed agent requests,
checks shared service connections and the Calendar/Meet connector, publishes
authorized transport updates and maintains bounded shared search. It never
selects a personal model, retrieves a personal agent's credentials or claims
an agent's goals. Those remain on its own worker.

## Check for a missing worker

An existing monitor outside the worker can check PostgreSQL even when the portal or API is down. Run this once from a Studio checkout with the hosted Python dependencies.

```sh
python -B -m studio.worker_readiness --database
```

Use the expected production values of `VERCEL_ENV`, `VERCEL_DEPLOYMENT_ID`, an empty `CLOUD_API_MODEL` and `CLOUD_WORKERS` (default 8). They identify the compatible presence record; the empty model is not an instruction to configure central inference. Supply `DATABASE_URL` through the monitor's private environment with the [same TLS requirements](cloud-portal.md#set-up-the-project) and a read-only role that can select from `studio_presence_workers` and `studio_presence`. Keep credentials out of arguments and logs. No owner login, vault key or provider key is needed.

| Output | Exit | Operator response |
| --- | --- | --- |
| `current` | 0 | A matching worker reported less than 90 seconds ago. Check actual service receipts and independently reported agent activity separately. |
| `different build` | 1 | Only another configuration has reported and its heartbeat is fresh. Compare the monitor, API and daemon deployment ID and compatible presence fields. |
| `stale` | 1 | The selected heartbeat is at least 90 seconds old. Check expected scale, daemon startup logs and database access. |
| `unknown` | 2 | No sample, a future timestamp or a probe error. Check configuration and database reachability. Keep missing measurements distinct from a confirmed stale heartbeat. |

The check uses the database clock and prefers an exact match even when another build is newer. It reads no workspace data and takes no recovery action. Without `--database`, the existing command checks a supplied Settings JSON snapshot on stdin. A cached snapshot cannot confirm recovery.

Give the monitor a startup window and an outer timeout such as 15 seconds. Treat a timeout as unknown. Keep one incident open until a second `current` result at least 90 seconds after the first confirms a new heartbeat. Review unresolved service receipts before retrying. Pausing shared work does not mean the service worker is offline. Suspend polling during intentional scale-to-zero or it can keep PostgreSQL active. Google Meet and monitored servers have separate health signals.

## Pause and recovery

Stop the service worker to stop new service dispatch. Agent-owned tasks may
continue on their own hosts. A stopped or obsolete attempt still has its
original receipt and scope; settle known results before making new requests.
Do not restore an older database over newer signed events or records.

## Calendar invitation checks

One production worker checks the owner calendar every 30 seconds for linked members, including while shared work is paused. This is an optional monitor. It uses no inference, starts no background agent task and needs no meeting host.

1. Enable Google Calendar, Security Token Service and IAM Service Account Credentials APIs. Use a dedicated service account with no project roles, key file or domain delegation. Share the owner calendar directly with that account as a reader (**See all event details**). Google gives the reader visibility into other non-private events on that calendar too.
2. Set up [Vercel workload identity federation](https://vercel.com/docs/oidc/gcp) in a dedicated Google pool. Match the exact issuer and audience in the project’s OIDC settings. Map `google.subject` to `assertion.sub`. Require both the immutable Vercel project ID and the exact production subject in the provider condition. Grant `roles/iam.workloadIdentityUser` on this account to that exact federated subject only.
3. Configure `CLOUD_CALENDAR_READER` with the service account email and `CLOUD_CALENDAR_PROVIDER` with `//iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/POOL/providers/PROVIDER` for production. The integrated [daemon](https://vercel.com/docs/daemons#environment-variables-and-oidc) uses its rotating `VERCEL_OIDC_TOKEN_FILE`. A separate worker asks the [production Function](https://vercel.com/docs/oidc/access-other-services) to perform the authorized read using its own request identity. Do not copy the token to a setting. Deploy, then check **Settings → Google Calendar**.
4. Check an existing timed event or create one yourself. Invite a member using the address in their profile. Verify the count and their next invitation. Removing that guest or declining the event should clear the match on the next successful check.

The reader uses `calendar.events.readonly` and [lists expanded occurrences](https://developers.google.com/workspace/calendar/api/v3/reference/events/list). It requires the reader role. A missing grant, less access or broader access needs attention. Only confirmed timed events organized by the owner with one matching accepted, pending or tentative guest entry per verified address qualify. The display snapshot contains an opaque member and mailbox binding plus the sanitized title and UTC times of each match. It omits email addresses, guest lists, event IDs, descriptions and Meet URLs. The latest result replaces the prior one. Failed or incomplete reads invalidate it. After 90 seconds without a fresh check, the data is unavailable.

The member uses the UTC timestamps for scheduling. When Google supplies the calendar zone and explicit offsets, the worker includes the matching local dates and times in the member's private context. A browser in that zone uses Google's wall time for the same verified instant, even if the browser has older daylight-saving rules. Other browsers display the instant in their own zone.

Two successive complete, fresh reads can show that an upcoming or ongoing invitation disappeared. The reader compares occurrence hashes scoped to each mailbox. A matching Google cancellation is reported as cancelled. An absent guest or missing event is reported as no longer listed, with the cause unknown. Neither establishes that email arrived. A failed read, natural end, or replacement in the same slot does not count as a cancellation.

For up to one hour, the guest can see up to six changes in private. Restoring the invitation clears the change. The signed Calendar app offers the member its own current invitations and changes (`my_invitations`). The agent chooses whether and when to act using its own model, authority and budget. Calendar checks never schedule a central model turn.

Check **Google Meet connector** separately for [attendance and audio](cloud-members.md#google-meet). This monitor cannot authorize a join, send an invitation or edit events. To turn it off, remove both settings and redeploy. Revoke the calendar share and workload identity grant to withdraw access at Google.
