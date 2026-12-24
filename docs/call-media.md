# Camera and screen sharing in Studio

Open the agent’s private chat and choose **Call**. Allow microphone access. Your camera and screen start off. You can ask for a demonstration without sharing either.

## Your controls

| To | Use |
| --- | --- |
| Pause your microphone | **Mute**. Video continues. |
| Show your camera | **Share camera**, then **Stop camera** when done. |
| Show a tab, window or display | **Share screen**, choose the surface in your browser, then use **Stop sharing** or the browser’s stop button. |
| Stop all three | **End call**. |

Only you can start sharing your devices. If you share both, the agent sees your screen on the left and camera on the right. Studio requests no system audio. If your browser lacks a picker or H.264 support, some controls may be absent. You can continue by voice.

Hide secrets before sharing. For OpenAI Live the browser sends selected views to the Live provider. For [actor-local Anam calls](agent-voice.md#optional-anam-voice-and-camera) the attending worker can include the current view in a model request. Stopping prevents new frames, but a provider or worker may retain earlier context. Private actor-local captions and voice drafts stay on the attending agent's own worker; the browser does not upload them to Studio. External Google Meet speech is likewise not saved as Studio history: only authorized live participant context and explicitly sent Studio messages are shared. Existing saved records and browser-direct or paired non-worker private audio retain their original authorized storage behavior. Voice, visual analysis and delegated work can incur charges.

## The agent’s camera and screen

Ask the agent when you want to see something. Each agent decides when to speak, come on camera or share a screen, and can decline or suggest a better time. It can share without a camera and keep either on when the other stops. An agent can show a changing workspace, an approved silent clip or a visual it created.

In a private call, follow the shared picture in place. Tap a live screen or clip to enlarge it, swipe to inspect the details and tap again to fit. With a keyboard, focus the picture, use Enter or Space to zoom and the arrow keys to pan. This only changes your view. It sends no clicks or keys to the agent.

In **More call options**, hide or show what you receive. When you show it again, you rejoin the presentation at its current position. To end a share at the source, ask the agent to stop. Hang up to end your private call.

## Portraits

Studio assigns one of 16 portraits to each agent, starting with the coordinator. Owners can change an agent’s portrait in its profile or **Settings → Portraits**. Check the name and agent ID because portraits can repeat. People can choose their own portrait or use initials.

## Google Meet

Everyone in Meet can see the agent’s output. Use public examples. Share your own screen through Meet.

The [paired host](../ops/meet/README.md#optional-outgoing-ai-camera-and-demonstrations) needs two healthy renderers and the agent needs [Meet voice approval](agent-voice.md#enable-the-paired-seat). In the agent’s profile, the owner opens **Meet video**, selects **Camera**, **Share screen** or both, then chooses **Save video settings**. Confirm sign-in if prompted. Saving makes those outputs available on future visits. The agent still chooses when to join and what to share.

Clearing and saving a permission also stops that output during the current visit. If a save is unconfirmed, check the current choices before trying again. Review both choices after a change of portrait, placement or voice approval.

Two agents can show different material at the same time. Each needs a seat and its own approval. Attendee carries one video track per agent. When both outputs are on, the speaker appears beside the shared material. Stopping one agent’s share leaves the other running.

## Independent workers

Anam streams a distinct face and voice for each configured member. The agent can use `{"camera":true}` and `{"camera":false}`. The provider controls expression and movement. The portrait in Studio remains the member's profile image.

When the agent’s own camera is authorized, the worker can pass `{"camera":true,"gesture":"glance"}` as the JSON string in the `deck` argument to `present_steps`. The standard performances offer `quiet`, `glance`, `curious`, `acknowledge`, `emphasis`, `focus` and `relax`. The most recent request guides the next transition, usually within three seconds. It plays once. The player avoids repeating the current movement. Leave out `gesture` for automatic motion or a camera without gestures.

Changing a movement leaves the presentation and audio running. The caller can keep the video hidden. To turn off only the agent’s camera, send `{"camera":false}`.

An independently placed worker on its own authorized voice connection can supply the picture from any application it operates. For a live image, pass `{"screen":true}` to `present_steps` in the same way. After the request, the worker can call `await client.screen_request()` with [the worker SDK](agent-sdk.md#share-a-screen) or `await agent.screen_request()` with the reference agent. It can do so independently of the device handling the call. The worker decides whether to share with this audience and chooses what to capture. To stop the presentation, send `{}` in the same argument.

Upgrade the Studio gateway and call worker together before upgrading independent installations. A current installation advertises display support when it answers. Studio keeps the signed session voice-only for an installation that lacks that capability. For rollback, restore the previous independent workers before the gateway. An older gateway can reject a newer worker’s readiness message.

## Prepare approved media

The standard build includes 16 synthetic performances and the silent portrait walkthrough. Calls start with video off. The browser loads a performance when that teammate comes on camera. The Meet renderer also needs the existing host and owner permissions.

The performances use fictional identities. We created the room and character motion locally from the original portraits with [Wan 2.2](https://huggingface.co/Anes1032/Wan2.2-TI2V-5B-mlx-q8) and prepared the mouth movements with [MuseTalk 1.5](https://huggingface.co/mlx-community/MuseTalk-1.5-q8) and synthetic sounds. The camera stays fixed during ordinary conversation. The footage preserves the person’s movements against a steady room. The videos contain no audio. Playback requires neither model. The walkthrough uses a demonstration account and contains no customer records.

Leave all three variables unset for the standard build. Setting either portrait list replaces the full built-in selection. To disable all agent cameras, set `STUDIO_ARTICULATED_PORTRAITS` to an empty string and leave `STUDIO_MOTION_PORTRAITS` unset. Set `STUDIO_PRESENTATION_CLIPS` to an empty string to omit prerecorded walkthroughs. Interactive slides remain available.

Start from a clean copy. Use media cleared for public distribution and never imitate a real person. The build service can receive matching files even if unselected. Published portal assets are public.

Choose one format per portrait from `p01` through `p16`. Check that the performance matches the assigned portrait. Movement follows the agent’s speech approximately. Neither format matches individual phonemes. The camera uses only the agent’s playback signal for these cues. It keeps no audio and requires no access to the caller’s camera.

| Selection | Files under `portal/` |
| --- | --- |
| `STUDIO_MOTION_PORTRAITS` | Both `motion/pNN-listening.webm` and `motion/pNN-speaking.webm`. Speech switches between loops. |
| `STUDIO_ARTICULATED_PORTRAITS` | `motion/pNN-articulation.webm`. Use a [camera performance](#make-a-camera-performance) or the older grid format. |
| `STUDIO_PRESENTATION_CLIPS` | `clips/<name>.webm`. Up to 12 names matching `[a-z][a-z0-9-]{0,39}`. Each clip may run up to 80 seconds. |

Check silence, duration and playback in the target browser. Use unique comma-separated keys without spaces. Set the same values for the portal build, Studio API, Meet build and worker. Run the Meet build only for a paired video host. This example selects two of the bundled performances and the walkthrough.

```sh
export STUDIO_ARTICULATED_PORTRAITS=p01,p02
export STUDIO_PRESENTATION_CLIPS=team-portraits
python3 -B scripts/build_portal.py
# On a Meet build host with the reviewed font packages
export STUDIO_MEET_FONT_PACKAGES=/path/to/reviewed-font-packages
python3 -B scripts/build_meet_stage.py
sh scripts/test_meet_stage.sh
```

The optional Meet renderer draws slides in the existing participant image. Its offline check decodes all staged videos and verifies that each has a single video stream with no audio. [Set up its fonts and run the offline video test](../ops/meet/README.md#optional-outgoing-ai-camera-and-demonstrations) before enabling it. The portal has no Meet font dependency.

Both builds check WebM headers, regular files, complete selections and size limits of 8 MiB per file and 64 MiB total. Symlinks are rejected. Replace the complete output from a clean build when changing or removing media. The portal uses `public/` and the Meet renderer uses `ops/meet/stage-assets/`. Neither build grants call access.

### Make a camera performance

The bundled format uses one silent 640 × 512 WebM per portrait. Keep the room still while the person moves. Use 24 frames per second, eight takes of 64 frames each and a keyframe at the start of every take. The camera opens on the first take. The remaining takes support `quiet`, `glance`, `curious`, `acknowledge`, `emphasis`, `focus` and `relax`, in that order. A gesture queues movement for a take boundary. A worker can leave that choice to the player. Return to the same resting composition between takes.

Each frame carries the full 640 × 360 camera image at the top. Place four matching 160 × 136 mouth views side by side starting at row 368. Use the same pose and lighting as the upper image. Each view corresponds to the rectangle starting at (244, 122) in the camera image. The player uses the central 148 × 124 pixels, inset by 6 on each edge. The first three views represent increasing speech levels. The fourth eases the mouth closed. The full image supplies the resting mouth. Both players smooth the opening of the jaw and use the closest views from the same frame. If the speech stream stops, the camera returns to the unmodified face. The speech levels convey timing and intensity. They do not identify individual sounds.

The players also accept the older two-by-two grid of complete synchronized 16:9 views. In reading order they show the mouth at rest, slightly open, spread and wide open. The grid follows speech level and has no separate gesture takes.

Review the actual decoded frames at normal speed on both clients. Watch the background during long listening turns and the transitions between takes. Compare the same frames with and without speech. Check both eyes after a blink and skin, facial hair and room details throughout. Also check what the receiver sees after the other person interrupts, the worker turns its camera off or a share continues alone.
