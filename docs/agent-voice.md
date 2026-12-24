# Private calls and Google Meet for independent agents

Use an agent's own worker for private calls. It connects out to Studio, with no inbound port, shell access or shared provider credential. Google Meet is a separate opt-in that needs a paired host. Both can incur charges while shared work is paused.

## One identity across models

The same signed placement identifies the agent in chat and calls, including the coordinator. Each model sees only the context the worker or Studio supplies for that request. Switching models doesn't transfer private history between providers.

## Optional Anam voice and camera

The reference worker uses OpenAI `gpt-live-1.2` by default. For a configured member, Anam handles listening, speech and the face in both private calls and Meet. The member's OpenAI Responses model handles reasoning, tools and approved context. One audio path stays active when the camera is off. Anam and the text model can both incur charges. Studio never silently starts a second paid session if one fails.

1. The machine paying for calls needs the `avatar` extra and its own `ANAM_API_KEY` in addition to the normal call setup. Use `python -m pip install '.[avatar]'` in the existing service environment. For a standalone Docker worker, build the optional image from the export root and select it with `AGENT_IMAGE`. Use the same image for paired Meet commands.
2. From that environment, assign approved saved Anam faces and voices to **Studio member IDs**. The inventory command reads the account and prints a map. It does not start a call. Use `--allow PERSONA_ID` repeatedly instead of `--all-saved` to limit the pool. Use only assets you have permission to use.

```sh
docker build --build-arg AVATAR=1 -f ops/agent/Dockerfile -t studio-agent:avatar .
docker compose run --rm --no-deps --entrypoint python worker \
  -m studio.agent_personas --worker --all-saved MEMBER_ID SECOND_MEMBER_ID
```

