# Aster in a weekday standup

The private Studio room works on its own. The separate Meet connector is an opt-in foreground process for one supervised call. An invitation, a chat message and the Studio **Start** button cannot launch it. There is no recurring job.

## Before a call

1. Confirm that participants agree to an AI participant, live caption processing and synthesized replies. Aster appears as **Aster Venn (AI)**. Confirm who can admit Aster and remove the participant if needed.
2. Use a local [Attendee server](https://github.com/attendee-labs/attendee#self-hosting) on loopback. Check the server's storage, access and deletion settings. The adapter requests no audio or video recording. The service still handles [meeting captions](https://docs.attendee.dev/guides/transcription/) and stores transcript and output audio data.
3. Use the existing Studio Python environment, voice assets, bundled FFmpeg and Codex account. Set `STUDIO_MODEL_PROVIDER=codex` and supply `STUDIO_ATTENDEE_KEY` privately to the process. Check the existing organization's budget and enabled state. This connector never starts it.
4. Optionally prepare a short briefing approved for everyone in the meeting. Aster can use what is shared there and in the discussion. Private team chats, the owner inbox and unpublished reports stay outside the meeting prompt.

## Supervise one call

From the checkout containing the adapter, during the weekday 11:00–11:30 a.m. Vancouver window, run the following only after consent. Replace the file paths with the existing database and optional briefing. The local port defaults to 8000.

```sh
python -m studio.org_meet --database /path/to/existing-studio.db \
  --brief /path/to/shared-brief.txt --join --consent
```

Enter the meeting code at the hidden prompt. Verify it against the host’s calendar. Confirm admission and check the audio in a private rehearsal before relying on it in a daily meeting.

Aster waits for a pause. A direct question or a possible blocker can prompt a Codex turn. Each check counts toward the normal Studio allowance, including a choice to stay quiet. The model can receive the shared briefing, the four most recent caption snippets without speaker names, and Aster's last response. Spoken names can still occur inside captions. Studio records usage and turn status. It does not copy the meeting transcript into chats.

Delayed captions can miss an interruption. If newer speech is visible before playback, the adapter discards the line. An uncertain audio submission is never retried automatically. An occupied worker, exhausted allowance or late result can leave a question unanswered.

Press **Control-C** to request departure. Verify Aster has left in Meet. If connectivity fails, remove Aster through the meeting controls. Stopping the organization also ends this session at the next state check. A request already delivered to the meeting service may still play.
