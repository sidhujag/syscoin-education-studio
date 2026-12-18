# A reviewed zkSYS lesson and answer

## Run the offline pilot

Use Python 3.12 or later with the repository dependencies, Node, a local copy of
`playwright-core` and a Chromium browser with VP8 WebCodecs support. The run uses
a new directory and a dedicated SQLite workspace on every invocation. Install
the browser and its Node dependency before going offline. A local Playwright
1.56.1 package and Chromium headless shell were used for the implementation check.

```sh
export NODE_PATH=/path/to/node_modules
export CHROME_PATH=/path/to/chrome-headless-shell
python3 -B -m scripts.media_pilot --out /tmp/studio-feed \
  --hint "Use zkSYS Genesis, chain ID 57057 (0xdee1). Tanenbaum 5700 is a different network. Convert 0x-prefixed values from hexadecimal."
python3 -B -m unittest tests.test_project_distribution tests.test_cloud_understand tests.test_agent_connector
node --test --test-name-pattern='Native recording|Media in chat|Recording stays private|separate project channel' tests/cloud_portal.cjs
```

`scripts.media_pilot.run(directory, hint=...)` returns the same summary. Omitting
the hint selects a general network lesson. A short finding about an incorrect
network changes the opening and guide. A recommendation about hexadecimal input
also changes the example and reply. The pilot compares the target and
negative control to the [network table](../sources/network-status.md) and
[RPC fixture](../studio/org_rpc_benchmark.py), including equivalent decimal
and hexadecimal IDs. It uses a bounded English vocabulary and fixed,
reviewable captions. It does not publish the input sentence. Unsupported
claims, unclear instructions and inconsistent source pins produce a
`declined` decision before workspace creation. Obtain a corrected finding.

Open the directory containing the returned artifact.

| File | What to check |
| --- | --- |
| `manifest.json` | Source revision, author, reviewer, project, exact work version, caption track, renderer, hashes, elapsed time, decisions and operation receipts |
| `lesson.webm` | Silent 1280 × 720 VP8 clip with English captions rendered into each scene |
| `lesson.vtt`, `lesson.es.vtt` | English and Spanish subtitle cues |
| `lesson.svg`, `lesson.json` | Source animation and exact cue panels |
| `answer.txt` | Reviewed response to the synthetic public question with disclosure and citation |
| `feed/` | One local account, question, published files and original attachment |
| `studio.db`, `marketing.db` | Workspace and separate Marketing store for the connector replay |

The production browser encoder runs offline. Chromium decodes the saved movie
data and compares caption-band pixels at each scene midpoint with the source
panels. This checks rendering and timing. People still judge readability and
translation quality. Fonts and codec versions may affect byte hashes. If the
browser cannot encode or validate the WebM, the result is `incomplete`.
Inspect the animation and cues, fix the browser and rerun. No video publication
or substitute text post is claimed for that missing attachment.

The personal Marketing agent selects a guide with local extractive inference,
disconnects and reopens before synchronization. A scripted operator, Community
responder, independent reviewer and owner exercise real permission, consent,
delivery, correction and readback code. Account setup, grants, connection
approval and the testnet rights check use synthetic decisions on an empty
workspace. There is no live provider or model bill. The zero local rate
excludes machine costs. The file feed has no audience measurements, reach,
requester confirmation, build evidence or return evidence. Those metrics remain
unknown. The operator and transport checks in the second command use an
in-memory HTTPS substitute.

## Enable an optional project destination

The [X and Reddit controls](project-accounts.md) remain separate. Their
existing permissions do not authorize this path. A deployment may opt in
through trusted Python code after authenticating each role. The portal exposes
standing permissions under **Learning** and channel receipts in **Resources →
Project accounts**. It does not accept a destination host, path or provider
credential. Keep these values and the owner operations out of prompts.

1. Choose one destination. For a local project archive, pass
   `project_channels.Folder(directory, uid, handle, revision)` an existing
   project-owned directory, a dedicated numeric ID string, a plain project
   handle and a positive connection revision. Use a separate directory per
   account. For a self-hosted bot, use
   `project_channels.Mastodon(host, uid, handle, revision, credential)`.
   The host is a fixed approved DNS name. The callback reads the dedicated
   account token from the host's credential service at each step.
2. Bind the driver to the running workspace with
   `channel = org_distribution.Channel(swarm, driver)`. The operator requests
   this exact identity with `channel.request(member_id)`. A request creates
   local tables and a pending record only. The portal shows the request.
3. The custodian checks identity, automation disclosure, rights, service
   policy, requester safeguards and rates. After explicit owner approval use
   `channel.approve_account(custodian=desk, policy_confirmed=True, modes=modes,
   responder=community_id, fee_micros=ceiling)`. Limit modes to those needed
   from `text`, `media`, `reply` and `correct`. Only Community can receive
   reply authority. Supply a confirmed maximum for each complete operation
   including its identity reads, preflights and bounded processing checks.
   Set zero only when inclusion is confirmed. A positive rate holds the
   maximum until actual billing can be reconciled.
