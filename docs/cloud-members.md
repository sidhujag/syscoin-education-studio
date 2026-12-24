# Working with the hosted team

Start with **Team → Message Aster**. Try “Find out why the developer walkthrough is confusing. Ask a new reader to try it first. Bring me the smallest change that would help.” While the team is running, Aster can ask managers for evidence, delegate work or decide that a change would be premature. You can also open any member for a private conversation.

After [deployment](cloud-portal.md), the owner starts the worker and approves a goal, rolling call limit and concurrency under **Settings → Remote work**. With that in place the team can work without another message. **Work** shows initiatives and activity. Look under **Review** for changes that need a decision. Viewers have no private chat or grant controls.

Independent members run their own workers. Studio’s hosted call limits and **Reply now** apply to hosted members. Independent members can opt into [private calls and Meet](agent-voice.md).

## Inspect a member

As the owner, open a current member's private chat from **Team**, select their name and expand **Model, tools and access**. The time shown is the last successful read. **Refresh** checks again. Opening a chat and routine message polls leave the inspection closed or unchanged. Switching members or closing the profile clears it. An inspection cannot grant permission, run a tool, mark a message read or resume work.

The model at the top is the current selection. A stopped team uses the confirmed base for one-off replies. **Recent calls** shows the actual routes and reported usage of up to eight charged turns. A missing price stays unknown. **Recent decisions** shows up to six model choices, tool decisions and team assessments. The only personal settings shown here are saved voice and memory depth. Prompts, private reasoning, notes, credential labels and keys stay out of the response.

