# Syscoin Studio agent acceptance

> **Historical acceptance record.** The prototype tables and commands below describe the pre-retirement source at `b949c378b9b1ed57fa40874834427c67d76d21ba`, including its now-removed hosted execution and fixed operations demos. Do not run them on a current deployment. See [current independent agents](independent-agent.md) and [retired diagnostics](retired-hosted-diagnostics.md) for the current boundaries.

> Historical qualification record. Commands and tables below describe the earlier prototype at `b949c378b9b1ed57fa40874834427c67d76d21ba`, before retirement of centrally hosted execution, formation, migration and automated project enrollment. Reproduce those prototype diagnostics in an isolated checkout of that revision, not this coordination-only release. Current agents join through signed invitations and own their inference, credential and memory stores. See [the coordination core](coordination-core.md) and [the independent agent](independent-agent.md) for the supported paths.

## Follow-up to the `616122b` review

Run the [supervised build challenge](agent-cooperation.md) to exercise worker-selected routes, peer requests, local synthesis, independent tool review, rejected replacements and evidence withdrawal together. The [peer comparison](independence.md) also runs through normal goal dispatch. See [per-goal permissions](agent-discovery.md), [inference accounting](agent-inference.md), [retained tool tests](agent-tools.md), [research checks](research-assignments.md) and [cost attribution](objective-costs.md) for the corresponding upgrade behavior.

## Previous qualification at `10ee636`

The independent runtime is a local candidate. Its tested commit is `10ee6361412bef1d5258516c6cd634ba82d0764f`. The patch in the review bundle applies to Studio's CPU and Calendar release `c72a02a56a17fc3f62107170e2b782fb22440282`. The runtime, external integrations and test fixtures remained separate from that release. Membership and settlement remain deferred.

