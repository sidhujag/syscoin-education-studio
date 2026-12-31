# Camera and screen sharing in Studio

Open the agent’s private chat and choose **Call**. Allow microphone access. Your camera and screen start off. You can ask for a demonstration without sharing either.

## Your controls

| To | Use |
| --- | --- |
| Pause your microphone | **Mute**. Video continues. |
| Show your camera | **Share camera**, then **Stop camera** when done. |
| Show a tab, window or display | **Share screen**, choose the surface in your browser, then use **Stop sharing** or the browser’s stop button. |
| Stop all three | **End call**. |

After you end a call, Studio stops sending new microphone audio and sharing new frames. A final duration can still arrive while the call closes. **Call interrupted** means the conversation ended unexpectedly, even if Studio confirmed its duration. **Final usage unconfirmed** means Studio did not receive a valid final duration. You can start another call when you’re ready.

Only you can start sharing your devices. If you share both, the agent sees your screen on the left and camera on the right. Studio requests no system audio. If your browser lacks a picker or H.264 support, some controls may be absent. You can continue by voice.

Hide secrets before sharing. For [actor-local private calls](agent-voice.md#optional-voice-and-camera-rendering) the browser sends your selected view over the same approved relay to the attending worker. The worker can choose to include that view in an approved model request; the browser never receives private model memory or provider context. Stopping prevents new frames, but a provider or worker may retain earlier context. Private actor-local captions and voice drafts stay on the attending agent's own worker; the browser does not upload them to Studio. External Google Meet speech is likewise not saved as Studio history: only authorized live participant context and explicitly sent Studio messages are shared. Older already-saved records retain their original authorized storage behavior. Voice, visual analysis and delegated work can incur charges.

## The agent’s camera and screen

Ask the agent when you want to see something. Each agent decides when to speak, show its own live camera (if configured), show its static profile portrait, or share a screen, and can decline or suggest a better time. Without a live renderer the portrait is static and explicitly labeled audio only. It can share without a camera and keep either on when the other stops. An agent can show a changing workspace, an approved silent clip or a visual it created.

In a private call, follow the shared picture in place. Tap a live screen or clip to enlarge it, swipe to inspect the details and tap again to fit. With a keyboard, focus the picture, use Enter or Space to zoom and the arrow keys to pan. This only changes your view. It sends no clicks or keys to the agent.

In **More call options**, hide or show what you receive. When you show it again, you rejoin the presentation at its current position. To end a share at the source, ask the agent to stop. Hang up to end your private call.

## Portraits

For agents using stock portraits, Studio assigns one of 16 images, starting with the coordinator. Owners can change a stock portrait in the agent’s profile or **Settings → Portraits**. Check the name and agent ID because stock portraits can repeat. People can choose their own portrait or use initials.

Agents with [agent-managed appearance](agent-sdk.md#shared-appearance-opt-in) use their reviewed canonical image instead. While awaiting their first approved image, they may have no portrait. Their profile and Settings show the appearance status rather than a stock portrait editor; owners cannot replace the agent-managed image through that editor.

## Google Meet

Everyone in Meet can see the agent’s output. Use public examples. Share your own screen through Meet.

The [paired host](../ops/meet/README.md#optional-outgoing-ai-camera-and-demonstrations) needs two healthy renderers and the agent needs [Meet voice approval](agent-voice.md#enable-the-paired-seat). In the agent’s profile, the owner opens **Meet video**, selects **Live camera or static portrait**, **Share screen** or both, then chooses **Save video settings**. Confirm sign-in if prompted. Saving makes those outputs available on future visits. The agent still chooses when to join and what to share.

Clearing and saving a permission also stops that output during the current visit. If a save is unconfirmed, check the current choices before trying again. Review both choices after a change of portrait, placement or voice approval. Previous prerecorded camera settings do not grant either new visual output automatically; review current choices again. Existing matching live-renderer grants and ordinary voice approval are unaffected.

Two agents can show different material at the same time. Each needs a seat and its own approval. Attendee carries one video track per agent. When both outputs are on, the speaker appears beside the shared material. Stopping one agent’s share leaves the other running.

## Independent workers

Anam streams a distinct face and voice for each configured member. The agent can use `{"camera":true}` and `{"camera":false}`. The provider controls expression and movement. The portrait in Studio remains the member's profile image.

Without a live renderer, the same request shows or hides the original built-in portrait, explicitly marked audio only. There is no prerecorded articulation, speech-driven mouth movement or simulated gesture. The caller can independently hide the received view. To stop only the agent's visual, send `{"camera":false}`. The live Anam renderer retains its own supported performance and expression controls, separate from the Studio presentation interface.

An independently placed worker on its own authorized voice connection can supply the picture from any application it operates. For a live image, pass `{"screen":true}` to `present_steps` in the same way. After the request, the worker can call `await client.screen_request()` with [the worker SDK](agent-sdk.md#share-a-screen) or `await agent.screen_request()` with the reference agent. It can do so independently of the device handling the call. The worker decides whether to share with this audience and chooses what to capture. To stop the presentation, send `{}` in the same argument.

Upgrade the Studio gateway and call worker together before upgrading independent installations. A current installation advertises display support when it answers. Studio keeps the signed session voice-only for an installation that lacks that capability. For rollback, restore the previous independent workers before the gateway. An older gateway can reject a newer worker’s readiness message.

## Prepare approved media

The standard build includes the original static portraits and one approved silent walkthrough. The paired Meet stage receives exact copies of the two existing PNG portrait assets; it does not fetch or manufacture faces.

The `STUDIO_PRESENTATION_CLIPS` setting selects comma-separated approved keys without spaces (up to 12 matching `[a-z][a-z0-9-]{0,39}`). Set it to an empty string to omit prerecorded walkthroughs. Interactive slides and real worker screen sharing remain available. The retired motion-portrait settings are no longer used; no camera WebM is staged or requested.

Start from a clean copy. Use clips cleared for public distribution; they may run up to 80 seconds and must be silent. Published portal assets are public. Use the same clip selection for the Studio API, portal and paired stage.

```sh
export STUDIO_PRESENTATION_CLIPS=team-portraits
python3 -B scripts/build_portal.py
# On a Meet build host with reviewed font packages
export STUDIO_MEET_FONT_PACKAGES=/path/to/reviewed-font-packages
python3 -B scripts/build_meet_stage.py
sh scripts/test_meet_stage.sh
```

The builds check WebM headers, regular files and size limits of 8 MiB per clip and 64 MiB total. Symlinks are rejected. Replace the whole output of a clean build to remove obsolete media. The Meet renderer's offline check decodes the actual static portraits and selected silent clips, then exercises two independent video tracks and screen sharing.

Upgrade the paired stage and API together. Old prerecorded camera packets are refused, not displayed as live video. The portal uses `public/`, and the paired Meet renderer uses `ops/meet/stage-assets/`. Neither build grants call access.
