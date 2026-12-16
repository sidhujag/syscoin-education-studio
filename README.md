# Syscoin Education Studio

Use the [hosted Studio](docs/cloud-portal.md) to talk to Aster, follow work across Engineering, Developers, Marketing and Community, and review the results. The portal, background worker and PostgreSQL share one team workspace. Your laptop can be off.

**Start here.** Message Aster from **Team** or **Settings → Remote work**. Open any member for their private chat and one-to-one call. Aster can coordinate the team while you are away once you have enabled the worker and set an allowance.

- [How members remember, investigate and review each other’s work](docs/cloud-members.md)
- [Deploy the portal and configure the worker](docs/cloud-portal.md)
- [Give Engineering a pinned repository and review a tested change](docs/cloud-members.md#engineering)
- [Connect a separate Google Meet participant service](docs/cloud-members.md#google-meet)

## Desktop reference

The remaining instructions describe the earlier Mac application. It uses its own data and is optional for hosted deployments.

### Start with a question

Open the [dashboard](http://127.0.0.1:8765/) on the host Mac. The links below use the default port.

| Try this | What happens |
| --- | --- |
| “How are the zkSYS sequencer and RPC doing?” | A timestamped local answer separates RPC replies, block production and operator reports. |
| “Is the testnet bridge paused?” | Compare USDC and tSYS in both directions between Sepolia and Tanenbaum. |
| “What’s new upstream?” or “What’s on the Syscoin roadmap?” | Read recent public changes and the network status document. |
| “Can one hash earn both SYS and BTC? What would prove a BTC payment?” | A research team checks the sources and the reasoning. Expand a citation to read the original passage. |
| “Investigate the tests in syscoin/zksync-os-server#448” | The team uses the public change at a recorded commit. Replace the reference with another supported PR. |

**Ask the swarm** uses saved readings for status questions. **Investigate further** and new research use your configured model allowance. The settings beside **Ask** control the number of research assignments. Planning, follow-ups, writing and review also consume calls. Local demo mode uses no model.

Open [Manager](http://127.0.0.1:8765/manager/) for a written briefing, to direct the desks, or to follow a prior conversation. Use [Inbox](http://127.0.0.1:8765/attention/) for decisions and persistent problems. [Outreach](http://127.0.0.1:8765/outreach/) prepares local drafts and artwork.

## Work with Aster

Open [Aster’s overview](http://127.0.0.1:8765/organization/?view=studio) in the full Studio. One brief can go from Engineering through Aster’s technical review to Marketing and back to you. View the evidence and exact work at each step. You can prepare briefs with the team stopped. Starting the team and using your allowance are separate decisions.

The [owner guide](docs/studio-coordination.md) covers the private Standup, local acceptance, the difference between a public check and an operator report, and the [offline rehearsal for separate workspaces](docs/stage-organization.md).

## What makes an answer usable

A research run can use 2–12 assignments. A planner chooses the sources, agents check distinct questions and a coordinator considers follow-ups within the budget. During a run you can steer the next step or stop it. A call already in flight can still consume tokens. Studio records reported usage and discards its late answer.

The writer separates facts, inferences and assumptions. Two reviewers independently check the evidence and reasoning. After a correction both review again, up to three rounds. Repeated objections stop the cycle. An **Unresolved** result shows the remaining gap and the next check. **Refine this question** gives you the question back to edit. Related investigations can use prior limits as leads. They must cite fresh evidence for their conclusions.

For a larger production, choose **Interactive lesson**. [One hash, two networks](episodes/one-hash/README.md) is a hand-authored example with a [48-second vertical film](episodes/one-hash/one-hash.mp4).

![One mining job checked separately by Bitcoin and Syscoin](episodes/one-hash/preview.jpg)

## Run locally

Python 3.11+ with SQLite runs the dashboard, research workers and editorial desks. Start from this checkout.

```sh
python3 -m studio
```

Open [the local dashboard](http://127.0.0.1:8765/), [the personas](http://127.0.0.1:8765/personas/) or [the learning loop](http://127.0.0.1:8765/learning/). Demo mode exercises the workflow locally. For live model work, choose the Codex plan or OpenAI API option shown for your installation. In API mode the app reads `OPENAI_API_KEY` from its server process. To enter your existing key privately for one session, run `python3 -m studio --ask-key`.

### Use your Codex plan

On your Mac, `codex login status` should report a ChatGPT sign-in. If needed, run `codex login` and choose ChatGPT. To enable the personal login service with that account, run:

```sh
python3 scripts/install_login_service.py --provider codex
```

For a foreground run use `STUDIO_MODEL_PROVIDER=codex python3 -m studio`. The studio invokes the signed-in Codex CLI for structured general model work. The dashboard displays the plan windows reported by Codex. The service starts one model call at a time and checks the allowance before starting work. At 95% usage in a reported window it holds new requests. Other work on the same account shares these limits. The setting persists across service updates. `--provider api` explicitly switches general model work back to API credentials.

Local memory retrieval works in Codex mode. Private Daybreak reviews use their dedicated API credential. The Codex model defaults to the CLI choice. You can set `STUDIO_CODEX_WORKER_MODEL`, `STUDIO_CODEX_ANALYST_MODEL` and `STUDIO_CODEX_LEAD_MODEL` when installing to use models available to your account. [Non-interactive Codex](https://developers.openai.com/codex/noninteractive/) · [ChatGPT plan usage](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)

### Run the API-backed login service

For an always-on personal Mac, the following command installs a per-user login service and starts the local dashboard. The computer must be awake to work. Missed checks are considered on wake. Run the credential command if the service needs its own key.

```sh
python3 scripts/install_login_service.py --provider api
python3 -m studio.credentials
```

The login service runs a versioned copy from `~/Library/Application Support/Syscoin Education Studio/` so it can start without macOS access to Documents. Its private state is in that directory’s `.studio/` folder. The checkout records the active data path in `.studio/service-data-path`; the credential and owner commands use it automatically. Foreground installations use the checkout’s ignored `.studio/` directory. A running service picks up its first key within 30 seconds. Restart the service after rotating an active key. To stop the service, run `launchctl bootout "gui/$(id -u)/io.sidhujag.syscoin-education-studio"`. To remove startup at login, also remove its plist from your own `~/Library/LaunchAgents/` directory.

## Network and development

The Mac login service enables public checks and document updates by default. For a foreground server with the same public readers, use `STUDIO_MONITOR=1 STUDIO_SYNC_DOCS=1 python3 -m studio`. Set either switch to `0` to disable it. The installer retains these choices across updates.

* **About once a minute**, Studio reads Syscoin NEVM, Tanenbaum and zkSYS Genesis RPCs, both testnet Blockscout explorers and the mainnet and testnet Blockbook indexes and backends. A responding RPC can sit at an old head. A quiet testnet may be idle.
* **Bridge pause checks** use the [accepted v32 testnet controls](https://github.com/syscoin/zksys-bridge/blob/20ceaab28220dce7c6b6a0d8fb53054adc180eb9/scripts/deployments/tanenbaum-testnet/README.md#L74-L91) for USDC and tSYS on each destination. Studio reads the latest and finalized heights on each public RPC, calls the controls at those heights and compares the block hashes again. Older deployments stay out of current history and alerts. Each chain has one public source. The flags cannot confirm delivery, operator health or public launch approval.
* **Three distinct bad readings** create a grouped owner alert. Three healthy readings rearm the alert without resolving your inbox item. Repeated reads of the same operator report count once. Missing private telemetry is shown as unknown. Public health checks never sign, submit a transaction, restart a process or change a bridge setting.
* **Hourly**, the development reader samples the six most recently updated pull requests and latest release per repository in [its public list](studio/research_feed.py). It warms up gradually and backs off on limits. For an individual change use an exact `owner/repo#number` or a canonical GitHub pull-request URL. The investigation compares metadata before and after reading the first 80 file records. It quotes up to eight eligible files, states coverage and pins the head. This cannot establish CI results or deployment. It never executes pulled code. A 15-minute cache and three fresh lookups per hour bound on-demand reads. Ask about one PR at a time. A request for a particular head must match the observed commit. A merge alone does not prove a change is running on mainnet.
* **Every six hours**, Studio checks [Syscoin documentation](https://github.com/syscoin/sys-docs). A complete matching revision replaces the prior reading set for future runs. Failed refreshes keep the last complete copy. In-flight work retains the sources and models it started with.

### Optional operator readings

An existing observer can replace `operator-health.json` atomically in the active data directory. Send only this small status summary, with `observed_at` set to the actual sample time in Unix seconds. The example timestamp is illustrative.

```json
{
  "chain_id": 57057,
  "observed_at": 1797300000,
  "sequencer": "healthy",
  "bridge": "paused",
  "validators": "unknown",
  "servers": "healthy"
}
```

Use `healthy`, `degraded`, `paused`, `down` or `unknown`. For the sequencer only, use `idle` when the operator confirms that it is waiting for a transaction. A gap between blocks alone cannot confirm that. Omit any unobserved service. Reports expire after five minutes. The report must be a regular file of at most 4 KiB. Keep logs, hostnames and credentials out of it. Studio displays the local readings on this Mac. Only public readings can enter investigation evidence.

### Updating the Mac service

From a clean, updated checkout, run `python3 scripts/install_login_service.py` without a provider option to keep the installed provider. The installer checks for work in flight, preserves the port and data path, and verifies the revision before accepting the replacement. It attempts to restore the previous service if startup fails. If it reports busy work, let that work finish first.

[Service health](http://127.0.0.1:8765/api/health) reports the revision and worker readiness. Check the timestamps in **Network & R&D** for actual progress. The service runs while the Mac is awake and logged in. A stopped or sleeping host cannot alert on its own outage.

## What the desks do

| Desk | Beat | Default check-in |
| --- | --- | --- |
| Core Watch | Core releases, merge mining, finality and engineering trade-offs | Every 24 hours |
| Tanenbaum Lab | Wallets, NEVM, zkSYS, testnet evidence and how a demonstration feels to a newcomer | Every 36 hours |

Each desk sees its own notebook and references, prior choices, recent release signals and reader feedback. Its model can stay idle, write a personal field note, launch research or ask another desk for a contribution. The recipient decides whether to accept, reframe, decline or defer. Each message records how it serves Syscoin. The desk chooses its next step and can change its current interest. A field note can express an editor’s preference or uncertainty. Its identity and experience as an AI editor stay visible. A desk that commissions research passes its voice, brief and cited release evidence into the run.

At each check, the editor assesses whether its team can cover the work, an existing desk can contribute, or public evidence justifies a new specialist. The decision record preserves its choice and reasoning. A recurring gap can support an organizational role such as a curriculum editor, a cryptography beat such as post-quantum migration, or a philosophy beat examining what claims about AI coordination the protocol actually supports. In the same decision that creates it, the commissioning editor proposes a name, voice, coverage beat, optional release repository and check-in interval. An accepted proposal creates a specialist in **Personas** with its own notebook, memory, peer inbox and schedule. Open its commissioning record to see which editor identified the need, why, and which sources it cited. The scheduler staggers first check-ins around the desk’s chosen interval of 1 to 168 hours. Use **Check now** to ask it to decide sooner.

Find an editor by name or beat. Its **Voice, beat and schedule** settings apply only to that desk, and its **Field notebook** accepts your observations and questions. A demo specialist stays in the demo. A formed desk can go on standby when it has no work waiting. A new consultation or owner commission wakes it and preserves its notebook and decision history. An owner pause takes precedence. Live desks share the studio’s configured model capacity. External X or Instagram delivery requires a separate account route granted for that desk. The roster defaults to 128 places. Set `STUDIO_PERSONA_LIMIT` between 2 and 256 to change it. Each check can commission one specialist. The studio checks the proposed name and coverage against the current roster before accepting it.

**Starting a studio with live model access activates the two default desk schedules and consumes the selected provider’s allowance.** Pause desks or change the cadence in Personas. A scheduled decision uses one analyst call and can commission four assignments. An optional, independently configurable campaign follow-up loop starts paused. Offline demonstrations and live desk memories have distinct histories.

## AiDA memory

Jagdeep Sidhu and Ian Moore’s [AiDA whitepaper](https://superdapp.ai/assets/files/aida-whitepaper.pdf), particularly sections 3.1 and 5–6, describes importance, core memories, summarization, contextual retrieval and reflection. The original [Python memory implementation](https://github.com/SuperDappAI/ai-agent-backend/blob/a465691ae16daa2938d14d900f54d288c07388ad/generative_memory.py) scores experiences in context. Its [retriever](https://github.com/SuperDappAI/ai-agent-backend/blob/a465691ae16daa2938d14d900f54d288c07388ad/qdrant_retriever.py) retrieves semantically related memories and adjusts for context.

This implementation uses a local SQLite memory bank for each desk and execution mode. Notebook entries, decisions and reviewed work become episodes. Recurring observations with independent provenance can form a core memory. Recall combines lexical relevance, importance, recency and prior use. The API-backed login service enables OpenAI semantic recall for live decisions, using a bounded embeddings batch and cached vectors. Foreground servers can enable it with `STUDIO_SEMANTIC_RECALL=1`. Older material can be condensed on recall while its original record remains traceable. On a live check-in, the model may derive a new hypothesis from two or more recalled core memories. The Personas view exposes those parents. These engineering choices make continuity and provenance testable on a laptop. The original system’s Qdrant and embedding pipeline is a different retrieval implementation.

## How a lesson is made

1. The planner chooses questions, available tools and source assignments from the topic, editorial feedback and prior reviews.
2. Researchers inspect assigned primary sources in parallel and may propose a new question, tool or source. A coordinator decides whether to stop, narrow or delegate follow-ups within the original assignment budget. New evidence can trigger another review with findings from earlier waves. You can interject in an active run from the dashboard. Later stages see the new direction. Each report needs a matching quotation and an eligible citation.
3. The creative editor constructs a storyboard with interactive sequences, comparisons or checkpoints. The critic can approve it, return it for revision, or withhold delivery after rechecking.
4. Independent protocol and teaching editors vote, then a coordinating editor decides whether to release, revise, salvage or discard. The board can keep a cited fragment for future work. A revision can commission one linked child using the parent’s frozen evidence. Factual objections hold an episode out of distribution.
5. A reviewed result opens as an interactive episode with a portable HTML export, source notes and captions for X and Instagram. The local media worker renders reviewed live episodes when its binaries are configured.
6. Reader questions, review feedback, optional Postmill analytics and the editor’s next research question return to later planning.

| Job | Default OpenAI model | Environment override |
| --- | --- | --- |
| Desk decisions and coordination | `gpt-6.2-sol` | `STUDIO_ANALYST_MODEL` |
| Evidence extraction by default | `gpt-6-luna` | `STUDIO_WORKER_MODEL` |
| Creative direction, critique and revision | `gpt-6.2-astra` | `STUDIO_LEAD_MODEL` |

The lead tier handles creative direction and review by default. The planner can select the worker, analyst or lead tier for a research assignment and record why it fits the question. A researcher can recommend a tier for a follow-up. The coordinator decides whether to accept that choice, assign another tier or defer the follow-up within the existing assignment and call budgets. This choice is part of the planning or coordination call already being made.

Each campaign keeps the model configuration it started with. For a higher-capability model on every live assignment, set all three tiers to that model if it is available to your account. The coordinator can still direct the work and choose a tier. In Codex research assignments, the worker, analyst and lead tiers use low, medium and high reasoning effort respectively, including when they share a model. The dashboard shows configured models for new live runs and the recorded model, tier, reasoning effort and selection reason for each assignment when available. Demo mode illustrates tier choices locally.

All personas serve one Syscoin mission. A credential group describes an OpenAI quota boundary. Keys from the same organization or project that share limits use the same group. Credentials cannot increase a provider’s granted token allowance. To provision several credentials, use the hidden prompts in `python3 -m studio.credentials --pool`. Choose the general role for education and daybreak only for an approved defensive credential. The runtime balances requests across available authorized capacity, pauses a group on 429 responses, and stops the affected request on hard quota or revoked access.

An interactive lesson can queue 1–120 research assignments. API mode defaults to four workers. The Codex login service uses one model call at a time. Multiple assignments can be waiting for that slot. The SQLite queue leases work, bounds retries and records provider-reported tokens where available. Per-run limits include 145 model calls and role-specific output ceilings. A 100-assignment run with deterministic offline workers is part of the test suite. Actual throughput and cost depend on model access, rate limits and topic complexity.

## Research and tool discovery

The starting library includes pinned extracts of released Core code and current architecture, release-status, DA, zkSYS, PQ and comparison docs, plus the AiDA paper and an attributed research thesis. `python3 scripts/sync_sources.py` refreshes official GitHub excerpts. Restart the studio to use the refreshed pack in future runs. Each run freezes its own inputs.

The tool scout can inspect a named GitHub project such as [Postmill](https://github.com/postmill-ai/postmill-app) or search for a capability. Planners can choose local source lookup, inspect an upstream document for drift, or scout a tool. Additional working adapters appear when their entry-point digest and required binaries match their manifest in `adapters/`. The included `git_refs` adapter uses the installed Git client to verify release tags. To add an adapter, implement the JSON-in/JSON-out protocol shown in that directory and pin its SHA-256 in its manifest. Discovery records a candidate’s upstream identity, license and activity. Registering a candidate as an executable capability is a separate operation under the owner’s control.

## Prepare outreach

Choose **Prepare outreach** on an answered live investigation or a released episode. Select the channels and review the expected calls before starting. In Manager, after an answer with a single eligible result, “Draft this for X and Instagram” queues those two drafts directly. “Draft RUN_ID for X and Instagram” selects a specific result by its full ID. Either command uses the configured model allowance and links to that exact set. A set can include X, Instagram, Telegram, Discord, Reddit, a developer review brief, a media briefing and a partnership invitation. Each channel has its own format, copy limits and source list.

1. The writer receives the public evidence and prepares an attributed draft. An independent editor sees the proposed copy and its citations.
2. If the editor requests a change on an original draft, the writer can revise once. Changed copy gets another independent check. There is one additional attempt for a known length error. Interrupted provider requests with uncertain usage wait for your decision.
3. Edit a draft to request a new check. Studio never rewrites your edits on its own. Approval applies to the exact passing revision. A failed channel leaves other passing drafts available for review.
4. Export approved text or artwork locally. Instagram carousels support individual PNGs and a ZIP of the cards. A hold or a change to the original evidence stops export.

A present-tense network claim is tied to a fresh public reading. If the observation expires or a newer reading contradicts it, the set is withheld. For a lasting report, describe what was observed at a specific block or time. Recheck the network before sharing any operational update.

### Write under a recurring byline

The X project feed starts as **Syscoin Change Notes**. Each channel has its own defaults. Open [Channel voices](http://127.0.0.1:8765/profiles/) to change a feed or [add a contributor](http://127.0.0.1:8765/profiles/?contributor=new) alongside it.

1. Pick an optional pen name or write your own. Pip Sillinger asks what a flat chart means. Jules Vega tests an objection. Mika Chen makes visual puzzles. Ren Patel hosts a group challenge. You can also use a nickname or leave the feed unsigned.
2. Choose channels, audience and writing direction. Add a series or a short introduction if useful. The optional $SYS label appears only in the bio. Saving creates a local byline. It never registers a handle or schedules a post.
3. Choose a byline in Outreach. After one eligible answer, try “Have Jules Vega draft this for Reddit” in Manager if you saved Jules Vega for Reddit. Named and feed editions of one answer can coexist. Repeating a request reopens its set under the original byline, even after a rename.
4. The editor checks the words and evidence without the writer’s byline, tone notes or previous verdict. Studio shows AI use in the review screen. New exports carry a short Syscoin Studio credit and the sources. Existing drafts keep their saved text until edited.

Open the [Contributor desk](http://127.0.0.1:8765/contributors/) from a saved byline. Each channel can use its own bio and writing direction. An empty field uses the contributor default. A handle is a local suggestion, and marking a channel ready records your own setup check. Neither connects an account. Changing the public name, handle or effective bio clears the check. Two contributors cannot claim the same checked handle on one channel. The **Ideas** tab uses owner access and holds a private list for that author. Ideas, account handles and setup status stay out of writer and reviewer prompts. The writer receives the channel’s saved writing direction. **Browse episodes** opens the gallery in another tab with recent reviewed releases and the original Studio films.

For everyday writing, [Community columns](http://127.0.0.1:8765/columns/) lets you preview and copy your own note. It stays in the tab and uses no model calls. To give a reader material for their own independent take, choose **Copy sources** on a checked research answer. That copies public titles and links without suggested wording or private notes.

**Learn from approved drafts** is optional. The writer gets patterns from at most eight recent eligible approvals for the same contributor, channel and originating desk. Examples include length, opening questions and number of cards. The profile summarizes patterns across its desks. Named contributors keep their history when renamed. A channel feed keeps separate histories by editorial name. Held material and pending edits do not contribute. With learning disabled, the writer ignores earlier cues and new approvals add no samples.

Studio creates local editorial profiles. It does not open social accounts, send messages or make payments. Approval unlocks local exports. The separate Postmill integration below handles eligible episode media for previously authorized accounts.

### Check readership

[Audience](http://127.0.0.1:8765/audience/) shows each account’s latest seven completed UTC dates with data. Ask Manager “How many returning readers did we have on Reddit?” Changes compare the same account and source with the preceding seven days. Reader counts require a provider or owner report that actually measures readers. A change in follower count measures net growth. Views can include repeat visits. An account total cannot tell us which contributor brought a reader back.

A connected Postmill import can supply these figures. You can also import counts from an account you control. Here is an example file for `python3 -m studio.audience import week.json` in this checkout.

```json
{
  "from": "2026-11-30",
  "to": "2026-12-06",
  "channels": [
    {
      "platform": "reddit",
      "account": 1,
      "metrics": {
        "unique_readers": {"total": 125, "previous": 100},
        "views": {"total": 420}
      }
    }
  ]
}
```

Use a stable account number from 1 to 99 on each platform. Omit unmeasured counts. Importing the same source, account and week updates that observation. Studio validates the structure and labels owner imports. It cannot verify where the figures came from.

To use Postmill account metrics in an individual desk’s planning without granting delivery access, put an owner-controlled `audience-routes.json` in the Studio data directory. For example, `{"core-watch":{"x":"YOUR_X_INTEGRATION","reddit":"YOUR_REDDIT_INTEGRATION"}}` scopes Core Watch to those channels. If this file is absent, existing desks use their draft routing for analytics. Supplying an empty object disables this fallback. Delivery never reads this file.

## Video and distribution

For each new live generated film, Studio saves a timed storyboard and nine stills in
`.studio/renders/<run>.motion/`. The lead compares three layouts before the full render.
A separate analyst request checks the actual H.264 output against the storyboard at
half-second intervals, including the last partial contact sheet. These are sampled
visual checks. They cannot rule out defects between samples. The same process runs
independently for the social cut when routed.

The selected provider receives the episode text and JPEG stills. Each cut uses one
direction call plus one review call per 32 seconds, rounded up, within the existing
run budget. The dashboard includes reported motion token use. A busy provider can resume completed checks. A rejection, missing review
or file change blocks automatic delivery. Inspect `review.json` for the time, expected
result and visible evidence. Local command-line exports below bypass visual review
and do not count as approved. Authored films and scroll stories are unchanged.

Generated-episode video export uses Node 22+, Chromium and an H.264-capable FFmpeg. The renderer works locally and supports `CHROME_PATH`, `FFMPEG_PATH` and `STUDIO_URL`. The macOS login service also discovers an optional pinned FFmpeg wheel installed into the checkout’s ignored tools directory.

```sh
python3 -m pip install --target .studio/tools imageio-ffmpeg==0.8.2
node scripts/render-run.mjs RUN_ID ./episode.mp4
node scripts/render-run.mjs RUN_ID ./social-cut.mp4 --social
```

For the login service, run `python3 -m studio.credentials --postmill` to connect your existing Postmill instance. For a foreground server, connect your owned profiles in Postmill and set `POSTMILL_URL` and `POSTMILL_API_KEY` in the running studio’s environment. Once connected, the coordinator periodically imports bounded audience metrics into its planning context. The dashboard and CLI also support an on-demand import.

```sh
python3 -m studio.postmill accounts
python3 -m studio.postmill analytics --days 14
python3 -m studio.postmill draft --run RUN_ID --account INTEGRATION_ID --channel instagram --media ./episode.mp4
```

For automatic draft routing after a reviewed live persona episode is rendered, create local `.studio/draft-routes.json` with a mapping such as `{"core-watch":{"instagram":"YOUR_INTEGRATION_ID"}}`. For the login service, place this file in its active data folder. Each configured route creates a draft under that specific integration. Only a live campaign selected for release by the editorial board is eligible for distribution. A plain account string creates drafts. To grant a desk standing permission for an owned X profile, replace its string with `{"account":"YOUR_X_INTEGRATION_ID","action":"publish"}`. The worker rechecks the account grant and editorial hold immediately before submission. For generated video it checks support for the X AI disclosure flag and records Postmill acceptance. Instagram uses a draft for operator release because the inspected adapter does not expose the required AI-media field. The CLI and service use the same active data directory for receipts. If a delivery result is uncertain, check that channel in Postmill before taking further action. Studio keeps the warning visible and avoids a blind retry.

## Talk to the studio manager

Select **Manager** in the dashboard navigation. The first time you use a browser, **Unlock on this Mac** pairs that tab. You can also open **Open Studio Manager.command**, run `python3 -m studio.owner --manager`, or approve the code shown in the tab from the private checkout with `python3 -m studio.local_session approve CODE`. The manager session survives page reloads for up to eight hours while the service is running. The conversation and campaign receipts are saved in the studio’s local database. **Get standup** shows active live campaigns and reads the last 24 hours of live desk decisions, formations, editorial releases, videos and blockers. **Needs Jag** links to private items that require your judgment.

Ask “What happened on Core Watch’s latest campaign?” or give the manager a specific campaign ID. Follow the desk or campaign links in its answer. To start a research answer, try “Investigate which assumptions post-quantum ChainLocks rely on.” Ask “What did you find?” to check the latest work. For a lesson, ask for an interactive presentation. The manager picks an enabled desk. You can also name several desks in one request or use **Commission research** to choose a desk and assignment budget. Each receipt tracks the work from the queue to the run. A released manager commission renders locally. Publishing it externally is a separate operator action. When you request a presentation for your review first, the manager adds the prepared preview, video and proposed caption to your review queue.

For a web section, tell the manager “Create a scroll-driven Syscoin presentation for the data availability page. Animate a worked example and let me review it first.” The swarm chooses the story, diagrams and comparisons from its sources. After editorial approval, open the scroll-and-click preview from the Owner Inbox. **Download HTML** exports a self-contained page for website integration.

Ask the manager to change a desk’s beat or schedule, update its research interest, add a notebook observation, form a specialist, save public research material, or adjust the learning schedule. **Admin actions** lists the operations this installation supports. Select one to see its settings and run it directly. Actions that cite evidence let you pick a source by title or enter its ID. Recent receipts show the recorded outcome and a link to the affected desk, learning record or inbox. The manager can add a new owner question and report inbox status. Existing inbox items remain for Jag to review and resolve.

Give local API clients the manager-scoped bearer credential from `manager-client.token` in the service data directory. The manager can read existing inbox entries via `GET /api/private/manager/inbox` or `GET /api/private/manager/inbox/<id>`. These reads preserve each entry’s status. The owner credential grants access to the separate human inbox controls.

New research references carry an owner-supplied label. A campaign keeps the reference version it used when it started. Use `GET /api/private/manager` for the standup and conversation, `GET /api/private/manager/runs/<id>` for tasks and editorial decisions, and `GET /api/private/manager/desks/<id>` for desk activity. Send `text` and a stable `request_id` to `POST /api/private/manager/message`. Retrying the same request retrieves its original result. For a direct admin operation, use the action and argument schema in `GET /api/private/manager` and send `action`, `arguments` and a stable `request_id` to `POST /api/private/manager/admin`.

## When the swarm needs you

Open [Inbox](http://127.0.0.1:8765/attention/) and choose **Unlock on this Mac**. The dashboard shows counts while the private inbox keeps decisions, review requests and network notices ahead of imported conversations. Filter by priority or discussion, or search across titles, speakers and message text. A bookmark can open an older item on the correct page. If another tab changes the order while you move between pages, the list restarts on page one and tells you why. Browsing and filtering do not resolve items.

Select **Inbox** in Studio, then use **Unlock on this Mac**. To pair a browser from this checkout, use its displayed code with `python3 -m studio.local_session approve CODE --owner`. **Open Owner Inbox.command** and `python3 -m studio.owner` also open the inbox directly. Owner sessions survive refreshes and cover the private review queue in the same browser.

Researchers, critics and desks can send you the question they need answered and explain why. The inbox preserves a speaker’s objection and its source, flags requests for your personal position or release authority, and keeps linked work out of distribution while your judgment is pending. Acknowledge an item to mark it read. Resolve it when the editorial question is settled. You can save a response as a voice example for future private classifications by explicitly selecting that option.

In **Your response preferences**, you can inspect attributed examples of how @realSidhuJag handled public technical questions, framed a witness-encryption conjecture and argued for a decentralized view of intelligence. Desks can borrow a reasoning habit, such as asking how two protocols interface or identifying a premise on which philosophers could disagree. Each desk keeps its own voice and verifies technical claims against its assigned sources. Replies you explicitly approve as private examples stay with the owner inbox.

The login service checks issue conversations, PR conversations and inline review comments in Syscoin Core, Sysgeth, Pali Wallet and sys-docs every 30 minutes. The first check covers the previous hour. A dashboard badge shows how many items need attention. On macOS, the service also requests a local notification for new items, subject to your notification settings.

Run `python3 -m studio.credentials --x-mentions` to connect mentions of one owned X profile with a user-context read token. Paste an Instagram discussion or another source into the owner inbox when you want the swarm to consider it. Replies and notes in the inbox stay private.

## Private defensive review

A suspected code issue opens a private defensive report. Linked campaigns and their editorial derivatives stay out of distribution. The resolver checks official GitHub metadata, pins explicit references to a commit when possible and lists plausible alternatives when a topic spans several branches or PRs. A commit pin identifies the code under discussion. Deployment requires separate evidence.

Open the report from the owner inbox, or run `python3 -m studio.owner --security` for the review queue. Public discussion referrals supply references and version evidence to the reviewer. You can add a specific documentary question and supporting evidence as a linked follow-up. An authorized Daybreak Blue credential reviews the supplied material without tools. The original report, assessment and follow-ups remain in the separate owner-only database. The setup uses the access-program parameter documented in the [OpenAI Daybreak guide](https://developers.openai.com/api/docs/guides/daybreak).

## Editorial charter

Teach a mechanism the reader can inspect. Identify the network, release and threat model. Treat current mainnet facts, regtest implementation, proposed rules and attributed beliefs according to their evidence.

The project owner’s hypothesis is that autonomous agents may benefit from durable, independently verifiable commitments that survive changes in cryptographic assumptions. The studio can investigate which guarantees Syscoin provides, what depends on activation, and how other designs compare under the same criteria. Subjective sentience and the uniqueness of a blockchain design remain separate questions requiring their own evidence.

## Verify

```sh
python3 -B -W error -m unittest discover -s tests
node --test tests/*.cjs
```

The browser suite uses Node.js, playwright-core and Chromium. If they live outside the checkout, set NODE_PATH to the parent module directory and CHROME_PATH to the Chromium executable. The tests use disposable workspaces, simulated model responses and local browser fixtures. They do not qualify a live provider or external delivery.

Git contains the code, source pack, first episode and its video. Back up your active data folder privately to preserve memories, campaigns, account mappings and generated work. The foreground server uses the checkout’s `.studio/`. The Mac login service uses `~/Library/Application Support/Syscoin Education Studio/.studio/` by default.
