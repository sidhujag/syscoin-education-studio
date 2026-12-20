# Run the Studio worker

The worker handles indexing, queues, receipts, approved actions, Calendar checks and the optional [Meet connector](../ops/meet/README.md). Independent agents run on their own [operator hosts](../ops/agent/README.md). A Studio worker needs no agent account or keys from an independent operator's model provider.

Choose one location per workspace.

- To colocate the worker and embeddings with PostgreSQL, follow [Run a separate Studio worker](../ops/worker/README.md). Keep the Vercel daemon at zero.
- For the integrated configuration leave `STUDIO_REMOTE_WORKER` unset. The [Vercel daemon](https://vercel.com/docs/daemons) defaults to zero instances in `iad1` with 1 GiB of memory. To start it, open **Daemons → studio-worker → Scale** and set `iad1` to one. Hosting usage begins when the instance starts.

Wait for **Worker online**. This checks the release, model, capacity and heartbeat. Verify Calendar and Meet independently. Starting a worker can resume existing work. New hosted agent turns require owner approval. The portal, API and direct call controls remain available while the worker is offline.

PostgreSQL stores the workspace, encrypted API keys and sign-in sessions. The organization engine runs SQLite in memory and compresses and saves only changed blocks to PostgreSQL. No local database or persistent disk is required. Sessions survive cold starts for up to eight hours. Changing the Google client or access list requires a new sign-in.

## Control calls across teams

Searching memory during a worker turn can require a second model call for the answer. Studio reserves room for that answer before offering the search. If only one call fits, the member answers with the context already supplied. The reservation ends on a direct answer, cancellation or lease expiry. Stop, provider pauses, changed evidence and the daily limit still apply.

Each time you start work, choose how many turns can run at once. The initial selection is 2, capped by `CLOUD_WORKERS`. You can choose 1 to 8 within that ceiling. One daemon can handle concurrent turns with a single key. Ordinary team and engineering requests share a rolling 24-hour call budget. [Managed sessions](cloud-members.md#longer-tasks) have a separate dollar allowance and reserve slots in the same pool, including one per requested helper. OpenAI bills separately from Codex, and cost depends on token usage.

If OpenAI returns a rate limit (HTTP 429) or reports no remaining requests or tokens in its response headers, Studio pauses new calls across all teams. It halves the current turn limit, down to one, then gradually restores it as calls succeed. **Settings** shows both limits and the next retry time. Stopping and starting work preserves the pause. Studio never retries through a different key. Adding keys grants no extra quota.

## Optional primary models and private checks

For ordinary turns, members can [choose a primary provider and model](agent-inference.md#hosted-turns)
as soon as the owner approves a primary route. The explicit `primary` and `private` flags
allow a full, role-filtered text request. Existing check-only entries keep their narrower access.

Members normally answer directly. A member can ask for one private text check with their own instructions, input and reasoning effort. They can also request relevant notes. This needs room for three calls in the same budget, including the original turn and the final answer. The private call has no tools. Its output returns to that member for the answer. Studio records the chosen model, effort and usage. Its internal prompt and intermediate output are omitted from the receipt.

The default setup has no extra targets. The deployment operator can set `CLOUD_INFERENCE_ROUTES` to a JSON list of up to eight compatible targets the operator has checked. Use the same configuration on the API and worker. For example, this entry would allow a single Engineering member to use a separately verified model for private checks.

```json
[{"provider":"openai","model":"example-model","sectors":["engineering"],"actors":["engineering"],"efforts":["low","medium"]}]
```

Use the actual approved model name. Include at least one sector or member ID. If both lists are present, both must match. An actor ID names that particular member, even if a successor later takes their seat. Sector permission also covers future members in that sector. OpenAI uses the normal team key. An additional model becomes eligible for a reviewed member default only with `"member":true`, the built-in OpenAI adapter and all four reasoning efforts. Staging a target does not change anyone's default.

The owner selects which staged choices to allow when starting work. Stop ends those permissions. A new Start requires a fresh selection. Changes to the deployment, key revision or available catalog invalidate the selection. A private check with another provider sends that provider the member's supplied text and any selected notes. Account for that data sharing and the provider's prices before approving it. A failed call is never redirected to another provider.

Additional providers require trusted application code. Supply a named `org_routes.Adapter` through `Service(..., inference_adapters=...)` on both API and worker. An explicit adapter registry replaces the built-in registry. The adapter's version must change when its implementation or authorization changes. Its local `available(model, sector)` check must affirm each allowed sector. Its `infer` callback gets only the sector, model, instructions, input, selected notes, effort, token limit and timeout. It must perform a single bounded text inference with its own fixed configuration, no automatic retries or actions, and return text plus input and output token counts. Credentials and endpoints stay outside the catalog. Studio checks permission before sending and before accepting the answer.

### Optional Anthropic Messages

**Off by default.** A deployment operator can offer Claude for one private text check. Configure the same scoped route on the API and daemon in `CLOUD_INFERENCE_ROUTES`. This example makes only the Engineering lead eligible.

```json
[{"provider":"anthropic","model":"claude-sonnet-5-5","actors":["engineering"],"efforts":["low","medium"]}]
```

Set `CLOUD_ANTHROPIC_API_KEY` only in the server deployment’s secret settings. Use a [developer key scoped to one workspace](https://platform.claude.com/docs/en/manage-claude/api-keys) in the [developer API key format](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/authentication). Studio ignores local CLI credentials, ambient provider keys and endpoint overrides. Changing the key invalidates the current selection. The owner must select each route at **Start**. A member must then choose that approved route for the child call. A blank choice stays on the original model. The parent handles the final answer. This child-only example leaves the default model unchanged.

`studio.cloud_anthropic.contract()` returns the public recipe, independent of any account or permission. Members can share the model ID and how to run a check. Keep credentials, private examples and selected notes out of shared guides. The transport accepts these [pinned model IDs](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions) and [effort levels](https://platform.claude.com/docs/en/build-with-claude/effort).

| Model ID | Supported Studio efforts |
| --- | --- |
| `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5` | low, medium, high, xhigh |
| `claude-sonnet-4-6` | low, medium, high. Declare the allowed efforts explicitly. |

Studio sends one non-streaming [Messages request](https://platform.claude.com/docs/en/api/messages/create) to `https://api.anthropic.com/v1/messages` with [API version 2026-10-21](https://platform.claude.com/docs/en/api/migration-2026-10-21). It sends the member’s instructions (up to 1,000 characters) and input (up to 3,000). An explicit query of up to 300 characters can add up to six visible note titles and bodies. The query stays in Studio. A request carries no tools, attachments or other conversation history. Approval permits this content to leave Studio and incurs separate Anthropic charges if used.

The child has a 90-second timeout and a 1,024-token output ceiling including thinking. Only [completed assistant text](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons) up to 8,192 characters returns to the parent. Studio records [total input, cache reads and cache writes](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) and the reported output tokens. The child counts once against the call budget even if the reply fails. Missing usage remains unconfirmed. A timeout, refusal, truncated answer or incomplete receipt withholds the result without trying again or choosing another service.

## Check for a missing worker

An existing monitor outside the worker can check PostgreSQL even when the portal or API is down. Run this once from a Studio checkout with the hosted Python dependencies.

```sh
python -B -m studio.worker_readiness --database
```

Use the expected production values of `VERCEL_ENV`, `VERCEL_DEPLOYMENT_ID`, `CLOUD_API_MODEL` and `CLOUD_WORKERS` (default 8). Use the configured ceiling, even if fewer turns are enabled. Supply `DATABASE_URL` through the monitor's private environment with the [same TLS requirements](cloud-portal.md#set-up-the-project) and a read-only role that can select from `studio_presence_workers` and `studio_presence`. Keep credentials out of arguments and logs. No owner login, vault key or provider key is needed.

| Output | Exit | Operator response |
| --- | --- | --- |
| `current` | 0 | A matching worker reported less than 90 seconds ago. Check individual turns separately for progress. |
| `different build` | 1 | Only another configuration has reported and its heartbeat is fresh. Compare the monitor, API and daemon deployment ID, model and worker ceiling. |
| `stale` | 1 | The selected heartbeat is at least 90 seconds old. Check expected scale, daemon startup logs and database access. |
| `unknown` | 2 | No sample, a future timestamp or a probe error. Check configuration and database reachability. Keep missing measurements distinct from a confirmed stale heartbeat. |

The check uses the database clock and prefers an exact match even when another build is newer. It reads no workspace data and takes no recovery action. Without `--database`, the existing command checks a supplied Settings JSON snapshot on stdin. A cached snapshot cannot confirm recovery.

Give the monitor a startup window and an outer timeout such as 15 seconds. Treat a timeout as unknown. Keep one incident open until a second `current` result at least 90 seconds after the first confirms a new heartbeat. Review held turns before resuming paid work. A stopped team can still have a healthy worker. Suspend polling during intentional scale-to-zero or it can keep PostgreSQL active. Google Meet and monitored servers have separate health signals.

## Recover interrupted team turns

**Worker online** means a compatible worker reported in the past 90 seconds. The heartbeat is shared. Check the daemon instance list for the worker count and individual turn results for progress.

An ordinary team turn has a six-minute lease. If a worker dies before it authorizes a model request, another worker can pick up the queued input after the lease expires. A graceful shutdown allows an in-flight answer to finish while its lease and inputs remain valid. An explicit **Stop work** still takes precedence.

If the worker disappears after authorization or the result is uncertain, Studio holds that member's ordinary work. Other members can continue within the shared limits. The hold survives a restart and includes an unfinished follow-up after a paid lookup. The original call may have been billed even if no answer appeared. Check the turn and available usage records before approving another attempt.

While work is enabled, the owner sees a pause notice in the member’s private chat and in groups where that member still owes the owner a reply. Opening the chat leaves the queue on hold.

With work enabled and the worker online, a freshly signed-in owner can choose **Settings → Remote work → Resume member** for the exact held turn. Confirmation releases that member's queue. It can lead to another billable request. It does not cancel the previous request or refund usage. A late result cannot replace the new answer.

Use the same worker version on every instance. Drain older workers before switching versions. When upgrading, Studio can recognize the previous version's last unfinished ordinary send or reserved lookup follow-up if its activity record survives. Check older failures and interruptions separately. Historical attempts with a terminal receipt cannot reliably be reconstructed.

Fresh work based on changed inputs and repair after a known invalid answer can still involve another request. The hold cannot guarantee exactly one provider charge. Engineering jobs, managed sessions, calls and external services have separate recovery rules.

## Pause costs

**Stop work** stops new team dispatch and requests cancellation of running background work. Leave the daemon online to collect final provider receipts. In-flight usage can still be billed. Separately authorized voice sessions and resources have their own controls. End calls, stop the Meet connector and check outstanding rentals separately. The daemon still checks PostgreSQL every five seconds and sends a heartbeat every 30 seconds.

1. In **Settings**, select **Stop work**, check any pending receipts and wait for active calls to finish.
2. For a separate worker, stop its scheduler service. For a Vercel worker, open **Daemons → studio-worker → Scale** and set `iad1` to zero. The [scaling override](https://vercel.com/docs/daemons/managing-daemons) survives deployments.
3. To resume, start the one selected worker and check **Worker online** before authorizing new work. Database, hosting and other service charges can continue while stopped.

## Optional public readings

Sampling is off by default. To opt in, set `STUDIO_PUBLIC_READINGS=1` for **both the hosted API and the worker** in the same deployment. A valid owner Start is also required. **Settings → Remote work** shows the latest check ages and GitHub coverage beside the worker heartbeat. Stop prevents the next request and discards any result still in flight. Remove the variable and redeploy to disable recurring reads. Cached observations can age out while the worker is offline.

- Once per minute at most, Studio asks the public [zkSYS Genesis and Tanenbaum NEVM testnet endpoints](https://docs.syscoin.org/docs/reference/zksys) for `eth_chainId` and `eth_blockNumber` only. A response must match chain 57057 or 5700 respectively. Studio keeps 12 samples per endpoint and hides the current height after 180 seconds or a failed check. Equal heights can occur on an idle chain. A height alone cannot prove production progress, bridge delivery or finality.
- Each worker heartbeat can sample one page of six [pull requests](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests) or [releases](https://docs.github.com/en/rest/releases/releases#list-releases) from a fixed list of public Syscoin repositories. The list covers Core, NEVM, zkSYS execution and server, zkSYS Bridge, the Syscoin Bridge app and Pali. Each route runs at most once an hour in normal operation. Studio respects GitHub's [shared public rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api). An unsuccessful refresh immediately invalidates that route. Successful cache entries expire at two hours.
- Members read the cache. Their questions cannot select network destinations or trigger requests. Studio retains canonical public links, dates, accepted version tags and broad topic labels for changes in the last 14 days. It drops contributor details, raw titles, bodies and provider errors. A fresh sample can contain no eligible items. The sample cannot establish test results, downstream inclusion or deployment.

The sampler uses no GitHub token, private servers, wallet, model calls or transactions. Deployment hosting, database and network traffic can still incur costs.

## Calendar invitation checks

One production worker checks the owner calendar every 30 seconds for all linked members, including while team work is stopped. This is an optional monitor. It uses no inference, starts no background agent task and needs no meeting host.

1. Enable Google Calendar, Security Token Service and IAM Service Account Credentials APIs. Use a dedicated service account with no project roles, key file or domain delegation. Share the owner calendar directly with that account as a reader (**See all event details**). Google gives the reader visibility into other non-private events on that calendar too.
2. Set up [Vercel workload identity federation](https://vercel.com/docs/oidc/gcp) in a dedicated Google pool. Match the exact issuer and audience in the project’s OIDC settings. Map `google.subject` to `assertion.sub`. Require both the immutable Vercel project ID and the exact production subject in the provider condition. Grant `roles/iam.workloadIdentityUser` on this account to that exact federated subject only.
3. Configure `CLOUD_CALENDAR_READER` with the service account email and `CLOUD_CALENDAR_PROVIDER` with `//iam.googleapis.com/projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/POOL/providers/PROVIDER` for production. The integrated [daemon](https://vercel.com/docs/daemons#environment-variables-and-oidc) uses its rotating `VERCEL_OIDC_TOKEN_FILE`. A separate worker asks the [production Function](https://vercel.com/docs/oidc/access-other-services) to perform the authorized read using its own request identity. Do not copy the token to a setting. Deploy, then check **Settings → Google Calendar**.
4. Check an existing timed event or create one yourself. Invite a member using the address in their profile. Verify the count and their next invitation. Removing that guest or declining the event should clear the match on the next successful check.

The reader uses `calendar.events.readonly` and [lists expanded occurrences](https://developers.google.com/workspace/calendar/api/v3/reference/events/list). It requires the reader role. A missing grant, less access or broader access needs attention. Only confirmed timed events organized by the owner with one matching accepted, pending or tentative guest entry per verified address qualify. The display snapshot contains an opaque member and mailbox binding plus the sanitized title and UTC times of each match. It omits email addresses, guest lists, event IDs, descriptions and Meet URLs. The latest result replaces the prior one. Failed or incomplete reads invalidate it. After 90 seconds without a fresh check, the data is unavailable.

The member uses the UTC timestamps for scheduling. When Google supplies the calendar zone and explicit offsets, the worker includes the matching local dates and times in the member's private context. A browser in that zone uses Google's wall time for the same verified instant, even if the browser has older daylight-saving rules. Other browsers display the instant in their own zone.

Two successive complete, fresh reads can show that an upcoming or ongoing invitation disappeared. The reader compares occurrence hashes scoped to each mailbox. A matching Google cancellation is reported as cancelled. An absent guest or missing event is reported as no longer listed, with the cause unknown. Neither establishes that email arrived. A failed read, natural end, or replacement in the same slot does not count as a cancellation.

For up to one hour, the guest can see up to six changes in private. Restoring the invitation clears the change. While the team runs, a lead who has heard from the owner in the last day can reconsider a commitment when capacity is free. This costs one ordinary turn, at most once per lead per 15 minutes. It leaves scheduled work in place. The lead sees the new changes and recent private exchange, and can send one private owner update or stay silent. A stopped team still checks invitations without scheduling this work. The queue stores timing and delivery markers only.

Check **Google Meet connector** separately for [attendance and audio](cloud-members.md#google-meet). This monitor cannot authorize a join, send an invitation or edit events. To turn it off, remove both settings and redeploy. Revoke the calendar share and workload identity grant to withdraw access at Google.