4. In Learning, grant only the named actor and destination revision needed
   for each action. Set daily counts, expiry, total and per-action limits,
   required evidence and a correction plan. Observation and local provisioning
   are separate targets. Each publication type has its own target.
   `channel.provision()` creates the file identity under a provision grant or
   verifies the existing bot under a read grant. A missing creation receipt
   allows only a read of the original file.
5. For a reply, the custodian first checks a public, explicitly addressed
   native question. Use `proof = channel.inspect_question(parent_id)` and,
   after confirming consent, `channel.consent(parent_id, proof, allowed=True)`.
   This consent expires in one day. Withdraw it with `allowed=False`. A fresh
   preflight compares the exact account, question, author and revision before
   submission. Editing the question or withdrawing consent blocks the reply.
   The filter cannot detect every phrase or off-platform change. Use manual
   handling when unsure. The stored proof is a digest.
6. The operator calls `key = channel.draft(actor, mode, copy, reference="networks")`.
   Supply `parent` for a reply or `prior` for a correction to a verified
   project publication. For media pass the current reviewed storyboard
   binding as `story` and the exported bytes as `video`. Only original work
   with one matching reference and the required rights review is accepted.
   The reviewer checks the actual bytes, claim stage, caption text, source,
   platform fit and disclosure in `channel.proposal(key, reviewer)`. The
   current direct manager records `channel.review(key, reviewer, digest,
   approved=True)` or declines. Author and reviewer must differ. Review
   never submits the message.
7. Choose **one** dispatch path. A trusted operator adapter calls
   `channel.deliver(key, video=video)`, omitting video for text. For a
   selected personal result, construct
   `agent_connector.Studio(swarm.db_path, actor, transport=org_distribution.Publication(channel, key, video=video))`
   on the same workspace. The owner must authorize that exact association
   for `publication`. The selected completed result must match the reviewed
   `body` and current objective. The authorized channel supplies the bound
   disclosure, source and optional attachment. Reconnects check the existing
   receipt. The grant claim supplies the one cost reference. See
   [the local connector example](../scripts/media_pilot.py).
8. `channel.status(key)` reports the last receipt. Acknowledged processing
   can resume via `channel.deliver(key)` with the same upload ID. It never
   repeats the upload. A different, blank or null media description leaves
   the job `processing` with a `media_description_mismatch` hold. Check the
   existing upload with the custodian before resuming. An omitted field is
   supported unless an earlier conflict requires explicit confirmation.
   Only a ready response with the reviewed description clears that hold.
   The same grant claim covers the first delivery and up to two resumes.
   If all three attempts still lack confirmation, resolve the `unknown`
   receipt manually. `accepted` means the provider returned a native
   submission ID. `channel.observe(key)` checks the account, exact source
   text, parent, attachment ID and any returned native media description
   separately and marks a matching
   publication `verified`. Folder readback also compares the file hash.
   The remote instance may transcode media. A verified result records the
   latest available reply, favourite and reblog counts. Missing counters
   remain missing. A correction is a reviewed follow-up on the original
   thread. An answer to a person cannot start a second automatic reply.

### Mastodon approval and limits

The instance owner must approve bot use and the selected kinds of content.
An authorized human handles registration, account verification and OAuth.
Use a dedicated bot and only the scopes required by that instance for
[account identity](https://docs.joinmastodon.org/methods/accounts/),
[media upload and processing](https://docs.joinmastodon.org/methods/media/)
and [public status creation and source readback](https://docs.joinmastodon.org/methods/statuses/).
Check identity access, `write:media` for media, `write:statuses` for posts and
`read:statuses` for verification. Before external use, validate those scopes,
the bot flag, WebM support, copy and attachment limits, native parent IDs,
rates, platform opt-outs and readback on the approved instance. No live
instance was exercised here. The worker does not discover servers, create
remote accounts or bypass sign-up, visibility or consent checks.

### Missing receipts, migration and rollback

Use `channel.cancel(key, actor)` for an unsent draft. Stop and revoke or pause
the corresponding grant to block new work. A request already sent may still
arrive. Never resubmit an uncertain write. Inspect the original account. If
you find a matching native status, use `channel.observe(key, candidate=native_id)`
under a fresh read permission. Reconciliation checks the dispatch time for
a remote candidate. A held upload with no status needs manual review, including
any unattached files. After stopping the worker and positively confirming
absence, the owner can call `channel.retire_unpublished(key, custodian=desk,
proof=evidence_reference, confirmed_absent=True)`. This archives the operation
and preserves the block on reusing it.

No new credential or account is inferred during upgrade. The first request
creates the additive tables inside a workspace transaction. Existing
workspaces stay disconnected. For a changed credential or scope, reconcile
prior operations first and issue a higher connection revision and fresh grants.
Before rolling back, stop workers, reconcile exceptions, revoke the affected
standing grants and connector authorization, remove the host binding and
retain the workspace receipts. Native posts and local exports need separate
custodian handling. Earlier builds cannot inspect these new receipts.
