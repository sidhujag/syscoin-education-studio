# Aster in a weekday standup

The private Studio room works on its own. The separate Meet connector is an opt-in foreground process for one supervised call. An invitation, a chat message and the Studio **Start** button cannot launch it. There is no recurring job.

## Before a call

1. Confirm that participants agree to an AI participant, live caption processing and synthesized replies. **Aster Venn** introduces herself aloud as Studio’s AI coordinator. Confirm who can admit Aster and remove her if needed.
2. Use a local [Attendee server](https://github.com/attendee-labs/attendee#self-hosting) on loopback. Check the server's storage, access and deletion settings. The adapter requests no audio or video recording. The service still handles [meeting captions](https://docs.attendee.dev/guides/transcription/) and stores transcript and output audio data.
3. Use the existing Studio Python environment, voice assets, bundled FFmpeg and Codex account. Set `STUDIO_MODEL_PROVIDER=codex` and supply `STUDIO_ATTENDEE_KEY` privately to the process. Check the existing organization's budget and enabled state. This connector never starts it.
4. Optionally prepare a short briefing approved for everyone in the meeting. Aster can use what is shared there and in the discussion. Private team chats, the owner inbox and unpublished reports stay outside the meeting prompt.

For either Meet launcher, add `--shared-chat` if participants agree to include new messages sent to everyone. Aster can answer them aloud. She receives a short window of recent discussion. Private messages and older chat history stay out. Meet does not automatically add conversations to Studio memory.

While Aster is in Meet, Studio defers new background turns. A turn already running can finish. Background scheduling resumes when she leaves or after 30 seconds without a heartbeat. Live replies still count toward the rolling budget.

## Rehearse privately

In Studio, choose **Standup → Aster Venn → Call Aster**. Review the consent notice, then choose **Start voice call**. Keep the tab visible. Speak and pause. The microphone switches off during each answer, then listens again. Each question is transcribed locally, sent to Codex as text and saved with the answer in Studio. The call ends after eight replies, ten minutes or a silent 30-second turn. **End call** stops capture and playback. A submitted question may still finish in the transcript.

**Microphone** lets you review a single question before sending. **Meet tab audio** captures sound coming from the tab. **Present an answer** opens a playback screen for sharing one selected response.

For a separate one-on-one Google Meet, keep the organization stopped, use a fresh private meeting and confirm consent. With the local connector available on its configured port, run

```sh
python -m studio.org_meet --database /path/to/existing-studio.db \
  --port 18765 --rehearse --consent
```

Enter the code at the private prompt. Admit Aster within two minutes. The ten-minute limit starts at code entry. Address her by name and pause for captions to settle. Say “Aster, please leave” or use Control-C to end the rehearsal. Confirm departure in Meet.

## Bring a group together in Studio

Open **Team room**, choose a member and invite them to voice or chat. **Post to room** shares a note for free. **Ask room** offers the question to everyone once. Each member sees the replies so far and can speak up or pass. The first turn rotates. Each decision uses a Codex turn, including a pass.

Choose **Start group call** for a microphone conversation. Voice replies play one at a time. Chat replies appear alongside them. Changing who is in the room or how they participate ends the current voice session. **Private** returns to your one-on-one conversation without closing the room. **Close room** ends the shared session.

## Supervise one weekday call

From the checkout containing the adapter, during the weekday 11:00–11:30 a.m. Vancouver window, run the following only after consent. Replace the file paths with the existing database and optional briefing. The local port defaults to 8000.

```sh
python -m studio.org_meet --database /path/to/existing-studio.db \
  --brief /path/to/shared-brief.txt --join --consent
```

Enter the meeting code at the hidden prompt. Verify it against the host’s calendar. Confirm admission and check the audio in a private rehearsal before relying on it in a daily meeting.

Aster waits for a pause. She can confirm a basic microphone or chat check locally. A typed message alone cannot confirm speech. Other direct questions and possible blockers can prompt a Codex turn. Each model call counts toward the normal Studio allowance, including a choice to stay quiet. The model can receive the shared briefing, the four most recent discussion snippets without speaker names, and Aster's last response. Spoken names can still occur inside captions. Studio records usage and turn status. It does not copy the meeting transcript into chats.

Delayed captions can miss an interruption. If newer speech is visible before playback, the adapter discards the line. An uncertain audio submission is never retried automatically. An occupied worker, exhausted allowance or late result can leave a question unanswered.

Press **Control-C** to request departure. Verify Aster has left in Meet. If connectivity fails, remove Aster through the meeting controls. Stopping the organization also ends this session at the next state check. A request already delivered to the meeting service may still play.