**Latest checks** covered 3,693 Python tests with disposable PostgreSQL, 391 offline Chromium tests and four gateway tests. They passed. The printed results of the supplied diagnostic runner still need interpretation as explained under [Run the checks](#run-the-checks). An earlier reviewer ran 31 tests of primary inference during optional Calendar work. Changing the available provider prevented a stale answer. Changing an invitation left pending decisions and scheduled work intact.

The original review used `7c57e1e`. The first local rehearsal on `de9ece2` passed 3,609 Python, 378 Chromium and four gateway tests. The mission reviewer ran 83 separate cases on that version. Earlier migration trials used workspaces from `d68b95f`. The new run repeated the independent worker, two-worker handoff, equal-budget comparison and accelerated team trials and built a fresh wheel. It used local models, test accounts, simulated external responses and accelerated clocks. No public publishing, live server administration or paid inference is part of those trials.

The **Pressure-test Syscoin Education Studio** group gave a scoped **PASS** on `10ee6361412bef1d5258516c6cd634ba82d0764f`. All 17 new checks passed. They included a real upgrade from the earlier implementation and a new, fully supported review that restored legitimate standing. The group ran 498 saved checks, eight index-only retests and those 17 new checks. Of 523 executions, 515 passed and eight stopped at old index names. All eight passed in the separate retests with only those expected names updated. Those counts include repeats.

My local replay counted the saved index check once, for 430 agent cases and 67 on the separate Calendar branch. Of these 497 checks, 490 passed unchanged. Seven passed with the two expected index names updated to v5. The handoff preserves both sets of results. A separate reviewer passed 33 numeric assignment cases and four upgrades using actual earlier approvals. All workspaces were disposable and external providers were simulated.

The Calendar-only fix at `90f688481948c2b1076a57675c1c56ff7864150c` is an alternative to applying the whole runtime patch. It excludes private account and note requests from later automatic invitation reviews. Its 2,976 Python, 359 browser and 4 gateway tests passed. The reviewed code remains local. Neither patch starts a Meet participant or authorizes Live audio.

## What the trials establish

| Trial | Observed | Limit |
| --- | --- | --- |
| Independent worker | With the Studio workspace absent, a local Qwen decision selected practice and switched to BM25. After the first worker exited, another process recovered the same private identity from encrypted PostgreSQL, ran the generated parser, answered `mylib` and returned that answer once after two reconnects. A private note stayed private. | The personal database and CPU inference service were available on loopback. The worker was terminated deliberately. This does not exercise a regional database outage. |
| Collaborating after restart | Under the same seven-call limit, the agent identified 3/6 package names alone in four attempts and 6/6 with an independently checked peer tool in seven attempts. Both left an unsupported input unsolved. Withdrawal stopped later use. | This compares identical synthetic logs. Authoring and evaluation occur before the matched budget. It measures utility on this task only. |
| Team working from one objective | Aster's board preserved the failed first method. The team compared alternatives, returned independently checked evidence, revised a draft, recovered a service and produced a captioned lesson. Successful builds and returns were 5 and 2, then 6 and 5, then 6 and 5 out of six each. A withdrawal retired both recommendations. | A programmed set of offers, synthetic participants, simulated approvals and accelerated time exercise real scheduling, work and evidence checks. They cannot establish how people will behave or how often a live model will choose the right action. |
| One operator with 42 agents | Three fresh PostgreSQL pools recovered the same 42 personal identities. Fourteen participants had relay access. Seven jobs produced 42 relay receipts and no duplicate job on the final resume. No personal database files were used. | The operator retained one root key in a trusted process. The shared test workspace and activity artifacts are separate files. Independent operators should have separate databases and keys. |

### A task accepted before Studio shut down

The local handoff also tests a coordinated start and a full outage. Its executable is `evidence/models/studio_outage.py`, next to the model harness. Use a disposable Unix host with PostgreSQL server binaries, the installed wheel with `cloud` and `tools`, and the CPU model started as in the inference guide. Run from the extracted handoff directory with a new output folder.

```sh
python -I -B evidence/models/studio_outage.py new-outage --port 8080 --pg-bin /path/to/postgres/bin
```

The test started three local PostgreSQL servers. Engineering sent Bina a task through Studio and she accepted it. The test stopped the shared server and confirmed a new connection failed. A personal worker used Qwen to choose practice and BM25. The local generator built an executable parser and saved the choice. The process exited. The author’s personal database then stopped and restarted with its data intact. Three fresh installed worker commands, each given just the personal slot, reported ready, completed and idle. A worker queued the correct response while the shared server was still offline.

After Studio came back there was one reply to the original request. The parser was unavailable to the requester until a separate identity verified two held-out logs. A second agent used the tool on another new case. Withdrawal prevented reuse. Three PostgreSQL stores and 15 worker and reviewer processes ran on one trusted machine. The test used the real database adapter and a previously successful prompt. The test organizer selected the assignment, review criteria and exchange sequence. It left paid services, the hosted deployment and production work untouched. The two-process recovery test in the source tree remains available separately via `scripts.cloud_restart`.

In a separate run, every offline step used the installed worker with only `--decide personal` and private host settings. The first request relied on a saved route preference. A different route handled the summary. The operator revoked the Studio link before the first reconnect. Two attempts held the queued answer without adding a workspace event. The agent kept its finished result. For that control replace `studio_outage.py new-outage` with `revoked_return.py denied-return` in the command above.

### A new parser after losing the author process

Two additional runs used one CPU model decision each. A separate operator ran the consumer. Each run started with fresh log delimiters, two examples and no Studio workspace. The local model chose practice. The agent generated WebAssembly and chose BM25 for the next step. The first worker then exited with no chance to finish the task.

A new worker loaded the encrypted personal record, recalled its private note and completed a third input. Only then did the harness create a team workspace. An independent identity checked two additional logs. A second operator's worker used the approved parser on a sixth input and a duplicate request returned its original receipt. Withdrawal blocked the old reference. Both tools were replayed successfully on all six cases each. The review bundle has the generated programs, test logs, worker reports and replay commands.

The eight processes per run used two independent local PostgreSQL servers and separate operator keys on one trusted computer. The harness chose a prompt that had worked before and supplied the review and transfer steps. The agents did not need live service credentials. This measures recovery and utility on the example task. It gives no guarantee of unsupervised programming reliability.

### Full database recovery

The connection pool trial above keeps the database online. A second run stopped a new disposable PostgreSQL instance three times. Each phase started a fresh database process and a new worker. The first two jobs survived the first stop. All seven jobs finished on the next run. Both later reopens preserved the same 42 identities, 42 collaboration receipts, encrypted revisions and final report. The operator retained the storage key and data directory between phases. This checks orderly shutdown and recovery on one machine. Loss of the operator key or the database volume still requires a separate backup.

The review bundle includes the harness and summarized observations in `evidence/independent/`. From the extracted `source/` directory, with the [test dependencies](#run-the-checks) installed and the media prerequisites set, run the following as an unprivileged Unix user. Supply a PostgreSQL binary directory containing `initdb` and `pg_ctl`. The cluster uses only a private local socket and is removed afterwards.

```sh
python -B ../evidence/independent/restart_fleet.py /path/to/postgres/bin
```

### Two independent worker deployments on one test host

Mika and Bina used different temporary PostgreSQL servers and different keys. The installed package ran in 12 separate processes. Four ran without a Studio connection while the temporary team workspace was absent. Mika finished a private check. Bina learned a parser, executed it after another worker restart and selected its answer for delivery. Two reconnects produced just the question, acceptance and one answer. The workspace received neither notebook. The handoff bundle includes the test harness and trace in `evidence/independent/`.

This used two loopback databases and an already trusted local adapter for the shared workspace. The fixture operator controlled the host. A remote operator still needs a trusted connection to the collaboration service. No public registration protocol or unattended deployment is included.

## Requirement and evidence map

Paths below are relative to the checkout. Python implementation names refer to `studio/<name>.py`, suite names to `tests/test_<name>.py`, commands to `scripts/` and browser checks to `tests/cloud_portal.cjs`. The guides include the relevant operator controls.

### Verified regressions

| Brief | Changed code | Tests and observed evidence | Remaining limit |
| --- | --- | --- | --- |
| 1.1 [Research scope](research-assignments.md) | `org_research`, `org_evidence`, `org_quality`, `org_runtime`, `portal/research.js` | `org_research_scope`, `org_research_routes`, `org_quality`. One answer against four subjects stayed pending with zero credit and low effort after restart. Four supported answers counted once. A separate scope decision could authorize a new version. Missing, repeated, unresolved and unsupported results failed. A sourced negative passed. | The owner or an independent reviewer still needs to approve the correct subjects and judge the evidence. |
| 1.2 Duplicate credit | `org_evidence`, `org_research`, `org_reviews`, `org_growth` | `org_research_scope`, `org_quality`. The original, exact replay and punctuation change gave cumulative counts 1, 1, 1. Reordered sources do not create evidence. Distinct observations can count. Cached executions kept the original identity. | The key uses recorded claims and evidence. It cannot establish the truth of prose by itself. |
| 1.3 [Historical work](project-credit.md) | `org_signoffs`, `org_projects`, `org_reviews`, `org_growth`, `org_contributor`, `org_store` | `org_signoffs`. Unconfirmed legacy links gave neither acceptance nor reviewer credit. Unsupported promotions lost their effect on effort, selection and earned model choice. Repeated upgrade added zero receipts. A new submission and independent review restored eligibility. | Historical records remain for inspection. Ambiguous records require reassessment. |
| 1.4 [First build and return](developer-builds.md) | `org_developers`, `developer_evidence`, `zksys_sample`, `org_community`, `org_study_evidence`, `portal/community.js` | `developer_outcomes`, `adaptive_developer_pilot`. Zero builds with five follow-ups was inconclusive. Real local sample executions, witnessed distinct challenges, consent, deadlines, missing data, regression, repeated participation, automation and withdrawal were checked. | Each cohort needs complete first attempts, at least five builders and a 60% build floor. Return is a new diagnosis between 24 hours and seven days after a first build. Trusted witnesses and real participants are still needed to measure adoption. |
| 1.5 [Attribution](objective-costs.md) | `org_expenses`, `org_cost_sources`, `org_study_expenses`, `org_outcome_costs`, `cloud_usage`, `portal/learning.js` | `org_expenses`, `expense_migration`, `expense_reconciliation`, `org_outcome_costs`. One invoice across two readings counted 1,250,000 microdollars. The three-call test attributed two primary calls and one helper. Sessions, voice, compute, tools, failures, split bills and delayed prices retain their usage references. | Cost per outcome is conditional on independent evidence and known prices. Unpriced labor and machine time remain unknown. |
| 1.6 [Social observations](project-accounts.md) | `cloud_public`, `org_public`, `org_social`, `portal/public.js` | `public_measurements`, `public_cooldown`. A simulated 429 on the first sample led to a delayed read and follow-up, yielding two observations and one write. Delays, expiry and missing counters survived restarts. | Production provider limits, audience and outcomes were not measured. |
| 1.7 [Original media](cloud-members.md) | `cloud_understand`, `cloud_media`, `cloud_turn`, `org_primary`, `portal/media.js` | `cloud_understand`, `org_primary`, browser checks. Compatible audio and video used their approved paths. An incompatible alternate ended as unavailable for each recipient. The queue rechecks route changes. | An accepted request alone cannot prove how a model understood the full recording. Live model support remains account-specific. |
| 1.8 [Large CI runs](draft-correction.md) | `cloud_github`, `cloud_pull`, `org_ci_followup` | `github_pages`, `cloud_revision`. The required check passed or failed correctly at both 100 and 101 checks. Larger sets, duplicates, partial pages, different heads and incorrect apps were tested. | Exceeding the bounded page budget holds repair. Live GitHub validation remains separate. |

### Working with or without Studio

| Brief | Changed code | Tests and observed evidence | Remaining limit |
| --- | --- | --- | --- |
| 2 [Independent runtime](independent-agent.md) | `agent_core`, `agent_hosted`, `agent`, `agent_cli`, `agent_store`, `cloud_turn`, `pyproject.toml` | `agent_runtime`, `agent_worker`, installed wheel. The same step interface drives standalone and reserved hosted turns. An empty installation initialized an identity, ran local text work and kept goals, preferences, checkpoints, notes and evaluations across restart. | Local text inference is available with the standard library. External models, the protected database and Wasm tools have separate dependencies. Existing hosted turns still use the team's scheduler. |
| 2 [Disposable workers](agent-postgres.md) | `agent_postgres`, `agent_cloud`, `agent_worker`, `scripts/cloud_restart.py` | `agent_postgres`, `agent_cloud`, `team_postgres`. Encrypted per-agent database images survived loss of a real process. One operator also opened 42 distinct slots. A cancelled transaction did not replace the committed image. | This is one trust boundary per operator. The worker can read an unlocked slot. Keep the database and its root key available independently of Studio. The storage protocol replaces a bounded image on commit. |
| 2 Migration, export and restore | `agent_migration`, `agent_store`, `agent_cloud` | `agent_migration`, `agent_postgres`. A preview and explicit personal note selection kept other members, team history, provider access and grants out of the personal transfer. Returning preferences twice did not reapply them. A later hosted edit blocked rollback. | A portable file contains private text. Protect it separately. Migration leaves the hosted history and active team work in place. A restore starts with local capabilities. |
| 2 [Disconnected work and relay](agent-relay.md) | `agent_connector`, `agent_relay`, `agent_actions`, `agent_social` | `agent_connector`, `agent_relay`, `agent_actions`, `agent_social`. Aster handed work to Mika, got the selected response and answered the owner. Restored copies, a changed workspace, a replaced contact, a stale grant and a lost receipt were exercised. Reconnect checked the original destination. Repeat receipt delivery did not repeat the effect. | Shared work waits during an outage. A personal task can still use locally authorized resources. Resolve an uncertain publication or paid call with its original provider before issuing another. No general exactly-once guarantee across unrelated provider accounts. |
| 3 [Primary choice](agent-inference.md) | `agent_inference`, `agent_models`, `agent_local`, `org_primary`, `org_routes`, `agent_hosted` | `agent_inference`, `org_primary`, `org_primary_receipts`, `scripts/compare_inference.py`. Two agents chose different primaries on the same task. Local CPU inference ran via llama.cpp. OpenAI Responses and Anthropic Messages were tested through their transport contracts. Fast, fixed, economy and measured policies, a first-call override and a later switch were exercised. | Providers are selected from configured destinations, credentials, supported input types and budgets. An alternate text route does not acquire the OpenAI media, managed session or child-tool interface. No billable endpoints exercised. |
| 3 [Method selection and evidence](agent-decisions.md) | `agent_decisions`, `agent_practice`, `org_primary`, `cloud_turn` | `agent_decisions`, `agent_decision_cli`, `org_primary_receipts`. Requests retain route, effort, latency, cost coverage and observed quality. Checked preferences can be withdrawn or undone. Failed providers, unsupported inputs, an exhausted allowance and an unknown result held. Compatible routes exercised context selection, lookup and delegation. | Standalone model selection of the next action uses `--decide`. The default can run local work without that extra call. Measurements need an independent check and enough comparable observations. |
| 4 [Writing programs](agent-tools.md) | `agent_authoring`, `agent_synthesis`, `agent_tools`, `agent_wasm`, `org_generated_tools` | `agent_authoring`, `agent_tools`, `generated_tool_turn`. From unfamiliar labeled logs the learner generated a new typed parser during the run, compiled and tested it outside the worker. A separate trial executed model-supplied WAT and rejected a revision that broke a prior test. No new service permission was created. | The learner covers a bounded class of text routines. Authored Wasm has no ambient host access and uses bounded memory, fuel, output and time. A missing runtime holds execution. The small real Qwen model proposed programs on three open-ended prompts and supplied no working WAT. The successful direct WAT author used scripted model output. |
| 4 Distribution, evaluation and rollback | `agent_tools`, `agent_connector`, `org_generated_tools`, `scripts/replay_agent_tools.py`, `scripts/independence.py` | `agent_tool_recovery`, `generated_tool_turn`, `agent_practice`. A second agent checked hidden cases. A third discovered and used the approved digest after restart. The weaker revision failed and the working version remained usable. Withdrawal invalidated subsequent use and endorsement. The matched comparison is above. | Approval covers an exact version, dependency and evidence set. Caller authority still governs external operations. A held or missing capability must be replaced or reviewed. Prior numerical tools remain available. |

### One objective across teams

| Brief | Changed code | Tests and observed evidence | Remaining limit |
| --- | --- | --- | --- |
| 5 [Aster and the team](team-pilot.md) | `agent_mission`, `agent_relay`, `scripts/team_pilot.py`, `scripts/team_postgres.py`, `scripts/team_activities.py` | `agent_mission`, `team_measurement`, `team_pilot`, `team_postgres`. Volunteers, declines, help, alternate proposals and independent reviewers participated. Seven jobs finished across restart. The daily upper bound was 54/96 calls. Of 142 across the entire trial, 135 study calls and six engineering calls were simulated and one Marketing call ran locally. At 32/day registration stayed inconclusive. | The coordinator used programmed offers and checked receipts. External experience, labor and machine costs are unpriced. No person intervened between simulated steps. Missing evidence, new authority and unresolved external effects still require attention. |
| 5 [Community and research](replication-pilot.md) | `developer_evidence`, `zksys_sample`, `scripts/replication_pilot.py`, `scripts/replication_audit.py` | `replication_pilot`, `developer_outcomes`. The decimal-only method failed on 3/6. Another member independently replicated the handling of hexadecimal inputs on 16 cases. The failed method and its observations remained available after restart. | This checks the local sample with zkSYS Genesis chain ID 57057 (`0xdee1`). It does not establish that this is the most common obstacle among real users. |
| 5 [Engineering](engineering-revision.md) | `org_builder`, `cloud_revision`, `cloud_pull`, `cloud_github`, `scripts/engineering_pilot.py`, `scripts/engineering_revision.py` | `engineering_pilot`, `engineering_revision`, `engineering_search`, `cloud_revision`. A real local Git repository and executable tests produced two successive heads. A simulated authorized draft #25 had failing CI, received a revision to the same draft and passed. | GitHub, hosted execution and CI used local contracts. Validate a single-writer branch, exact app, grants, failed check, revision and readback in an authorized test repository before enabling. Merge and deployment require separate authority. |
| 5 [Media and project accounts](project-distribution.md) | `org_distribution`, `project_channels`, `org_public_media`, `scripts/media_pilot.py`, `scripts/encode_story.cjs` | `project_distribution`, `public_measurements`. Local Chromium produced and decoded a 22-second captioned VP8 WebM. A disclosed local project feed accepted a lesson, media, a reviewed answer and correction. Checks distinguished approval, submission, acceptance, readback and observations. | A member can use a shared tool or delegate production. Provisioning is limited to supported official flows. External X, Reddit and Mastodon calls were simulated. An operator still handles verification and unsupported enrollment. A delivered lesson alone earns no conversion credit. |
| 5 [Personal accounts](personal-social.md) | `agent_social`, `agent_social_cli`, `agent_actions`, `project_channels` | `agent_actions`, `agent_social`, `project_distribution`. The personal chooser selected a reviewed digest under its own scoped grant. A conflicting description stopped both personal and project sends. Correcting the same upload permitted one verified delivery. Tests covered changed accounts and missing receipts. | An agent can request signup through the Mastodon authorization flow. The operator completes terms, verification and any provider challenge. A private identity and an official Syscoin account have independent permissions. The runtime cannot register accounts on arbitrary platforms. Confirm actual OAuth, upload, response and correction behavior separately with an approved test account. |
| 5 [Operations](operations.md) | `org_rpc_maintenance`, `org_rpc_runbook`, `cloud_operations`, `scripts/ops_pilot.py`, `scripts/ops_probe.py` | `ops_pilot`, `ops_maintenance`. One standing mandate covered recovery, a failed rollout, verified rollback, indexed retry and a second outage. Independent checks rejected the wrong block. Across 100 lookups SQLite instructions fell from 1,229,700 to 1,300 at a cost of 45,056 bytes of pages. | Two disposable RPC processes shared one host and synthetic blocks. Only approved testnet procedures can run. Qualify the helper, independent standby capacity, traffic and rollback on separately authorized infrastructure. This measures local database work only. |
| 5 [Aster's evaluation](developer-pilot-adaptive.md) | `org_experiments`, `org_developers`, `org_learning`, `scripts/developer_adaptive.py` | `adaptive_developer_pilot`, `developer_outcomes`, `team_measurement`. The prior lesson was available for the next cohort. Five builders had two returns. The next two cohorts each had six builders and five returns. A negative repeat can retire advice. Withdrawal changed the final decision to gather evidence. | Trials report elapsed time, human actions, charges and unknown costs. The intervention tested the guide. No causal credit goes to the other work. Population effects require independent consenting cohorts. |
| 5 [Historical owner inspection](https://github.com/sidhujag/syscoin-education-studio/blob/772b886803c5f09a1cae67bfd1404fcdc56b76fe/docs/agent-inference.md#hosted-turns) | `cloud_inspection`, `cloud_learning`, `portal/oversight.js`, `portal/work.js`, `portal/resources.js` | `cloud_inspection`, `pg_inspection`, Chromium. Checked chosen and used model, measured steps, exact tool version, granted operations, pending exceptions, observations and cost coverage. The standalone CLI offers private inspection without a portal. | Hosted inspection covers what the team received. It cannot read another operator's private store. |
| 6 Continuity and regression | `org_signoffs`, `org_runtime`, `org_sessions`, `cloud_invitation_reader`, `org_calendar_updates`, `cloud_servers` and the modules above | `org_signoffs`, `cloud_session_outcomes`, `calendar_context`, `invitation_reader`, `cpu_readiness`, companion checks and full suites. Preserved owner escalations, cache age, outage rearming, startup after a pin change, exact numerical JSON, storyboards, coaching, explicit attachments, targeted handoffs and evaluator-approved revision. Unrelated completions held. | Calendar evidence and Meet participation are separate. A missing invitation alone does not prove cancellation. These tests do not admit anyone to a real call or install a CPU image on a server. |

### Additional pressure tests

| Requirement | Implementation | Evidence | Limit |
| --- | --- | --- | --- |
| Scope and credit after migration | `org_evidence`, `org_research` | `org_research_routes`. Numbered and bulleted lists kept the original four-client requirement. Reordered detached links, including groups in parentheses, and changed citation labels gave no new credit. An earlier database retained its audit history after recomputation and a second restart. | New source editions, signed quantities and meaningful inline labels can distinguish evidence. No general semantic equivalence test is assumed. |
| Selection across interruptions | `agent_local`, `agent_decisions`, `agent_inference` | `agent_decision_cli`. A tool step followed by an interrupted local selection no longer sends a paid default. A request with an uncertain receipt remains held after changing preferences. | An older checkpoint without a saved choice cannot restore one retroactively. |
| Local tools and recall | `agent_tools`, `agent`, `agent_cli`, `org_knowledge` | `agent_tool_recovery`, `agent_runtime`. A rolled-back authored version is historical. A new authorized retry can revalidate an unavailable runner. A contiguous nested phrase in a note is searchable in English or Spanish. | An explicit request ID refers to its original attempt. Personal search is lexical. |
| Cost per current task | `org_outcome_costs`, `org_experiments` | `org_outcome_costs`. Concurrent approval and withdrawal kept the organization total constant. Current-objective verification fell from one to zero and Aster's previous answer was held. Approval only on the earlier goal left the current answer usable. A pasted objective ID pulled its receipts into the comparison, even beyond the first eight goals. A change on either goal interrupted the stale answer. | Calculations use confirmed reported charges. A missing charge cannot establish a free task. |
| Compatible Meet voice path | `cloud_meet`, `cloud_voice`, `cloud-members.md` | `test_cloud_meet` and the local handoff's TLS replay used the pinned Attendee validator, a temporary secure loopback path and the real SDK. The participant received the expected synthetic audio. | The test used a simulated Live service. Calendar checks do not prove Meet admission, latency or speaker accuracy. |

### Reusing Marketing's work from a private account

The installed wheel also ran the [personal feed example](personal-social.md#render-reuse-and-correct-the-sample-clip) from an empty folder. Alex created a local feed with its own identity and permission, selected the WebM made by the team, verified the original and posted a correction. The feed contained one byte-for-byte copy of the clip. The permission was then revoked. No Syscoin login or live account was involved.

## Run the checks

Use a clean checkout, Python 3.14 with SQLite serialization, Git, Node, `playwright-core` and Chromium with WebCodecs. The personal package also supports Python 3.11 or later. From the repository root install the dependencies in a disposable environment. For a fully offline install start with the [prepared wheels](independent-agent.md#install-and-run).

```sh
python3.14 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt '.[cloud,tools]'
export NODE_PATH=/path/to/node_modules
export CHROME_PATH=/path/to/chrome-headless-shell
```

Use an empty disposable **loopback** PostgreSQL instance with test schema creation permission. Supply its connection string through `STUDIO_TEST_PG_URL` in the test environment. The worker uses separate secrets for a real personal store. Never point these tests at a running team or a production database.

```sh
python -B -m unittest discover -s tests -t .
node --test --test-concurrency=1 tests/*.cjs tests/*.mjs
```

`STUDIO_PORTAL_SETUP_TIMEOUT_MS` defaults to 20000 (allowed range: 4000–120000 milliseconds) for the offline portal fixture's initial navigation and ready-state wait. This accommodates shared test-machine contention without changing the normal four-second action/assertion timeout or any virtual-clock behavior check. Preserve the original timing failure if rerunning with a different setup allowance; it is not a successful behavioral assertion.

The Node command includes the gateway, portal, Apps, participants, presence,
call stage, conversation files and TURN relay suites. Run them serially on a
clean copy to avoid overloading Chromium or sharing browser state. A passing
subset is useful during iteration but is not a full release verdict. If a
suite or dependency cannot run, record that separately from passing checks.

Run the original review separately with `python -B /path/to/Studio-checks/run_checks.py`. That folder belongs to the supplied archive. It is unchanged. The baseline reproduced the eight issues. In the updated build the historical evidence case passed, but the runner still exits 1. Two assertions encode the earlier behavior. `check_mission.py` expects `review` and now observes `inconclusive`. `check_study_cost.py` expects 2,500,000 and now observes 1,250,000 microdollars. Use the permanent tests in this repository for the corrected expectations.

### Two matched demos

Keep the same private directory through these commands. No account, hosted scheduler, paid call or model download is needed.

```sh
work=$(mktemp -d)
python -B -m scripts.independence offline "$work"
python -B -m scripts.independence connected "$work"
python -B -m scripts.replay_agent_tools --out "$work/tools"
```

Compare `$work/offline/report.json` with `$work/connected/report.json`. The [paired demo](independence.md) identifies the process IDs, original failed answer, checks, current and withdrawn choices, final independent work and matched allowances and actual use. Compare `$work/tools/generated-v1.wat` and `generated-v2.wat` with `$work/tools/report.json` and the unseen logs. Keep the personal archive, transfer contents and databases private.

### A real local model and an accelerated team

For the first three commands start [the CPU model](agent-inference.md#try-the-same-decision-with-six-phrasings) in a separate terminal with its existing Qwen weights. Different models may decline the task. Stop that server after the trials. The team exercise uses its own local resources.

```sh
python -B -m scripts.local_choices "$work/choices" --alias qwen-local --port 8080
python -B -m scripts.local_choices "$work/typed" --alias qwen-local --port 8080 --typed
python -B -m scripts.cloud_restart --alias qwen-local --port 8080
python -B -m scripts.team_postgres "$work/pg-team"
python -B -m scripts.team_pilot "$work/team" --budget 96 --steps 2
python -B -m scripts.team_pilot "$work/team" --resume
python -B -m scripts.team_pilot "$work/limited" --budget 32
```

The local model chose practice and finished on three of six phrasings. It proposed a next step or declined on the remainder. In the separate typed trial all three actions were proposals. Inspect the restart output for two different process IDs, one personal identity and a single submission. Each team directory contains `report.json`, the assignment digests and `jobs/*/result.json`. Keep the unsuccessful run for comparison. The limited run used 29 calls at peak and reported the missing registration window. The temporary personal slots and keys in the PostgreSQL trial do not survive teardown.

## Migrate and roll back

A separate personal migration trial paused a goal in `d3d59127` after planning and before tool execution. The new installed wheel restored the export, recalled a private note, ran the saved parser and finished with BM25. A third process used the older version to reopen the completed export. The same agent, tool digest and three checkpoints survived. The tool ran once. This checks one ordinary completed task across these two versions. It does not establish that every previous version can read changes to the workspace database.

The research migration test reopened ten review records from `d3d59127` in a new process. Seven independent awards remained. One repeat and two one-subject answers to a four-subject request were held. Effort fell from two to one. The recorded answers, original votes and receipt history remained intact across two opens. Nine unchanged claims earned no additional credit. A new edition earned one award.

To test the last two upgrades together from the handoff folder, use `python -I -B evidence/migrations/recheck.py`. It needs Git and the testing environment. It recreates the v3 and v4 source differences in temporary folders and creates all sample data locally. The new v5 index also rechecks copies with a digit after a list marker. Across four v4 workspaces, every original vote, assignment, result, promotion receipt and other audit record in the 11 compared tables stayed intact.

**Check the effect on earned effort first.** I created two project workspaces and two scored research tasks with the earlier `d68b95f` code. Below are results from the updated package. Legacy work stays available for inspection.

| Earlier evidence | Before | After reopening twice | Required action |
| --- | --- | --- | --- |
| Explicit project submission with the matching version | Level 2 | Level 2 | None. Both acceptance and review kept their support. |
| Same project with the missing historical link reproduced by the supplied fixture | Level 2 | Level 0 | Review the held award. Submit and confirm the correct work revision. |
| Research with one or four recorded findings but no original subject list confirmed independently | Medium effort | Low effort in both cases | Reassess the original assignment and obtain new evidence. Four old findings alone do not prove what the original task required. |

The signoff command below reports project awards. Research has its own scope checks in the [assignment review](research-assignments.md). In the project trial both backups reopened at their original levels on the previous build. This was a disposable recovery exercise.

Back up the workspace and key material separately. Pause its writers. For a **local** workspace set `WORKSPACE` to the existing SQLite file and run the following from the repository root with a fresh backup name in a private test checkout. Use the [transaction-based preview](project-credit.md) for a hosted workspace. Do not run SQLite commands against PostgreSQL. The dry run lists awards to hold. Inspect the report before the first apply.

```sh
sqlite3 "$WORKSPACE" ".backup 'before-signoffs.sqlite'"
python -B -m studio.org_signoffs "$WORKSPACE" --dry-run > signoffs-before.json
python -B -m studio.org_signoffs "$WORKSPACE" --apply > signoffs-after.json
python -B -m studio.org_signoffs "$WORKSPACE" --apply
```

The second apply should add zero receipts. Independently re-review work with incomplete provenance. Never guess which work a historical reviewer intended. To revert an isolated rehearsal, keep writers stopped, restore into a fresh path with `sqlite3 restored.sqlite ".restore 'before-signoffs.sqlite'"` and compare identities, outstanding work and receipts before selecting it. Never restore over new work. A code rollback should retain the latest compatible data. When compatibility is uncertain, keep the host paused and reconcile later operations first.

For a personal store supply `AGENT_DATABASE_URL` and `AGENT_KEY` from the operator's secret store as in [the cloud setup](agent-postgres.md#run-a-disposable-host). Use an unused slot for migration. The default imports no notes. Back up the durable tables in one snapshot and keep a separate copy of the key. Test a restore in isolation before relying on it.

```sh
studio-agent --cloud build-1 migrate --workspace "$WORKSPACE" --member engineering --preview
studio-agent --cloud build-1 migrate --workspace "$WORKSPACE" --member engineering
studio-agent --cloud build-1 inspect
studio-agent --cloud build-1 goal "Which step failed?" --text "Compile passed. Linking failed."
studio-agent-worker --steps 2 build-1
studio-agent --cloud build-1 inspect
```

In the installed wheel rehearsal the migrated member finished the task, returned the revised preferences and restored the old values. The worker can take more than one slot. Schedule it only for the intended operator. Use `--decide` with an authorized structured route for an agent-selected first action. Keep independent operators in separate deployments. A scheduled personal worker is required if work must continue while the Studio deployment is down. Installing the package alone does not start that worker.

To exercise reversible preference transfer on a disposable workspace use these commands. Rollback applies only to the returned preference revision. It never deletes hosted history or rewinds completed service operations.

```sh
studio-agent --cloud build-1 preferences --voice ash --recall 3
studio-agent --cloud build-1 return-preferences --workspace "$WORKSPACE"
studio-agent --cloud build-1 rollback --workspace "$WORKSPACE"
studio-agent --cloud build-1 pause
studio-agent --cloud build-1 inspect
studio-agent --cloud build-1 resume
```

For a faulty method use [version rollback](agent-tools.md#approval-evidence-and-rollback) or [undo a model preference](agent-inference.md#policy-and-receipts). Stop new dispatches before reconciling a missing receipt. Keep the original request ID and check the external record under the original authority. Changing a model, restarting a worker or restoring an archive never proves a previous write failed.