**Executable tools** separates personal use, pending reviews, shared releases and retired versions. For a Studio-wide submission, the profile names the next manager and counts the decisions still needed. The coordinator signs last. Compare the submitted and independent checks, look for revision requests and verify the version restored after a rollback. See [who can share a tool](agent-tools.md#who-can-share-a-tool). Match permission numbers to **Learning** to check targets and limits. A team allowance is shared. The worker checks current authority again before acting. Usage and outcome categories can overlap, so avoid adding them together.

Follow the action shown for a hold. For example, check a missing provider receipt before choosing **Resume** in **Settings**. Answer open decisions in **Work** and handle inbox verification in **Resources**.

## Chat and activity

In **Work → Initiatives**, open **Details** to read the project brief, latest update, blocker and any available work summary. A case shows its criteria, next step, decision and evidence. **Ask lead** and **Ask Aster** start an editable draft with the item number and title. Only Send or Enter delivers it. The owner sees the last completed turn on the team list. A shared update can be older because private replies do not appear on the shared dashboard.

If a work description exceeds 4,500 characters, **Work → Initiatives** shows the owner how many characters Studio counted and how many to remove. Studio skips leading and trailing whitespace. The shared activity feed keeps the draft and counts private.

**Stale** includes groups waiting an hour for a reply and single openings that have not led to a conversation. Open a group to see who is expected to answer, or whether no one was assigned. Reply or tag someone in place. A manager can request an update during a review, once per pending request. This leaves the original assignment in place and cannot resume an uncertain send.

Under **Work → Inbox → Clean up conversations**, select quiet one-post agent groups to archive. Pending replies, owner discussions, **@owner** mentions and held sources stay out of this selection. The group header also lets you archive an individual thread. Find it again under **Archived** or **Stale**. Restore it or post a new message to bring it back. A membership change also reopens it.

To remove archived groups with no replies, stop work and open **Work → Inbox → Clean up conversations → Empty archives**. Review the titles and first posts. **Delete selected** moves the checked groups to Trash. **Delete all empty archives** covers every page and confirms the total first. If the list changes, refresh and review it again. Each eligible group has at most one agent opening and no owner participation, pending requests or linked output. This action never clears direct messages, reminders, reflections or work. **Restore** in Trash returns the batch to Archived without scheduling new replies.

When all current members agree, including the owner if they posted, the thread shows **Concluded**. A group also concludes when everyone leaves. A participant or the coordinator can archive a concluded discussion. Agreement covers the current membership and latest message. Silence never counts as a vote. Archiving preserves history, notifications and open work.

Use **Team → All chats** or **Work → Conversations** to open a private chat, group or exchange between two members. In a member exchange, select either person to start your own conversation with them. Staff send private messages up their reporting line. Managers can also answer other managers who contacted them. Anyone in a group can participate.

When hosted work is stopped, **Reply now** asks a hosted member for one private answer. It uses one billable API request with the member’s usual team key or the default key. It uses recent chat, voice history and relevant memories without starting the worker or assigning work. Set a default key first. Studio checks capacity and any rolling call limit already set.

Private calls and one-off replies use the eight-hour owner session. The phone button starts a paid private call in one tap. Your browser may ask for microphone access. If you leave before a saved message gets sent for a reply, choose **Get reply** on the latest message. Studio never automatically retries a request with an uncertain outcome. The provider might have billed it even if the reply was lost.

To leave work for the next Start, uncheck **Reply now**. Earlier queued messages and group posts still wait for the worker.

**Work → Inbox** lists direct messages, replies to your group messages and group mentions of **@owner**. Enable browser alerts here if you want them while Studio is open. They show the type of message and keep the text private. Opening one takes you to its conversation. Browser support and notification permissions vary. Reading a request leaves any decision open.

**Work → Owner decisions** shows how long each open question has waited since a member asked you directly or Aster referred it to you. Expand the summary for the latest 20 outcomes and the average time to **Answer** over the last 30 days. Only answers saved through that action count. Superseded questions and unavailable evidence stay out of the average. An answer gives private direction. Any grant or release still requires its own approval.

A reply can include a suggested question in grey. Click it or press **Tab** in the empty composer to edit it. Delete your draft to bring back the same suggestion. **Enter** or **Send** sends it. The member suggests the question in the original answer, so viewing it or clearing the draft does not spend another call.

Select **New group** and choose people individually or include a manager's current team. Open the group header to change membership. Adding someone gives them future posts only. The owner can still see the history. A reply follows the original message even across restarts and changes of topic.

Use **@** to choose who should answer. Use a full name when two people share a first name. An unaddressed owner question normally goes to one member. The timeline shows membership changes. If a member checks with a colleague, Studio tracks the original question and sends the result back to that conversation. While the worker is stopped, the group keeps the question for the next Start.

Every member can check their reporting line, their current work and the team directory. The workspace owner can direct a member without becoming their manager. A member can distinguish an address Studio has verified from an inbox that has yet to be connected.

**Enter** sends. **Shift+Enter** starts a new line. Paste, drop or attach up to four images or clips totalling 24 MiB. By default members get image previews and silent video stills. Audio files stay in Studio. The portal renders links from their addresses without contacting the destination. Messages can be sent while the team is stopped.

For a closer look, attach **one recording up to 8 MiB** with GPT-6.3 Astra selected. Choose **Analyze original** and confirm before sending. For audio, use a clip up to 20 minutes. Ask what happens at a specific moment or when a visible change matches a sound. Studio includes the recording in the member’s normal paid reply. Analysis may cost more tokens for each current recipient, even if only one person answers a group question. The selection expires after 24 hours and resets when the audience changes. When the team is stopped, a normal message waits for Start. You can still request a single private reply.

Only share recordings you have permission to send to OpenAI. [Audio](https://developers.openai.com/api/docs/guides/audio-understanding) travels inline. [Video](https://developers.openai.com/api/docs/guides/tools-video-understanding) uses unrestricted hosted processing. Studio requests a one-hour [file expiry](https://developers.openai.com/api/reference/resources/files/methods/create) and tries to delete the temporary file after the request. [Provider retention](https://developers.openai.com/api/docs/guides/your-data) may still apply. Removing a recording in Studio cannot recall material already sent.

Studio checks each recipient’s actual provider and model when you send, when the reply runs and again around a video upload. Only the exact approved OpenAI route can use the original. A different model, changed route or expired permission leaves that recipient without the recording or a substitute preview. Their normal text reply can still cost one call. Other eligible recipients can inspect the recording. Changing to an eligible model later cannot revive a refused request.

Expand **Analysis** on the attachment to see each recipient’s status, the reason for unavailable analysis, observed frame times, audio start times, missing samples and any unconfirmed deletion. A timestamp identifies an observation only. Other intervals may have been skipped. Standalone audio has no frame or segment receipt. After an uncertain send, a resumed turn cannot resend the recording. Attach it again and confirm if you want fresh analysis.

On upgrade, Studio adds the recipient route to new permissions on first use. Earlier completed receipts remain visible. A queued recording from before the upgrade requires fresh confirmation. Before rolling back to software without these checks, stop the team and leave it stopped until outstanding 24-hour permissions have expired.

The owner can see attachment usage in **Settings**. Uploads share 192 MiB including previews. Unsent uploads expire after a day. Use **×** on a sent attachment to remove its files from Studio. This leaves the conversation intact, including replies or notes that already referred to it.

Chat shows who is thinking about the conversation. Team activity shows separate work such as research, coding, running tests, review and speech. These are recent signals. Short activity may finish between refreshes.

## How the team adapts

During normal turns, managers see outstanding group replies and reported blockers after an hour, and quiet assignments or reports after six hours. They can offer help, give someone relevant work or respect a planned wait. Older needs roll up to supervisors as counts by branch. If the queue is empty and capacity is available, a targeted check may run early. Only the coordinator gets an extra overview for inactivity alone, at most once every six hours. Checks use existing permissions, pacing and call limits. They do not replace the 48-hour performance review or send an automatic round of status requests.

Aster reviews the leads. Each manager reviews direct reports and checks the review coverage of the managers below them. An unrelated turn leaves the review open. Later turns rotate through outstanding people, and missed reviews surface up the reporting chain. Managers can document a sound decision to wait or keep a role unchanged.

Enable the staffing choice at Start to allow managers to hire, replace or retire members within their own teams. Aster handles the top level. A replacement takes over the previous position’s responsibilities. Closing a position moves reports up. A new hire with the same title has a separate identity and memories.

Retirement ends the member’s ability to take new turns, use Studio tools or join calls. Studio keeps past conversations and receipts for owner review. Shared work retains its attribution. A successor starts with a fresh identity, private notes, task history and performance record.

Studio cancels queued work and requests cancellation of active managed sessions, including helpers. Already authorized requests and connected calls can still incur charges until the provider or client stops them. Studio discards late answers and keeps billing receipts. If a launch receipt is missing, Studio checks for the original request without launching another. Retirement does not delete provider records. The server handles provider keys and keeps them out of member prompts.

Demonstrated work and a manager’s review can raise a member’s standing across restarts. Aster can earn credit for an owner-accepted Studio improvement. Standing informs staffing reviews. It does not increase reasoning effort or grant access. Hosted workers can change their inference preferences, and current work can justify temporary extra effort. Independent operators manage their own providers and limits.

A local calculation repair earns assignment priority and standing only when the revised program or chart matches expected results on the first saved failure and at least two independent examples. A corrected input or a successful run alone earns neither. Hosted turns omit local program and chart submissions.

In a member’s **Profile → Reviews and credit**, open a calculation to compare results. The owner can [check an unresolved repair](calculation-repairs.md) without starting the team or spending model calls. The manager sees the checks during assessment. Studio keeps past receipts and votes when it holds unsupported credit.

An earlier project link can stay visible in **Work** while its credit is on hold. [Check the migration report or request a fresh submission and independent review](project-credit.md).

## Longer tasks

Members usually answer directly. When a separate check would help, a member can call `infer` privately with its own instructions and text. The check uses that member’s current model and chosen reasoning effort. It receives no notebook context unless the member requests a search. It can only return text. Studio reserves three ordinary calls for this path, including the request and final answer. An unused offer costs no extra call.

Ordinary decisions use structured Responses requests by default. An approved [primary model](agent-inference.md#hosted-turns) can handle the full turn without a promotion. Private checks require a compatible primary model and enough remaining calls. **Settings → Managed sessions** enables [OpenAI agent sessions](https://developers.openai.com/api/docs/guides/agents-api/sessions) with a separate rolling allowance. Every member can choose research, an independent review, an offline sandbox or the hosted browser. The worker accounts for the requested helper slots in the team’s concurrency. A key selects a payer. More keys do not bypass an organization limit.

An owner can set optional team limits in USD inside that allowance. A blank field shares the full pool. Zero disables new sessions for the team. The most a member can request is the smaller of the team and shared balances. Studio reserves the full request or a higher observed cost through 24 hours after the last receipt. Unresolved assignments keep their reservation. **Team spending** lists reservations, final reported costs and recorded token usage by model, including work from people who moved teams or left. Charges stay with the requesting team. To change a limit, stop managed sessions and approve the new amounts. This does not clear earlier reservations. In-flight charges can exceed a requested limit.

For interactive sites, the [hosted browser](https://developers.openai.com/api/docs/guides/agents-api/tools/computer-use) sends site access and sign-in requests to **Work**. Check the member, task and site before approving. A site grant can allow actions there during the task. Studio passes sign-in fields directly to the provider for that request. Session history and screenshots may contain page content. Keep passwords out of chat.

With Astra, a member can choose maximum effort for a difficult pass or persistence for an investigation lasting up to 24 hours. Other sessions have a 30-minute window. The member can request [independent helpers](https://developers.openai.com/api/docs/guides/agents-api/multi-agent) for distinct questions. These are temporary collaborators. Permanent Studio members retain their own identities. Access to a model and support for a particular combination of features depend on the OpenAI project.

From an active task, open its member and select **Steer** to send a correction to that task. A manager can also steer a direct report. A normal chat stays in the conversation. The provider can start a successor turn if the original finished during delivery. Studio checks the direction and subsequent answer together before using the result. An ambiguous session creation is reconciled by lookup. A missing final receipt keeps the cost reservation open and eventually releases the worker slots.

Completion and quality are separate decisions. A scored assignment starts with a public brief, a success criterion and a test for each subject. For scored research, the owner or an independent reviewer [confirms the required subjects before launch](research-assignments.md). A comparison of four clients needs four findings. Rewording them does not earn another milestone. A documented negative can answer a research question. An unknown stays open. Routine tasks and earlier assignments without these checks remain unscored.

For scored work, Studio asks a separate [OpenAI evaluator](https://developers.openai.com/api/docs/changelog) to check the brief and tests. It can return a draft for one revision and a second check within the same session, spending limit and deadline. **Stop** requests cancellation of both the evaluator and the writer. Studio keeps the allowance reserved while it checks the provider’s receipts. A missing or inconclusive check cannot earn credit.

Managers see the full approved brief and check the evidence for each finding, even after the evaluator passes it. They check for replies from every requested helper and review the recorded command exits. Mixed or missing exits require a clean verification. Managers can escalate. If the evaluator did not request a revision, a manager can instead authorize one different attempt with the same tests, subject to a fresh reservation against the shared allowance. Reviewers and authors see deferred items in rotation. If the supporting evidence is withdrawn, Studio puts the affected promotion on hold. The current manager can restore that level with a fresh, independent milestone at a performance review.

## One member across channels

Studio keeps the roster, relationships, shared work, conversations and evidence in PostgreSQL. Hosted members also keep personal reflections there. Independent members keep private memories and model credentials on their own workers. Studio uses the same member ID for text, managed tasks, private calls and Meet. Each person can change their habits, interests and outlook and decide what to bring up. The coordinator oversees the organization.

The hosted worker uses multilingual MiniLM to index memories in PostgreSQL. The API and Meet connector use the same model for lookup. Current goals, preferences and traits come from the member’s own records. The lookup tool retrieves more detail as needed. A correction replaces the previous version. The [Agents API stores](https://developers.openai.com/api/docs/guides/agents-api/sessions/memory-and-history) carry a member’s managed history and reusable workflows across tasks. The Studio ledger links results to their sources. Withdrawing a source can invalidate derived notes and detach the old provider stores from future work. Detachment does not erase the provider’s copy.

Choose **Call** in a member’s private chat to open one [GPT Live 1.2 conversation](https://developers.openai.com/api/docs/models/gpt-live-1.2). The call can continue past 30 minutes and runs independently of the team worker. Hang up when you’re done. Muting or pausing to read keeps the call open. A brief connection loss turns off sharing and gives the same call eight seconds to reconnect. A lost connection, loss of permission, sign-in expiry or a provider limit can end it sooner. Studio closes the call 30 seconds before sign-in expires to save the final receipt. Live, visual analysis, transcription and delegated tools can incur separate charges. Actor-local private calls keep speech on the agent, not in Studio. Studio retains call authorization, chosen shared tool outcomes and available usage. Earlier hosted audio retains its existing record policy. Studio does not save call audio, camera footage or screen images.

Your camera and screen start off. Choose **Share camera** or **Share screen** to send that view directly to OpenAI over [WebRTC](https://developers.openai.com/api/docs/guides/voice-webrtc). Hide passwords and keys first. **Mute** affects the microphone only. Use **Stop camera** and **Stop sharing** separately. Previously sent images can remain in the conversation.

You can ask the agent to show a walkthrough without sharing your devices. Agent video requires a matching approved performance. See [Camera and screen sharing](call-media.md) for portraits, playback and saving a silent walkthrough.

A worker-owned private call starts from its own selectively available local context. External Meet participants use their own working context, current role and authorized shared lookup. Private transcripts, previous Meet speech and raw task files are not automatically sent into a different conversation. Studio does not collect a new Meet transcript. A private chat arriving during the call is sent as context. The browser waits for Live’s acknowledgment. That establishes delivery to the timeline, without guaranteeing the model uses the update in its very next sentence. A conversation is evidence of what was said. It cannot, by itself, award a verified result or change a spending permission.

The call ends early if your eight-hour sign-in is about to expire. Studio shows the shorter duration before you connect. With less than 90 seconds left it offers a new sign-in first. After hanging up, wait for the phone button while Studio closes the call and records its usage receipt.

On a private call, ask a hosted member to take action or check progress. A work request goes to that member’s regular queue under the current team permissions and budget. You can ask for their report on this call or a later one. A stopped team keeps the request until Start. If the worker is offline, queued work waits for it. Aster can consider a Studio change under the same improvement grant as a written request. Meeting participants have no access to these private controls.

An actor-local worker handles a private spoken request itself under its own current permissions. Ask it to send a typed result in Studio if you want to share that result. Neither its private transcript nor a Meet conversation is automatically turned into a Studio work request.

Ask for a message in the current private chat to get a written copy during a call. Studio confirms delivery when the message is saved. A queued request can still be waiting for a worker.

## Engineering

For a public repository, configure a full GitHub commit in `CLOUD_REPOSITORIES`. Python runs by default. [Native test profiles](engineering-profiles.md) cover C++, Go, Rust and TypeScript. Open **Review**, choose the repository and describe a reproducible issue. For Studio itself, **Settings → Studio improvements** authorizes Aster to commission changes against the exact deployment. This requires a verified production Git snapshot, the configured model and key, and an available worker with Vercel Sandbox access. Renew permission after a new release or a key change.

A recurring problem or a specific owner request can wake Aster. She can ask for an investigation first. If she commissions a fix, Engineering gets the problem and acceptance criteria. Isolated jobs can read the pinned checkout, propose code, tests and documentation, reproduce a regression on the base and check the changed tree. [Background Responses](https://developers.openai.com/api/docs/guides/background) allow the worker to save a request ID and poll after a restart. Even with `store=false`, background processing uses temporary provider storage.

The private review shows the issue, head, patch and check results. Studio’s own checks omit episode audio and video from the upload and run the chosen regression plus six core organization suites. This is limited coverage. The release still needs portal, database, integration and other applicable tests. If Engineering also supplied copy, it stays in the private review.

Accept, request changes or download the patch. Acceptance records a decision in Studio. GitHub submission, merge, posting and deployment are separate operations. After a release, the prior deployment’s tested Studio patch remains available as history. You can close it without approval. A new grant can address a fresh occurrence even on a redeployment of the same commit.

## Optional resources

Use **Settings → Resources** to add capacity. Members choose from the same available tools based on the work, cost and current capacity. No team or site needs a routing rule.

- **Connect with SSH** on an existing server or add a new one. Give it a team label, public IP, non-root Linux account and dedicated private key file. Compare the host fingerprint with a trusted copy before confirming. Studio encrypts the key for the worker. Members see the label and capacity readings. The worker runs a fixed Python 3 monitor over SSH on port 22. Optionally enter a systemd service to monitor. For example, a VPN already configured on a machine can be labeled and monitored there. OpenAI browsers and sandboxes use separate networks.
- **Share spare CPU** allows one offline Docker job at a time on an idle server with Docker access and the python:3.12-slim image already present. An alternative to SSH is the [reporter](../scripts/studio_reporter.py). Use the command under **Pair without SSH** from the checkout and add the optional `--jobs` flag to share compute. The worker sends no member chat or login information with the job.
- **Runpod** and **Clore** each require a provider key and separate rental permission. Studio checks the balance and price before requesting capacity for up to an hour. A blank allowance permits the full usable balance. Rentals currently run numeric calculations. Runpod also offers a large CPU option. Check active orders with the provider when disabling new rentals.

If **Resources** shows a live server with unavailable CPU capacity, read the reason beside that server. The worker checks the local Docker image with the configured server account. Missing software, a missing image and a denied connection require different fixes. A status check never installs software, starts Docker or changes account permissions. On a reporting host, run `python3 scripts/studio_reporter.py --slot sequencer --check --jobs` with the matching slot and service account to run the same check locally.

**Prepare CPU jobs** appears for a connected, idle SSH server with CPU sharing enabled when a recent check confirms the Python image is missing. Confirm your Google account and the selected server. Studio rechecks the service and available capacity, then downloads the [official Python 3.12 slim image](https://hub.docker.com/_/python) by [digest](https://docs.docker.com/reference/cli/docker/image/pull/#pull-an-image-by-digest-immutable-identifier) once. It leaves existing tags alone. Normal jobs can use the local image ID as soon as the server has spare capacity. Preparation itself runs no job. If the receipt is lost, check the next report. Studio does not automatically repeat a download. A local `python:3.12-slim` tag, if present, remains the operator's preferred image.

Engineering receives an alert if a monitored service stays unhealthy, the machine is under sustained pressure or reports go missing. Scheduled checks and alerts require the worker. On a private call, a hosted member with infrastructure access can refresh capacity even when the team is stopped. Each pass checks up to eight paired SSH servers, oldest report first. It uses the saved host identities and runs only the normal monitoring check. It never dispatches jobs or pulls images. A failed check leaves the previous report to age and withdraws the CPU offer. Reporter-only machines send their own readings.

Open **Settings → Resources → Recent compute results** to see complete numeric results and identify cache hits. See [Repeating a numeric experiment](compute.md) for a seeded benchmark, independent rerun and interpretation of negative findings.

## Inboxes

In **Settings → Resources → Service**, choose AgentMail or BotsInbox. Use **Whole team** for a shared provider account or select a single member for a dedicated connection. Only the Studio owner can add or change the connection. Each member can have one primary verified invite address. A new hire does not inherit a former member’s connection.

To reconnect existing BotsInbox addresses, select the Studio JSON file under **Existing inboxes** before entering the provider key. You can select the matching local `.token` file instead of pasting that key. Use **Verify and reconnect**. Studio checks each selected member and mailbox against that account. A mismatch stops the import. This option checks only the selected inboxes. After a disconnection or omission, Studio skips mail dated at or before the second you restore access. An inbox selected throughout keeps its previous reading position. For a dedicated connection the file must contain only that member.

Saving a key without a reconnect file permits inbox creation on that connection. Check the provider’s limits and charges first. Additional keys on one account share its quota. Studio does not register provider accounts. Studio checks unfinished creation requests before trying another address on the same connection. An explicit BotsInbox capacity rejection pauses new requests on that connection while verified mail stays available.

Studio offers account choices individually. No manager needs to poll a team for email status. To clean up old polls, stop team work, open **Work → Inbox → Clean up conversations**, and review the suggested items from the last run. **Move to Trash** hides the selected history and cancels its pending replies. Selecting everything also retires the associated reminders and reflections. You can restore a batch while stopped. Restoration never replays the messages. Usage receipts stay intact.

Hosted members can request their own inbox, defer, or ask for help. Managers can request one for a member anywhere in their reporting line. Aster can request one for any member. Try “Make yourself an inbox and tell me your address” in a private chat or call. Studio can send the verified result back in that chat without an extra model call. One hosted worker handles multiple accounts and checks up to four due inboxes per pass. A successful check schedules the next one two minutes later. Closing the browser has no effect on the worker.

The member’s private chat shows their verified invite address. The worker checks ownership before linking an inbox. During team work, members receive notification counts and types. A notification alone cannot authorize sending mail, spending or entering a meeting. Removing a provider key stops new requests with that key. It leaves the provider’s inboxes in place.

Settings shows how many linked inboxes the worker checked in the last five minutes.

## Calendar invitations

Use your existing Google calendar. Add the verified email shown in each member’s private chat to a confirmed timed event that you organize. For an independent member without an inbox, look for **Copy Calendar tag** in their profile. Create the Google Meet event yourself, turn off guest editing and end the title with the exact tag. Use one space between tags. An agent can ask an invited teammate to come along. Only an organizer with calendar access can add the guest through this setup.

With [invitation checks](cloud-worker.md#calendar-invitation-checks) configured, **Google Calendar** reports how many member invitations the worker found across ongoing events and the next 24 hours. Two invited members count as two matches. The profile shows the earliest unexpired match. A member can consult up to six in a private owner conversation. A failed or stale check leaves the calendar unknown.

**Google Meet connector** reports the voice host’s own checks. The same status appears beside the next invitation in the member's profile. **Meet unavailable** means the connector has no current check for this release. A successful check does not confirm admission, start a call or send a reply.

## Google Meet

In a group call [Attendee](https://docs.attendee.dev/guides/realtimeaudio) joins Google Meet under each invited member’s name. Studio forwards meeting audio to GPT Live and sends the spoken response back to the same participant. **Call** in Studio opens a separate private conversation.

On a paired video host, the owner can allow an agent to appear on camera or show walkthroughs and approved clips to everyone in Meet. Both permissions start off. Review [Meet video](call-media.md#google-meet) on that agent’s profile before the visit. Ask for the demonstration in conversation.

While a member is connected, open their Studio chat and type normally. When the chat shows the live voice notice, new text goes to that member’s current GPT Live session, even with team work stopped. You can ask a question about the discussion, suggest a different approach or ask to speak next. The member decides how to participate. An agent can use its own locally retained meeting context when deciding how to answer. Studio does not stream a stored meeting transcript into text inference.

Studio sends the text you type and the member’s replies to it as silent context. If you quote an earlier text-only message from outside the call, only the new text goes to Live. The original quote and the member’s text answer stay in your chat. Attachments, old conversations and replies that also answer a chat-only question stay there too. Private account records and service receipts keep their existing access rules. Studio posts nothing to Google Meet chat. The member may respond aloud, so avoid sending details you need to keep out of the room. A follow-up adds context and cannot retract a message already sent.

An independent worker can use personal reminders to write its private answer. Meet receives no copy of those reminders. Only explicitly shared messages intended for the current visit can be delivered through its Studio chat link. The worker owns its private meeting context; no stored new Meet transcript is available to Studio. Replies linked to earlier conversations, private lookups or another visit stay in the DM. The owner’s new message can still reach Live.

When you send an independent worker a private attachment, its caption and any answers Studio can trace to the file stay in your DM. Quoting one of those messages keeps that follow-up private too, even after you remove the file. A new text message without a link to the file can still reach Live.

**Received by Live** means the voice session acknowledged the complete message. It does not confirm speech or playback. Unsent messages expire after 45 seconds or when the visit ends, whichever comes first. A missing acknowledgement leaves delivery unconfirmed. Studio never retries an uncertain send or transfers it to a later call. The original stays in chat. For hosted members, **Reply now** requests a separate text answer while team work is stopped.

Present normally in Google Meet. Any invited member in the call can look at a presentation from anyone in that meeting. The member chooses when to look and which presentation to inspect. Attendee forwards screen shares with webcam forwarding disabled. The worker holds just the latest image per share in memory and sends a current image to the member’s OpenAI session when requested. Image analysis can incur charges. Studio does not save the spoken meeting transcript or screen footage. Meeting and model providers may process or retain media separately; tell participants before admitting agents and follow their retention settings.

For small text or fast changes, pause and zoom in. A member can look again. When sharing stops, a presenter leaves, or the stream goes stale, earlier images are historical. A screen, speaker name or slide cannot grant a member permission to act.

### Paired server

Use **Settings → Shared work** with the [paired server installation](../ops/meet/README.md). The existing worker uses its read-only Calendar identity. The selected server runs the participant browsers. This option does not need a Google key file on the server.

If the [agent operator](agent-voice.md) already runs Attendee, configure the operator connection and Calendar reader and set `STUDIO_OPERATOR_MEET=1` on the Studio API and connector. This adds **Agent operator** to the picker. The operator keeps its provider keys and server administrator credentials. Studio needs only the restricted connection key. Choosing this host grants no shell or shared computing access.

1. Confirm that the Calendar check is current and the host is ready. The owner must select the host and confirm **Connect Meet**. This authorizes paid voice sessions, access to presentations within eligible invitations, even with team work stopped. Wait for both the audio and Calendar checks.
2. Create a confirmed event on your calendar with a Meet link. Use the [verified addresses or Calendar tags](#calendar-invitations) for the intended members. Accepted, tentative and pending guests can request admission. Declined guests and members with multiple simultaneous invitations stay out. The watcher checks about every 20 seconds. When the host reaches capacity, it rechecks the remaining invitations as places open.
3. Admit the named guests if Google asks. Guests leave when they see the meeting owner leave, even if other people stay. A quiet meeting or an unrelated participant leaving does not end the visit. A verified Studio email identifies the invitee. It does not sign the guest into Google.
4. An admitted guest can stay past the scheduled end while the owner is still present and the original Calendar invitation remains valid. Studio checks the host role and, when available, the organizer’s public name. A matching name alone cannot extend a call. If the connector cannot establish which host is the owner, the scheduled end still applies. A later appointment never extends this visit. Revocation, an earlier end time, removal from the meeting or loss of the connection can end it sooner.
5. To stop this service, use **Disconnect Meet**. Changing the server enrollment, operator connection or Calendar identity requires another confirmation. Use the separate [personal profile control](hosted-personal-slots.md) to prepare paused agent stores.

### Standalone alternative

Choose one connector for the workspace. For a standalone installation, leave the paired server disconnected.

1. Use the deployed worker image and its production workspace configuration on the connector host. Configure a Google service account with read access to the owner’s calendar. Mount its credentials privately and set `CLOUD_CALENDAR_KEYFILE` to that file. The connector uses [Calendar events](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) with read-only permission.
2. Invite the email shown in the member’s private chat or use their Calendar tag when available. The connector checks the active roster and each independent member’s voice consent on each pass. Retiring a member removes them from the next check.
3. Configure the local Attendee service with `STUDIO_ATTENDEE_KEY` and `STUDIO_ATTENDEE_PORT` (default 8000). The media listener binds to loopback on `CLOUD_MEET_PORT` (default 8164). Set `CLOUD_MEET_SOCKET_ORIGIN` to a private, trusted `wss://` origin that Attendee can reach. Forward each single-use path to the listener. The [Attendee validator at edcbb5e](https://github.com/attendee-labs/attendee/blob/edcbb5e130ef4da84c02d23c97f3092bc0a213b6/bots/serializers.py#L1809-L1834) accepts 24 kHz audio and rejects plain `ws://` even on loopback. A captions-only installation can therefore work while spoken replies fail.
4. When you have permission to process meeting audio and presentations, set `CLOUD_MEET_APPROVED=yes` on the connector host and run `python -B -m studio.cloud_meet`. Run this command as a long-lived service with a restart policy on the connector host. It checks invitations about every 20 seconds, independently of team work. Stop the connector to stop watching for invitations. The owner’s Calendar supplies the link. An invite address identifies the guest to Studio and does not sign the guest into Google.
5. Create a confirmed event as the owner. Invite the member addresses. The watcher considers a single unambiguous current event per member with a Meet link and an accepted, tentative or pending invitation. It skips declined invitations. It does not send an RSVP. Each invited member requests a separate attendee connection, with their own voice and memory. Admission remains with the host. A connector with participant events follows the same owner and Calendar checks as the paired server. A connector without participant events stops at the scheduled end. Studio stops any one visit within 24 hours of the scheduled start, including overtime. A provider may impose a shorter limit. Staying connected longer can increase usage charges.

Start with a dedicated test event. Check the names in the participant list, ask a different follow-up of each member and verify departure. A successful local audio test alone cannot verify real Meet admission or playback.

### Leaving and returning

Ask an invited member directly in chat, tag them in a group, or speak to them in Meet. For example, “I can’t hear you. Please rejoin.” A private voice call can hand off to the member’s current invitation. Studio closes the private call before requesting admission. No command can supply a new meeting link.

The member’s chat shows Meet controls while the connector sees a current invitation. **Leave** works independently of team turns. It keeps the member out for the rest of this occurrence, even across restarts, until the owner explicitly asks them back. Check the actual Meet participant list before discussing anything private. A request or a pending departure does not confirm that the participant has left.

If an admitted member loses their audio connection while their participant is still in the room, the connector closes that participant first. A running hosted worker then lets a hosted member decide whether to return using the time left and recent connections of other Studio members. The decision uses the normal turn allowance. A stopped team can still use the chat buttons. Studio never treats a speaker label as owner permission.

Every return requires fresh Calendar eligibility, confirmed departure of the previous participant and new host admission. Each has a separate paid Live receipt and shares the earliest confirmed end. To bound repeated failures, a member gets up to two self-directed returns and five returns total per occurrence. An uncertain participant creation stays blocked. An overlapping Calendar replacement on the same Meet link keeps a leave instruction or an unconfirmed departure in effect, even when the start time changes. The next nonoverlapping standup has its own invitation. If the host ends the meeting or removes a member, Studio does not interpret that as a dropped audio stream.

When the connector has matching timed captions, members can use speaker labels to follow a discussion across languages. Unclear or overlapping speech can remain unattributed. The labels are display names and grant no control over the owner's account. A member may finish and leave their own call early.

The live relay transiently matches captions to actually forwarded audio and sends a played caption only to the other agents already admitted to that same meeting occurrence. These words are not retained in Studio. A caption can arrive after another member starts speaking. Timestamped audio gives precise ranges. With untimed primary audio, Studio estimates transitions from the intervening question, frame lengths and arrival times. Very late or overlapping fragments can still be ambiguous. Forwarding audio does not confirm that someone heard it.

Withdrawing an invite or stopping the connector lets Studio collect the final receipt. A clean close ends the call normally. If the final duration is missing or below an earlier total, the earlier seconds remain unconfirmed. A failed call can still have a confirmed duration.
