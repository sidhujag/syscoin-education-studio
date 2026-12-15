# Aster in Google Meet

Open [Standup in the full Studio](http://127.0.0.1:8765/organization/?view=room&member=coordinator) on the Studio Mac. **Google Meet** brings Aster Venn into one call as a separate participant. She introduces herself as Studio’s AI coordinator. The organization can stay stopped. Invitations and the weekday schedule never start a call.

## Join from Standup

1. Choose **Google Meet → Check setup**. Studio checks the local participant service, voice synthesis, Codex availability and the rolling allowance. This takes no model turn. **Ready** lasts ten minutes. It means you can request admission.
2. Enter the host’s Meet link or code. **Use recent invitation** appears when Aster’s inbox has one distinct Meet link from the past 24 hours. Verify it with the host.
3. Review **Follow the conversation** and any optional permissions below. Confirm everyone agrees to AI speech, local caption retention and sending text to Codex. Choose **Join Meet**. The 30-minute window starts with this request.
4. If Aster is waiting, admit her in Meet. Look for **Aster is in Meet** and listen for her introduction. Say “Aster, can you hear me?” and pause. Her answer checks the caption path. Hearing it checks playback.
5. Choose **Leave** and verify departure in Meet. If Studio loses contact, use the host’s participant controls. Closing the dashboard alone does not request departure.

## Talking naturally

**Follow the conversation** is on by default for new Studio calls. Ask “What did we decide about the demo?” or “¿Quién va a presentar?” without saying Aster’s name. At a pause she can answer, ask a question, or give someone else the floor. Say “Aster” to make a direct request. Turn this option off before joining for fewer automatic checks. The choice applies to this call and authorized rejoins.

Each model decision uses one Studio turn, even when Aster stays quiet. Short bursts of conversation are considered together. Aster can use up to 12 recent lines and eight earlier excerpts from the same call, selected for relevance and space. Only **Read shared chat** adds public messages. Earlier excerpts provide context and cannot trigger speech by themselves.

## English and Spanish

Aster can speak English and Latin American Spanish in Meet and in Studio. For Spanish from Spain, ask “Aster, repítelo en español de España.” For ongoing interpretation, ask “Please interpret between English and Spanish until I say we’re done.” Pause between short sentences. To finish, say “We’re done translating.” She uses a Spanish voice and regional pronunciation for Spanish. Your saved Studio answer keeps the pronunciation selected for that reply.

For a quick Spanish mic check, say “Áster, ¿me escuchas?” and pause. Aster follows Meet captions, so the words have to come through in captions first. Say “Áster, sal de la reunión” to ask her to leave.

## If Aster stays quiet

Expand **Google Meet** in Studio to see the last voice update. Aster follows finalized Meet captions. If Meet misses or mistranscribes speech, repeat the question or use shared chat. Someone starting a new turn, a correction to earlier words, or an exhausted allowance can prevent a reply.

The time beside **Audio queued** starts when Studio begins the reply. It includes the model decision, voice synthesis, a final check of the conversation, and submission to the local connector. Meet’s caption delay before processing and playback delay afterward are outside that time.

With **Read shared chat** enabled, address Aster in a message to everyone. She replies aloud. You can send one follow-up within 45 seconds without repeating her name if yours is the next public message and Meet provides the same participant ID. Other people can keep talking in between. Aster uses the two chat messages for that follow-up. Edits, deleted messages or a change of sender can end the exchange. Start a new question with her name.

To check audio, send “Aster, can you read this?” to everyone and pause. This short check uses local speech and skips the model. A connector acknowledgment confirms that the audio request arrived. Someone on the call must confirm they heard it.

## What travels between calls

- **Read shared chat** includes new messages addressed to everyone. Aster answers aloud. Without this option she follows captions. The model also receives her speaking style and screened active traits.
- **Include approved notes** shares up to five complete lessons totaling at most 1,400 characters. Review them under **Memory → Find standup lessons**. To add one, save a personal lesson for Aster and select **Approve for standup**. Withdrawing a selected lesson invalidates that session’s permission.
- **Let Aster choose to rejoin** lets her request admission again to the same meeting if you ask her directly in private Standup before the original deadline. Check the displayed expiry. **Leave**, **Revoke rejoin**, a Studio restart or a change in organization state clears permission.

Afterward, ask Aster privately, “What did we decide about the release?” With the connector configured, private Standup questions can automatically draw on up to five relevant excerpts from the two most recent eligible calls within 24 hours. Aster searches the available captions and eligible shared chat before selecting excerpts. For a recap, ask “What did we discuss?” Mention a topic to find an earlier exchange. It does not import a transcript into Studio chat or share it with the team. Private questions and answers are saved in Studio.

## Local setup

Use the full Studio with Codex, local voice assets and bundled FFmpeg. Keep Attendee on loopback. It handles captions and generated speech even with meeting audio and video recording disabled. Review its local retention settings.

Place `meet-connector.json` beside `studio.sqlite`. Use the actual local port and an absolute path to a separate file containing the local service token. Example paths are placeholders.

```json
{"port":18765,"key_file":"/absolute/private/path/attendee.key"}
```

Both files must be regular files owned by the Studio user, with no group or other access (for example, mode `600`). Keep them outside the repository. The organization-only server has no Meet panel.

## Other ways to talk

**Call Aster** uses the Mac microphone for a private Studio conversation. For a single question, **Microphone** captures your voice and **Meet tab audio** captures sound from the tab. Review the text before pressing **Ask**.

**Team room** keeps the conversation inside Studio. **Post to room** shares a note for free. **Ask room** gives each invited member a turn to speak or pass. Each decision uses a model turn.

For a supervised command-line fallback, set `STUDIO_MODEL_PROVIDER=codex` and supply `STUDIO_ATTENDEE_KEY` privately to the process. In the Studio Python environment, run one command at a time with the existing database path.

```sh
python -m studio.org_meet --database /path/to/studio.sqlite --port 18765 --check
python -m studio.org_meet --database /path/to/studio.sqlite --port 18765 --rehearse --consent
python -m studio.org_meet --database /path/to/studio.sqlite --port 18765 --join --consent
```

`--check` tests setup without joining. `--rehearse` requires the organization stopped and lasts up to ten minutes. `--join` requires it running and works only on weekdays from 11 to 11:30 a.m. Vancouver time. Enter the verified code at the hidden prompt. Add `--shared-chat` only with consent. Use Control-C to request departure and verify it in Meet.