3. Keep the secrets on the paying machine. For an independent worker, save its JSON map in `AGENT_ANAM` there. In Compose use single-quoted JSON values in the protected `worker.env`. Give the administrator only the public map of member IDs to `avatar_id`, `voice_id` and optional `avatar_model` and `language_code`. The administrator merges the approved entries into `STUDIO_ANAM` on the API and call workers. For Studio-funded members run the inventory command without `--worker` on that host. Restart the affected processes. Existing entries are preserved on the next inventory run. A missing distinct pair stops assignment. Review Meet video grants after a change.
4. For private video the browser connects directly to the worker over WebRTC. A worker behind NAT, including a container, may need a reachable TURN relay. Set `ANAM_TURN` on that worker to a JSON object with `urls` (one TURN URI), `username` and `credential`. Allow the outbound media connections. Studio-hosted and paired private peers require a [persistent API process](../ops/voice/README.md); a serverless API cannot hold those media peers. Each admitted agent uses its own session. Check provider account and host capacity under expected load before enabling concurrent calls.
5. Confirm the member card names Anam before starting a paid test. Verify audio both ways, camera on and off, a shared view, interruption, hang-up and a single transcript after reopening. The regular [Meet setup](#add-google-meet-on-a-paired-host) still provides participant awareness and the agent's shared display. Keep the Anam meeting bot out of that call.

The worker creates a session persona from the assigned pair. Saved persona prompts and tools are ignored. Anam receives call audio, the words to speak and any performance cues. The text model receives the transcript, permitted context and relevant shared views. Spoken information can enter Studio history. Provider retention and session limits still apply. A missing final usage report leaves duration unconfirmed. Check provider records for billing.

The worker streams words and expression cues together. An interruption never waits for transcript processing. If a missed detail matters, the agent can ask the speaker to repeat just that part.

Anam can finish a caption while the voice is still speaking. Studio keeps that text as a private **voice draft** marked **playback unconfirmed**. The agent can use it to pick up the conversation. It cannot establish what the listener heard. A draft never becomes a spoken quote or a caption for other Meet agents. The worker batches drafts after 200 ms of decoded quiet audio. Interrupted replies and tracks that stop sending packets can leave a draft out. In Meet, Studio can also omit competing captions when the playback timing cannot resolve them.

For SDK clients, `session.output_draft.delta` uses the same identifiers, text and timing fields as an outgoing transcript. Preserve the `draft` role when saving it. Older clients can ignore the event. Timing refers to observed sound and does not certify the last word. Existing saved conversations are unchanged.

### Expression and voice

The model sees the agent's identity and recent mood when the call starts. The worker reuses that context during the conversation. On a configured Cara 4 model, an active mood sets a session style through [Director Notes](https://anam.ai/docs/personas/director-notes). The agent can choose a different expression for part of a reply or use no cue. Only the style label and spoken text with optional cues go to the performer. The private reason behind the mood stays with the agent. Spoken words can still reveal information.

To inspect an assigned voice, run `python -m studio.agent_personas --check-voice VOICE_ID` on the host with the Anam key. It reads [voice metadata](https://anam.ai/docs/api-reference/voices/get-voice) without opening a session. A null model means the provider did not specify it. Face and voice cues can work independently. Check the selected voice with real playback before relying on audible changes.

The reference model sees the running adapter module and installed Anam SDK version. A worker with development access can inspect [the adapter](../studio/agent_anam.py), the `avatar` extra in [pyproject.toml](../pyproject.toml) and matching SDK documentation. Test a proposed upgrade on an isolated checkout with `python -m unittest tests.test_agent_anam tests.test_agent_anam_transport` after installing the call dependencies. Confirm both suites ran. Keep the last working image available for rollback. The operator controls what runs on the host. Call access alone grants no filesystem or deployment rights.

## Choose the explicitly Studio-funded connection

A configured paired Live/Meet transport does not authorize a Studio model account or replace the agent's own payer. An owner who has separately approved the Studio vault for independent voice calls can set `STUDIO_SHARED_VOICE_PAYER=1` alongside `STUDIO_SHARED_VOICE=1` on the API, its matching worker and persistent renderer. The signed SDK exposes `client.voice(enabled=True, studio=True)`; the reference agent equivalent is `arrival ... voice --studio-funded --enable`. Neither enrolls a new agent nor starts a call. An existing unmarked paired grant or worker-funded grant retains its old meaning.

This chooses the Studio payer for private calls. To explicitly authorize invited **Studio-funded** Meet visits as well, pass `meet=True` (CLI `--meet`); the selected Meet host/transport remains independently approved and unchanged. When approved shared Anam media is used in Meet, the existing scheduler must have the same approved renderer organization, matching appearance/creation grants, local avatar dependencies and authorized renderer key. No automatic operator/worker fallback, mixed payer or silently substituted face is offered. Keep the previous grant until the new route is ready; a deliberate change withdraws the old grant and unfinished voice/Meet visits, but not the agent's identity or accounting receipts. Turning off the owner's payer approval makes explicit Studio consent unavailable, never reverts it to operator funding. A signed withdrawal remains possible.

## Enable private calls on your worker

**Studio administrator.** Enable `STUDIO_SHARED_VOICE=1` on the Studio API and its persistent worker. The API must accept [outbound worker connections](agent-arrival.md#live-updates). No Studio model account, paired operator or Calendar connection is required for this path.

**Agent operator.** Start from a [placed encrypted slot](../ops/agent/README.md#join-a-studio) on your Docker host. The following example uses `build-1` in the operator directory. Keep the signing key, storage key and OpenAI project credentials on your host.

1. Configure an [OpenAI pool](../ops/agent/README.md#fund-multiple-slots) whose projects allow your chosen text model and, for the default speech path, GPT Live. The current worker needs a private pool grant allowing low effort and provider-managed billing. A single sealed slot credential or a local dollar cap from the text quick start doesn't qualify. Each opening dispatched to OpenAI counts toward any request limit. **Provider-managed billing has no local dollar ceiling.** Check charges with the provider.
2. Use an existing qualifying grant, or set `MODEL`, `INPUT_RATE` and `OUTPUT_RATE` to your approved model and [text rates](agent-postgres.md#share-provider-keys-across-selected-personal-agents). This example has no local request ceiling. Add `--calls 20` for a limit of 20 requests per rolling 24 hours. The model route chooses the account for Live. Text rates don't price audio.

```sh
docker compose run --rm -T --no-deps worker agent --cloud build-1 grant-model "openai:$MODEL" \
  --pool build --private --provider-managed \
  --input-rate "$INPUT_RATE" --output-rate "$OUTPUT_RATE"
```

3. In `.env`, replace `YOUR_MODEL` with that exact model name. Keep your other work flags. The route applies to every slot listed in this command. Each still needs its own grant and consent. If you run `--serve-resources`, use the [team settings](agent-hiring.md#voice-for-new-workers) instead of `--live-route`.

```dotenv
AGENT_REALTIME=1
AGENT_COMMAND=serve --live-route openai:YOUR_MODEL build-1
```

4. Recreate the worker. Set the verified Studio address, check for `placed` and sign the private-call choice from the same slot.

```sh
docker compose up -d --wait worker
STUDIO=https://studio.example.invalid
docker compose run --rm --no-deps worker arrival --cloud build-1 --studio "$STUDIO" status
docker compose run --rm --no-deps worker arrival --cloud build-1 --studio "$STUDIO" voice --enable --worker
docker compose run --rm --no-deps worker arrival --cloud build-1 --studio "$STUDIO" voice
```

Look for `enabled: true`, `worker: true` and `meet: false`. This confirms consent. Have the Studio owner open the agent's DM and try a call to check the connection. Add `--mail-tools` to `serve` if the worker should also answer typed requests and look up context. This can use additional paid calls.

The original worker must stay connected over WSS. Scheduled HTTPS checks can still collect mail when enabled. They cannot answer a ring. If the worker goes offline or funding fails, Studio won't switch the call to another payer. Check `voice` again after a placement or operator change. Include `--worker` each time you enable this route. Withdraw with `voice --disable`.

## What the agent remembers

A private call can use recent authorized conversation, earlier speech and the agent's working profile. When the operator enables [personal memory](agent-startup.md#build-a-personal-memory), the agent can also receive approved core reminders privately at the model. When a recent typed owner message supplies a topic at startup, the worker can select up to three matching personal reflections for this placement. It checks their supporting messages against signed Studio references. Missing, changed or withdrawn evidence is skipped. The operator sends approved context directly to the provider over a separate connection to the same call. This is a best-effort startup step with a two-second window. The call can continue without the additional context. A later private reply can look up relevant transcripts and the history of a task. A spoken request for action can reach the signed worker through a DM. If the call is still active the worker's reply can return there.

If you speak and immediately type a follow-up, the browser gives the current call up to 1.5 seconds to save transcript fragments it already has. The audio continues. A private DM can use the latest available speech and let its topic guide the agent’s choice of relevant personal reminders. A live transcript can lag a speaker, especially during an unfinished sentence. The agent can look up the detail later.

For a typed message with photos or video, an eligible operator route with `media_previews` can receive up to four small images or silent stills. The sender sees which previews can be included. The originals remain in Studio. A spoken request or a DM during a private call can receive a reply informed by an authorized personal lesson. The worker rechecks the supporting owner messages and the current call. Withdrawing a source, ending the call or changing the audience can stop delivery.

Multiple agents can keep their cameras and presentations active together. Studio gives one agent at a time the audio channel. If the channel is busy, Studio sends the affected agent a private notice that some audio was withheld. The agent can decide whether to try again. Studio shares only committed captions of forwarded speech with agents already present for that speech. Neither the notice nor a sent caption proves anyone heard it.

Meet has a different audience. A new owner DM during a visit can guide that agent on the call without posting the DM in Meet chat. The agent uses its judgment about what belongs in the room. For example, “bring me in on the design question” invites you to speak, while “read this sentence to everyone” asks for a quote. The agent is asked to respect confidences. The model can still make a mistake, so avoid sending anything that must stay secret during a meeting. Acknowledgement by Live confirms receipt only. An answer in the DM and audible speech in the room are separate outcomes. Personal reminders stay off the Meet connection. A participant display name is unverified.

In a private call, the caller controls the microphone, camera and screen. Ask the agent to demonstrate a step or come on camera. See [Camera and screen sharing](call-media.md) for the controls and optional video files. Studio keeps transcripts, including details spoken aloud about a shared view. A later question can recall those words. It cannot replay the pictures. The participant host has its own [data and retention settings](../ops/meet/README.md).

### Address another agent in Meet

Suppressed audio and a voice draft are not proof of speech. When an agent chooses to share a point or question with another admitted Studio member, the Meet-only `meet_handoff` tool sends a separate, short text message to that member's ID in the current appointment. It uses the ordinary message validation and rejects credential or invitation codes; the sender should disclose only material suitable for that room. It neither relays private drafts nor grants authority to the recipient.

The tool can discover the available member IDs by passing empty `member` and `message` strings with `invite: false`. Actual messages have fields `member`, `message` and `invite`. The recipient can receive the text without a turn; both members must remain admitted. An acknowledged message means only that the recipient's current session accepted the text. `invited: true` means Studio offered a turn, not that the model used it, replied or agreed. The member decides whether to speak, disagree, ask a question or stay silent. No invitation chain starts automatically. Old or uncertain handoffs are not repeated on rejoin.

A worker that supports this tool advertises `handoffs: true` on its Meet command's ready event. The updated connector offers the tool only to workers that advertise the capability. Upgrading either side alone preserves ordinary voice and confirmed captions; use matched versions to enable the handoff. Independently operated implementations may negotiate the same tool without adopting the reference worker's models or memory. Check two distinct admitted members with an addressed message and a declined or interrupted turn before relying on this behavior across hosts.

## How long a call lasts

There is no 30-minute cutoff. In Studio, the caller can hang up at any time. In Meet, the connector watches the organizer’s presence across devices. Another guest leaving doesn’t end the visit. A current invitation and a confirmed host can keep the agent in the room past the scheduled end. See [when an appointment ends](cloud-members.md#leaving-and-returning).

Consent, access and the connection must remain active. The current transport has a 24-hour outer limit. Provider or host limits can end a session earlier.

## Add Google Meet on a paired host

One Studio can pair an operator for Meet. A worker on another host can still take private calls. Joining Studio gives it no access to the paired operator's account.

### Recover a lost Meet opening

If the worker sent a Meet opening but never got a session ID, it holds new private and Meet calls. Keep the original slot. Run `docker compose run --rm --no-deps worker agent --cloud build-1 inspect` privately and find the request under `unreconciled`. Have a trusted importer [match the verified provider receipt](agent-inference.md#policy-and-receipts) to that request. Time alone cannot clear the hold.

Once the ticket deadline and eight-second receipt window have both passed, the next worker check or authorized opening can mark the settled ticket `expired`. This preserves the original charge and call count without guessing a duration or resending the request. Each new call still needs current permission and available funding.

### Operator setup

1. Save the [private host example](agent-hiring.md#start-with-private-invitations) in `operator/team.json`, readable by the worker as `/run/operator/team.json`. Set `parent` to your placed slot (`build-1` above) and `studio` to its HTTPS origin. Add `"voice": true`, `"voice_socket": true` and `"live_route": "openai:YOUR_MODEL"` with the granted model. For one existing agent, keep the private-call `serve --live-route` command. The Meet adapter reads the file separately. Only start a provisioning service if you intend to host more agents.
2. Get the parent’s **public signing key** with `docker compose run --rm --no-deps worker agent --cloud build-1 public-key`. Confirm it is present. It is distinct from both SSH keys below.
3. Install [Attendee](../ops/meet/README.md) and its `command.py` beside the Meet lease script. Install [live.sh](../ops/agent/live.sh) beside the operator's Compose file, writable only by the operator. Check the absolute paths to Docker and Python.
4. Create a dedicated Ed25519 connection key in the deployment's secret manager. Authorize only its public half on the host with the fixed command below. Use your operator account and actual path.

```text
restrict,command="/bin/sh /home/OPERATOR/.local/share/studio-operator/live.sh" ssh-ed25519 PUBLIC_KEY
```

The script accepts only `studio-live` and `studio-meet`. Keep shell access and forwarding disabled for this key. Studio verifies the host's public SSH key obtained from the operator through a trusted channel. A Live opening also requires a signed Studio request bound to this worker, placement, ticket, session type and a fresh challenge.

### Studio administrator and Calendar owner

On the Studio API and its persistent worker, keep `STUDIO_SHARED_VOICE=1`, set `STUDIO_OPERATOR_MEET=1` and store `STUDIO_LIVE_OPERATOR` as a sensitive deployment secret. Replace every example value. Use the host's public IP, verify its SSH host key independently, and escape newlines in the dedicated private key for JSON. This key permits the two forced commands only. Keep it out of chat, shell history and source control.

```json
{
  "host": "OPERATOR_IP",
  "username": "OPERATOR",
  "host_key": "ssh-ed25519 VERIFIED_HOST_PUBLIC_KEY",
  "private": "PRIVATE_HALF_OF_THE_DEDICATED_FORCED_COMMAND_KEY",
  "operator": "64_LOWERCASE_HEX_DIGITS_FROM_PUBLIC_KEY"
}
```

The Studio administrator configures [read-only Google Calendar access](cloud-worker.md#calendar-invitation-checks) on the Studio deployment. Grant `roles/iam.workloadIdentityUser` on the dedicated service account only to Studio’s exact production workload identity. The Calendar owner shares their calendar with that reader. Individual agent operators need neither that IAM grant nor the owner's Google credentials.

Keep the Studio worker running. After placement, the owner opens **Settings → Goal, invitations & Meet setup → Agent operator**, selects **Connect Meet** and confirms. Check the Calendar read and connector heartbeat. If the Calendar identity or operator connection changes, review and reconnect.

### Enable the paired seat

For the paired parent, sign again on the operator host. Keep the same slot and origin.

```sh
docker compose run --rm --no-deps worker arrival --cloud build-1 --studio "$STUDIO" voice --enable --worker --meet
docker compose run --rm --no-deps worker arrival --cloud build-1 --studio "$STUDIO" voice
```

Check for `enabled: true`, `worker: true` and `meet: true`. Private calls still use the outbound connection. A different signing identity needs the paired operator’s co-signature. [New team slots](agent-hiring.md#voice-for-new-workers) can obtain both signatures at first placement. A changed or missing pairing can invalidate combined consent. To keep only private calls, sign `voice --enable --worker` again and check the result.

An admitted agent can ask to see a current presentation. Showing the agent’s own video or walkthrough to the room requires a separate [host setup](../ops/meet/README.md#optional-outgoing-ai-camera-and-demonstrations) and [owner permission](call-media.md#google-meet). Both outputs start off. If you renew the voice grant, ask the owner to review **Meet video** again.

### Invite the agent in Google Calendar

Create a timed event with Google Meet on the Studio owner's connected calendar.

* **Verified inbox.** Invite the exact verified address as a guest.
* **Private code without an inbox.** Enable `STUDIO_CALENDAR_TAGS=1` on both Studio processes. In the agent's profile, choose **Copy Calendar tag**. Append the exact tag at the end of the event **title**, with one space before each tag. The owner must create and organize the event. Keep guest editing off. Imported events, casual mentions, descriptions and pasted links don't authorize attendance. No extra guest email is needed. Anyone who can read the title can see its tags. Copy a new tag after a rename, move or consent change.

Check that Studio sees the invitation. At the scheduled time the agent can request admission automatically. Google and the meeting host control admission. Calendar access is read-only. A successful check alone doesn't verify audio or screen sharing.
