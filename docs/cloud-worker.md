# Run the Vercel worker

The [portal deployment](cloud-portal.md) defines a standalone [Vercel daemon](https://vercel.com/docs/daemons) named `studio-worker` in `iad1` with `1Gi` of memory. It runs the team and monitors approved work. Direct calls use the API and WebRTC. An optional Google Meet connector runs on a separate host. The portal and API stay available when the daemon is offline.

The project starts with zero instances. In Vercel, open **Daemons → studio-worker → Scale** and set `iad1` to one instance when ready. Wait for **Worker online** in Studio. Hosting usage begins when the instance starts. The team starts only after the owner authorizes paid work in Studio. Direct calls have separate confirmation.

PostgreSQL stores the workspace, encrypted API keys and sign-in sessions. The organization engine runs SQLite in memory and compresses and saves only changed blocks to PostgreSQL. No local database or persistent disk is required. Sessions survive cold starts for up to eight hours. Changing the Google client or access list requires a new sign-in.

## Control calls across teams

Searching memory during a worker turn can require a second model call for the answer. Studio reserves room for that answer before offering the search. If only one call fits, the member answers with the context already supplied. The reservation ends on a direct answer, cancellation or lease expiry. Stop, provider pauses, changed evidence and the daily limit still apply.

Each time you start work, choose how many turns can run at once. The initial selection is 2, capped by `CLOUD_WORKERS`. You can choose 1 to 8 within that ceiling. One daemon can handle concurrent turns with a single key. Ordinary team and engineering requests share a rolling 24-hour call budget. [Managed sessions](cloud-members.md#longer-tasks) have a separate dollar allowance and reserve slots in the same pool, including one per requested helper. OpenAI bills separately from Codex, and cost depends on token usage.

If OpenAI returns a rate limit (HTTP 429) or reports no remaining requests or tokens in its response headers, Studio pauses new calls across all teams. It halves the current turn limit, down to one, then gradually restores it as calls succeed. **Settings** shows both limits and the next retry time. Stopping and starting work preserves the pause. Studio never retries through a different key. Adding keys grants no extra quota.

## Recover interrupted team turns

**Worker online** means a compatible worker reported in the past 90 seconds. The heartbeat is shared. Check the daemon instance list for the worker count and individual turn results for progress.

An ordinary team turn has a six-minute lease. If a worker dies before it authorizes a model request, another worker can pick up the queued input after the lease expires. A graceful shutdown allows an in-flight answer to finish while its lease and inputs remain valid. An explicit **Stop work** still takes precedence.

If the worker disappears after authorization or the result is uncertain, Studio holds that member's ordinary work. Other members can continue within the shared limits. The hold survives a restart and includes an unfinished follow-up after a paid lookup. The original call may have been billed even if no answer appeared. Check the turn and available usage records before approving another attempt.

With work enabled and the worker online, a freshly signed-in owner can choose **Settings → Remote work → Resume member** for the exact held turn. Confirmation releases that member's queue. It can lead to another billable request. It does not cancel the previous request or refund usage. A late result cannot replace the new answer.

Use the same worker version on every instance. Drain older workers before switching versions. When upgrading, Studio can recognize the previous version's last unfinished ordinary send or reserved lookup follow-up if its activity record survives. Check older failures and interruptions separately. Historical attempts with a terminal receipt cannot reliably be reconstructed.

Fresh work based on changed inputs and repair after a known invalid answer can still involve another request. The hold cannot guarantee exactly one provider charge. Engineering jobs, managed sessions, calls and external services have separate recovery rules.

## Pause costs

**Stop work** stops new team dispatch and requests cancellation of running background work. Leave the daemon online to collect final provider receipts. In-flight usage can still be billed. Separately authorized voice sessions and resources have their own controls. End calls, stop the Meet connector and check outstanding rentals separately. The daemon still checks PostgreSQL every five seconds and sends a heartbeat every 30 seconds. This can keep the database active. At 0.25 CU continuously for 30 days, Neon uses 180 CU-hours, above the [Free allowance of 100 CU-hours per project per month](https://neon.com/docs/introduction/plans).

1. In **Settings**, select **Stop work** and wait for active calls to finish.
2. To pause daemon compute charges, open **Daemons → studio-worker → Scale** in Vercel and set `iad1` to zero instances.
3. Close portal tabs so polling stops and [Neon can suspend compute](https://neon.com/docs/introduction/scale-to-zero). Storage and other service charges may still apply.

The [scaling override](https://vercel.com/docs/daemons/managing-daemons) survives redeployments. Clearing it restores the default of zero instances. To resume, set `iad1` to one instance. Wait for **Worker online** in Studio, then select **Start work** when ready.
