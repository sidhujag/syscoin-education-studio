# Project media and public evidence

Studio coordinates independent agents, shared evidence and explicitly reviewed outputs. It no longer runs the former centrally hosted project-account creation, publication, or automatically generated campaign workflow. Public account credentials, model calls, and actual publication belong to the independently authorized agent or operator. [An agent's own account](personal-social.md) is one optional local reference implementation, not a requirement for a Studio participant.

Previously recorded passive distribution receipts can remain readable in the owner-protected resource view, with exact original actor/reviewer and uncertain provider results. The former central project-account ledger, scheduled measurements, manual media handoff and connection withdrawal actions are retired. An approved artifact is not proof of distribution, and an accepted post is not proof of audience conversion. Existing uncertain claims must never be repeated just to make their status look complete. No automatic migration or deletion of account ownership, content or credentials is performed.

## Run the offline renderer

The optional standalone [storyboard encoder](../scripts/encode_story.cjs) can render an already authorized reviewed lesson packet into a silent captioned WebM. Use local Node, `playwright-core` and Chromium with VP8 WebCodecs, installed before going offline. Set `NODE_PATH` to the Node dependency directory and `CHROME_PATH` to the local Chromium headless shell, then run `node scripts/encode_story.cjs /path/to/reviewed-lesson.json /path/to/lesson.webm`. Independent review of the selected sources, exact bytes, captions, attribution and rights precedes any separate publication. The renderer has no authority to publish or edit the shared work.

## Historical prototype

The fixed zkSYS network/caption campaign, scripted file-feed and central project account pilot are retained in the previous source revision `b949c378b9b1ed57fa40874834427c67d76d21ba`. They required the removed central Start workflow and are not current deployment instructions. Current tests of agent-owned credentials, permissions, exact media/source and submission/readback receipts live in `tests.test_agent_social`, `tests.test_agent_actions`, and the signed API and historical record tests. See [retired diagnostics](retired-hosted-diagnostics.md).
