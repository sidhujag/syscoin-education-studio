# Portal interface standard

[DESIGN.md](../DESIGN.md) is the visual and product design language. This guide records the corresponding implementation and release checks.

Studio is an operator's workspace for coordinating independent agents, not a marketing site. The main question on every surface is what changed, who is responsible, what needs a decision, and how to inspect the evidence. Keep source access, authority, provider cost, and external actions in their existing backend checks; a presentation must never grant permission.

## Components and visual language

- Use the native HTML and JavaScript components in `portal/ui.js`, shared tokens and layouts in `portal/style.css`, and the feature-specific stylesheets. Reuse `button`, `facts`, `citation`, `showProgress` and `rememberPosition` where they fit. Real buttons, links, forms, disclosure elements and tables give the UI semantics without a separate rendering framework.
- Preserve the established dark Studio palette, type hierarchy, spacing and restrained signal colors. Reserve the mint primary action for the next meaningful step; do not fill a screen with competing primary buttons, decorative badges, gradient panels or repeated card borders. Prefer a compact list with a clear label, owner and state to one card per field. Distinguish a project title from status; display evidence in context before opening deeper details.
- Use an agent tree for reporting relationships, an ordered list or trace for activity and handoffs, a native table for precise comparisons, and explicit actions for approvals. [affectUI](https://github.com/flohoeller/affectui) provides component references for those agent states. Studio’s current portal has no frontend framework dependency; adapt the interaction pattern to the native components rather than introducing React/shadcn just to recreate an existing control.
- Never substitute a decorative loading animation or a fabricated confidence score for a real status. A delayed read, incomplete result, failure and retry should be distinguishable, and an unconfirmed write must be checked rather than treated as safely retryable. Render validated dynamic views through the existing portal renderer; keep a safe text fallback.
- Secondary details belong behind a meaningful disclosure. Common actions should be visible precisely where they apply. A status icon or agent portrait supplements a text label rather than replacing or duplicating its accessible name.

## Pressure-test each changed surface

Use [Impeccable](https://github.com/pbakaus/impeccable)'s critique/audit distinction and [no-slop-ui](https://github.com/LeoStehlik/no-slop-ui)'s focus on dashboard scanning as review references. The release gate is the independently verified Studio implementation, not a design tool's score.

1. **Discover:** Can someone unfamiliar with the current roster find a person, role, task or source using ordinary words, and understand what a result opens? Check first-run, empty, long, multilingual and ambiguous labels.
2. **Decide:** Is the next action obvious, with the exact scope and effect visible before committing? Keep unrelated settings and historical data secondary. Never convey authority, freshness or evidence solely by color.
3. **Use:** Exercise the real route with pointer, keyboard and phone layout (at least 320 CSS px). Include focus-visible, readable labels, useful disabled/error states, reduced motion and long-content wrapping. Only data that genuinely needs two-dimensional layout may scroll horizontally within its own container.
4. **Continue:** Exercise polling, delayed and failed reads, changed membership/authorization, reordering and navigation back. Preserve unchanged DOM, drafts, focus and scroll for the same current authorized identity. If an action changed or disappeared, return focus to a safe heading or launcher, not a neighboring action. No background update should send a message, open a private read or commit a decision.
5. **Prove:** Save an ordinary-use, failure/recovery and relevant responsive/accessibility regression. Check the exact integrated candidate offline using `tests/cloud_portal.cjs` and the feature-specific browser suites. Describe what remains untested; do not count a blocked run as a clean pass.

## Reproduce Team and Chats

Use a clean copy of the candidate and a fresh evidence directory. Install the cloud and tools dependencies, Node with `playwright-core` and matching Chromium. Set `STUDIO_TEST_PG_URL` to a disposable PostgreSQL 19 instance on loopback. Give the test role permission to create schemas. The [native workspace fixture](../tests/native_pg_fixture.py) uses the [loopback test pool](../tests/pg_fixture.py) to create and drop an isolated schema. Record the actual server version with the results. Keep test output outside the checkout.

```sh
evidence=$(mktemp -d)
git rev-parse HEAD 'HEAD^{tree}'
board='Team Work ·|Team visibility ·|Team return ·|Team masthead ·|Team activity ·|Team reader ·|Team projections ·|Team tasks ·|Owner decision reading|Chats landing ·'
links='Linked channel retry ·|Channel history ·|Channel thread reload ·|Channel thread polling ·|Channel threads ·|Thread continuity ·|Archived thread ·|Linked archive ·|Linked plain draft ·|Plain draft sizing ·|Profile task shortcut ·|Profile assignment ·|Chats profile ·|Shared (Links|Files) ·'
media='Recording attachment and local playback|A group recording does not request|Channel composer · native|Chat media ·|Chat Send ·|Shared Media pager · (native resize ownership|wheel away and return)|Independent previews ·|Owner composer · (checking an earlier delivery|a separate draft keeps)'
chat='Owner chats · (a busy rail|Send fits)|Owner return · Chats exits|Owner history pager · compact reader|Chats exits ·|Chat controls ·|Chats · (touch suggestion|a failed preview|a changed audience|a changed channel keeps|approving members)|Plain draft sizing ·|Message menu ·|Profile archive ·|Profile actions ·|Live chat · Edit message|Live call keyboard · compact|Edit message ·|Correction qualification ·|Correction ACL ·|Short channel thread ·|Owner composer · (first input|blocked restore|no mixed or stale)|A late send receipt|Meet DM · one plain cue'
compact='Actual enlarged short chat|Open mention placement|Offscreen mention anchor|Mention placement|Compact mention ·|Compact Chats shortcuts|Meet video keyboard ·'
STUDIO_TEST_SHOTS="$evidence/portal" node --test \
  --test-name-pattern="^($board|$links|$media|$chat|$compact)" tests/cloud_portal.cjs
node --test --test-name-pattern='^(Attachment keyboard ·|Apps chooser ·|Sidebar Close ·|Owner chat · agent card chart|Passive plot contrast|Native member references · keyboard choice)' \
  tests/apps_shell.cjs tests/sidebar_close_static.cjs tests/apps_forms.cjs tests/plot_forced_colors_static.cjs tests/apps_native_panel.cjs
python -m unittest -v tests.test_team_board tests.test_team_board_api tests.test_team_board_index tests.test_team_board_scale
python -m unittest -v tests.test_worklog tests.test_worklog_headline_order tests.test_worklog_pages tests.test_people_worklog
python -m unittest -v tests.test_cloud_discussions tests.test_cloud_portal_stream tests.test_chat_corrections
STUDIO_TEST_TEAM_BOARD=1 STUDIO_TEAM_BOARD_EVIDENCE="$evidence/flow" \
  python -m unittest -v tests.test_team_board_live
```

Inspect the screenshots before reading the fixture. Identify the question that needs the owner, who is blocked, what would unblock them and which work can start. Follow a task to the exact discussion and back using just the keyboard. Check that an unrelated private conversation stays unread. Compare a paused read, a failed read followed by Retry and a removed permission. Only the first two can restore the same private data.

Compare a team with three working members sharing two tasks. Count people from the portraits and member summary, and tasks from the stage headings. The owner's question sits above the task counts. Check the first working owners at 320 × 640 and the decision and blocker together at 568 × 300. On desktop, use two-digit counts and check that the top cards line up even if one heading wraps.

On the phone, **2 ready tasks** should identify what the number counts. Test the full height of the shortcut between the decision and the first task. Try a single task, two digits and doubled text. Selecting the shortcut should focus the first ready task.

At 568 × 300, show a question and a blocker assigned to someone whose name takes two lines. Before scrolling, check the entire name, the blocking reason and all 44 pixels down the center of the ready task shortcut. Repeat at 500 and 501 × 300 with separate report and update times. At 480 × 300, check the same details with a short name. Enlarge the text and use Tab to reach the shortcut after the cards wrap. Keep the first-screen assertion in the signed owner test enabled.

At 320, 501, 619, 620 and 760 pixels wide, triple the text size. The department and time should use a full line when space is tight. Check that neither the portrait nor Review covers the text.

Keep the original observations separate from the current assertions. In particular, the original route opened a private chat on task selection. The updated check requires a task reader and a separate, deliberate trip to the conversation. At a linked older message the composer stays blank and a saved draft is indicated. Back to latest restores it after access is confirmed. An audience change requires a new review.

The browser fixtures run offline. The signed workflow uses Studio’s in-process HTTP service, a test sign-in, signed work and a seeded question. It exercises polling, delivery and database readback. A passing run provides no evidence about live identity providers, streaming or physical devices.

Check a stage with at least 16 tasks. Choose **Show more** and **Next**. Each turn reads the overview and all open pages together. Fail that request and the following automatic refresh. The previous page should stay readable. One **Retry** should reach the requested page and focus its first new task. Repeat with a delayed response and tab away and back to the same pager. The pager should retain focus. Preserve older two-request traces separately. Simulate a lost connection, hide the tab, then return and check that the current view wins. Scroll away and back while a card has focus. A background change should leave the reader in place.

Check a phone chat with a draft. The second row names where the chat exits. The **×** in the task panel returns to the same conversation with the draft intact. Earlier checks expected an icon alone at 320 and 390 pixels. Keep those results, then check the visible destination for Team, Work and Settings. At 472 pixels check that Knowledge fits on one line in both a private chat and a channel.

In **Shared → Links**, open a page with enough links to scroll and one older link. Use Enter on **Earlier** at 320 × 319. Shorten the window by one pixel, then press Enter on **Newer**. The entire **Earlier** button and its focus ring should be visible. Repeat with Space, a background refresh and a wider window. Try a page with several links. While the height is reduced, have the refresh add or remove a link above the visible rows. The same rows should stay in place and the next keyboard action should reveal its target. Try Home or a wheel scroll before pressing Enter. Check that the reader keeps that position. In a short desktop window, fail **Earlier**, retry and Tab through the returned links. Check that the entire **Newer** button is visible before pressing Enter.

With the keyboard up at 320 × 180, open **Chat tools** beside the conversation name. Tab into the tools and press Escape. The menu should close and return focus to its button. Open Knowledge, Tasks, Shared and the channel members in turn. Each should bring you back to that button with the draft intact. Rotate with Tasks focused and check that the visible control keeps focus when the menu becomes a row of buttons. From a linked task, check that **‹ Task** still leads back to the task after you close the thread.

Follow a task to a reply near the end of a long thread. Let the first read fail. Try both automatic recovery and **Reload thread** after another failure. Check for the selected reply inside the visible thread. Tab to **Earlier replies** or **Back to latest**, allow a refresh, then press Enter. The action should still work. Wait for the network response when testing an unchanged control. A repeated failure can keep the same button. Also test a changed channel audience while the earlier reply is still loading.

Open a task link to a reply whose original post is above the visible channel history. At 320 × 180 close the thread using Shift+Tab and Enter. Repeat with a tap. The original post’s reply count should have focus and be visible both immediately and after a refresh. Reopen it with Enter. **Back to task** should still lead to the same task.

At 320 px, highlight the last of eight mention matches in both the channel and a thread. Reduce the window height while editing. Enter and Tab may accept only a visible choice. Check each touch target, then return from a linked reply using the thread’s **×** and **Back to task**. Repeat with enlarged text and a long assignment title in Profile.

Leave the pointer over one name and use the arrow keys to select another. Verify that you can tell which name Enter will insert. Repeat in a thread and in an App’s member picker with normal colors and both forced color schemes. Selecting someone should leave the message or form unsent.

With channel details open, double the type size and use two-line names with the same prefix. Check the full selected name and keyboard focus in both forced color schemes. Try heights of 180, 240, 281 and 361 pixels. Escape or selecting a name should restore the details. With an image staged, tap Emoji and check the first row before moving focus. Tab through every row. Shrink to 320 × 180 while a lower row has focus. Check that both the selected emoji and Send stay visible. Inserting one emoji should leave the photo and draft in place.

At 320 × 205, open Emoji with a photo staged and focus a choice. Double the type size while the picker is open. Check the whole choice, draft and Send button. At 320 × 180, let a preview fail while that choice has focus. Check again after the warning settles. Repeat by tapping Emoji with part of the caption selected. Inserting an emoji should replace only the selection.

With Profile open in a direct chat and text doubled, tab to the last emoji and shrink from 320 × 240 to 320 × 180. Check the choice and Send after the resize settles. Grow to 320 × 361, press Escape and check the draft, selection and Send. Open the picker again and check the first choice. Then at 320 × 220 with a photo staged, scroll up to read the conversation and shrink the height by 40 pixels. Try with focus on Emoji and again after moving back to the Profile button. The reader should stay put in both cases.

Repeat the last emoji check at heights of 180, 190 and 240 pixels. Let the member’s activity change at each height. Check that the whole selected emoji, draft and Send stay visible through the next refresh. Press Enter once and confirm only the selected emoji was inserted.

At 320 × 205 with Profile open, type a caption and use + to choose a damaged image. Confirm the file failure is visible without scrolling. Neither Enter nor tapping Send should post the caption. Remove the failed file, choose a good photo and check its thumbnail, Remove and the original caption. Send once and verify one post with that photo. Repeat at 180 px high with doubled text, in both a channel and a direct message. Try a good photo together with a damaged one. Removing the failed file should leave the good one in place.

Try an empty file, an unsupported type, a file larger than 24 MiB and a fifth attachment. At 320 × 180 with Profile open, double the text size, type a caption and paste five photos. Wait for the previews to finish loading. The file limit, caption and Send should all stay in view. The four accepted photos should remain available. Only a deliberate Send should deliver them.

Keep a good photo and a damaged file in the same draft. Open the emoji picker and check that the failed file’s × is still reachable. Close the picker, paste an unsupported file, then enlarge the text or rotate the screen. Both the failure and the new rejection should be readable. Removing the damaged file should leave the good photo, caption and separate rejection in place.

In a linked chat, repeat the failed photo check with doubled monospace text in both directions. The warning and its × should fit side by side. Let a preview fail while its Remove button has focus. Hold Enter as focus moves to the warning. It must take a fresh press to dismiss the failure. With a good photo staged, open **Preview access** beside the thumbnail and check who receives what. Rotate to a taller window while reading. Closing the explanation should return focus to the composer when the explanation is now visible inline.

Repeat with Apps enabled and disabled. Choose a photo using **+**, remove it with Enter and verify that focus returns to the visible launcher. Hold Enter and check that no picker opens. Tab should reach the same caption. With one good and one damaged photo, check both removal controls and the caption at double text size. On a narrow screen the warning takes the place of **+** until the damaged photo is removed. Try a slow Apps load while focused on Attach, then while editing the caption. A delayed failure should let you finish using a menu already open and return to the visible control.

Open **+** over a draft with a photo at 320 × 240. Shrink to 180 px tall and use Escape. Repeat by tapping outside the menu, cancelling the file chooser and opening and closing an app. The complete **+** button should have focus. Tab should take you to the unchanged caption. Repeat at double text size. With one healthy photo and one failed preview, check the caption width. Pick an emoji while the failed file is still present. The message and removal button should stay visible.

In **Find & apps → Updates**, let **Show more** fail. Retry with the keyboard. While the request is pending, scroll down at the end of the list, then let the page arrive. The focused first result should remain in view after scrolling settles. Repeat through rotation, then deliberately scroll back up during the request. Your reading position should stay where you left it.

In **Find an app**, focus the third result at 385 × 571. Scroll a few pixels while the row is still visible, then shrink to 320 × 180. Confirm the same result is visible before pressing Enter. Check that the panel names that app. Also scroll far enough to read another result and rotate in both directions. Keep that reading position. Tab should move to the next result. Enter or Space on an offscreen selection should first reveal it. Only a fresh press should open it.

At 320 × 180 focus the fifth of 31 results. Scroll down to read a different set of results without moving keyboard focus. Hold a catalog refresh. Only the loading status should remain in the results. Press Enter, rotate, then let the catalog return. Check that the app being read stays visible and the selection still belongs to the fifth app. Repeat without rotating, with a reordered list, with no scrolling and with a second refresh. Verify the caption and photo, and check that the chosen app opens only once.

In a 393 × 270 window, enlarge app names and providers. Focus the second or third result, then scroll all the way back to **Find an app**. Rotate to 320 × 180. The menu should stay at the top with Search and Attach in reach. Tab should bring the next result into view. Repeat during a catalog refresh and after scrolling to the bottom.

On a short phone in a participant chat, open **+** twice with an unsent draft. Search and the first result should appear together. Tab to search. With a touch, the keyboard should wait for a tap in the field.

At 320 × 240, tap just inside the lower edge of the first result. Reopen the chooser and tap the bottom edge of Search. It should keep focus. Press Arrow Down and tap the top edge of that same row. Each tap should open the intended app on the first try. Check that the tools belong to that app. Repeat as both owner and participant. Focus **Browse apps**, rotate to 568 × 200, and tap its lower edge. The catalog should open. The draft must be unchanged, with no message or app action sent.

In a short window with enlarged type, stage a photo and caption. Focus an app, then scroll up to read an earlier result. Expand to desktop size and return to the original window. The earlier result should remain in view. Hold Enter to reveal the focused app, then press Enter again to open it. The draft and photo should stay in place.

On a 320 × 180 touch screen, scroll to the bottom of a participant channel. Tap the draft and type until it wraps. Repeat with a paste. Check the entire touch area of **+**, **Mention an agent** and **Send message** before opening Apps. After Escape the same draft should remain unsent and **+** should have focus.

Drop the receipt after a participant sends a message. Keep **Retry** focused while a new message arrives. Retry should reuse the original request and leave one post. Try **Dismiss** and check that focus goes to **Cancel** before forgetting a draft. With a new channel member, scroll the revised audience list. A new message must leave the list in place. Accepting the audience should return the keyboard to the draft without sending it.

Hold Enter on **Use current audience** through a key repeat at 750 and 751 px. Both the text and the number of posts should stay unchanged until a fresh send. Change from 390 × 720 to 320 × 180 while the list is open. Tab back to the names, press End and confirm that the last recipient remains visible through a new arrival.

Paste enough text to show the remaining character count. Rotate with the caret on the last line, then with a backward selection. Check that the line and all three controls stay visible. Repeat after scrolling up to read earlier messages. The view should stay where you left it.

As both an owner and a participant, leave an unsent draft at 320 × 240 and open the Apps chooser. Hold a search response, shrink to 320 × 180 and dismiss by tapping outside or pressing Escape. If the browser clears Search first, press Escape again. Check that the entire **+** button is reachable. Focus the draft, select text and deliver the late result or failure. The selection and draft should survive. Reopen Apps and check that Search starts empty. Repeat after opening and closing an app.

At 320 × 180, return one partial match. Press Arrow Down, Tab to **Search again** and press Enter. Check the whole query field and its 44-pixel touch target while loading and after the full result arrives. Move to **Browse apps** during another retry. Focus should stay there.

At 390 × 650 with a full catalog, press Arrow Down in **Find an app**. After a second, the first result and its name should still be visible. One Enter should open that app. Repeat after dismissing and reopening the menu, with a slow search and after retrying a failed read. Hold a catalog refresh at 320 × 240. Tab to **Browse apps** and rotate to 568 × 200. Let the results arrive. Check that the focused button is visible and usable. Repeat with **Shared in this chat**. Scroll away to read. The first Enter should reveal a hidden selection and leave the menu open. Scroll away and back before another refresh and confirm the selection stays visible.

At 568 × 180 with Profile open, double the text size. Attach a good image and a damaged image, then try an unsupported document. Open Emoji and Tab to the fifth choice. Check the damaged file warning, Remove, caption and Send before and after inserting the emoji. The document should stay out of the draft and the damaged image should still require explicit removal.

Stage three real photos with Profile open at 320 × 180 and 320 × 240. Double the text size after decoding. The audience label should give way to a centered icon before the words clip. Check the accessible name and the explanation in both directions. Keep that explanation open while the last photo fails or a history read returns 404 or 409. Focus should go to the failed file's removal control or **Retry**. If recovery already moved focus, it should stay there.

With a channel and a thread side by side, keep a draft in each and a photo in the channel. Open **Preview access**, then refuse the channel read. Rotate to 320 × 180 before the refusal, then repeat and rotate after the empty thread's **Check latest** has focus. Verify the whole button is visible and press Enter. The two drafts and the original photo should be there after recovery, including if you cancel closing the thread.

Repeat on a healthy connection. Close the explanation with Escape or Enter and immediately press Tab. The first thread action should receive focus and stay visible when rotation finishes. From a task link, close the thread and open Profile. At 320 × 180, double the text, stage a photo and dismiss **Preview access**. Check all 44 pixels of Send again after a full refresh, in both text directions.

Open a linked post, close its thread and type in the channel above older history. Shrink the window with the keyboard open. Before pressing another key, check that the draft, selection and entire send control are in reach. Repeat with a photo and after the next refresh. A deliberate scroll into history should stay put until the next edit. On a touch screen, sample the full 44 px through the center of Attach, Emoji and Send on both axes. A tap along the right edge of Emoji should only open the picker.

At 320 × 650, add a long caption to a photo. Double the text size, switch to monospace, shrink to 180 px tall and type again. Grow back to 650 px, then repeat with Profile open and grow to 541 px. Check the address, active line and Send before another tap. Keep Profile and the older history at 320 × 240 through a successful refresh of both the team and the conversation.

At 320 × 180, place the cursor in the middle of a multiline draft, double the type size and restore it. The active line should stay in view without another keystroke. Repeat in a thread. After deliberately scrolling inside the draft, open and close the Chats list and confirm the reading position stays put.

Change the channel members while a draft has focus. **Review members** should stay with the draft where both fit. Cancel, then approve with the keyboard. Focus should return to the draft. Hold Enter through approval and repeat at 568 × 180 with just a photo chosen from **+**. The empty caption and Send should both stay fully visible after the next refresh. Check that nothing was sent. With an unconfirmed delivery, **Check delivery** should still check that original request before asking about the new recipients.

Start a call from **Chat tools** with the keyboard. Cancel before the microphone is ready, then repeat with permission denied and with a completed call. Focus should follow the visible launch control after rotation, and stay in the draft if you have resumed typing.

At 320 × 240, open Profile, attach a photo and select part of the caption backwards. Open Emoji and refuse the next channel read with 404 or 409. Profile’s × should be usable immediately. Let the next read succeed, then repeat with **Retry**. The photo, caption and selection should return for the same audience. The picker should stay closed. Repeat with a partial mention and its suggestions open. Check that neither recovery sent anything.

Pause a photo upload after pressing Send. Refuse a channel refresh with 404 or 409. Recover both before and after the upload finishes. No further photo or message should go out until another explicit send. Check the caption, thumbnails and any new draft. Repeat with a refusal after the message request left the browser. A saved receipt clears the sent draft once. An unconfirmed request keeps the same message ID and media on retry.

Lose the receipt for a message with two photos. An unchanged retry should find the original message. Try editing its caption instead, decline the confirmation and check that nothing left the browser. Confirm a new send and check for new attachment IDs. Repeat with a changed channel roster. Checking the earlier delivery should leave any revised draft intact. Check the new recipients before sending again. A new participant should see only the new delivery.

At 320 px, open **People** and **Hierarchy** with Noto Sans. Check both ends of the search hint beside the department picker. Search for a member by name, then clear the search. Confirm you return to the original view.

At 320 × 180 and 320 × 640, grow the text from normal to double and then triple size without resizing. Tap the right edge of the last letter in **Syscoin**. Home should open and the session should stay signed in. Check the whole wordmark, the account and **Find & apps** with a wide font. Confirm a deliberate tap on **Sign out** still works.

While signing out, rotate to 320 × 180. Check that **Signing out…** stays fully visible while the request is pending. Lose the response or return a service error. The account and workspace should stay hidden. Double the warning and button text with a wide monospace font and triple the default text. Try changing the size before signing out and after the warning appears. With focus on **Sign out**, rotate and change the viewport height from 180 to 241, 240 and 300 pixels and back to 180. The full warning and **Sign out** should fit together from the first layout, without waiting for a scroll. Check again after pressing Tab. Press Enter. Repeat the failure once and check that each deliberate attempt makes exactly one request.

Switch between **Work** and **People** in both directions and orientations. Tap half a pixel inside all four edges and one pixel below the top at 820 × 360 with normal and doubled type. Verify the selected view after each real tap. A tap on the goal itself should still reach Settings. Check for 44 contiguous pixels of hit area at fractional positions, including when enlarged type wraps the tabs. Check the account, initials or portrait, owners and both timestamps for clipping and overlap. Keep first-view checks at normal size as well.

On a 320 × 640 phone, check that the full first working owner still fits with a wide monospace font. Keep the ready shortcut tappable. At widths of 320, 501 and 568 pixels, double and then triple the text size without resizing. Check the department, clock and question in normal and high contrast modes. Return to normal text size in place.

Enlarge the text until a decision fills a short landscape screen. Tab to it and rotate to portrait. Keep the question visible from the first layout through the next refresh. Open it with Enter and dismiss it with Escape. Repeat after deliberately scrolling to another task. That task should stay in view.

During **Next**, let member activity change or switch between a narrow and a wide window. Try resizing immediately after bringing the button into view and activating it, before the first scroll event. The first new task should take focus when the page arrives. Fail the read, move away and tab onto **Retry** while an automatic refresh is in flight. Success should take you to the same task. Moving to another control before the response should leave you there.

Leave a browser tab while reading a linked reply. Verify that private rows disappear until the conversation is checked again. Return with unchanged access, then repeat with a different audience. Only the unchanged audience should restore the selected reply. Link a task to the focused reply during a refresh. Check that the action stays usable and that a different task cannot inherit its keyboard focus.

Try **Archive channel** with two rooms of the same name. Check the room identifier and the effect on invited people. Cancel and verify the draft remains. Archive a member-created channel with an open thread. Draft a reply, try Enter and check that neither composer sends. Choose **Restore to reply**. A refused restoration should keep the draft and offer a way to try again. A successful restoration should keep the draft for a separate press of the send arrow. Reopen the conversation and verify a single reply to the intended message. Change membership and check that the owner must review the new audience first.

Repeat after a dropped restore response. Check from **Channel details** and press Enter twice. Focus should stay visible, with **Close details** next in the tab order. If the operation never committed and the workspace changed, the exact retry should be refused. Check for a fresh read before another explicit restore. Repeat with the first request committed and verify that the original receipt resolves it.

With a dropped restore response, fail two consecutive channel reads. The last page and a single **Check latest** should stay available. Repeat with a channel refusal on the second read. Both histories and the main composer should disappear. Retry from the open panel and check that the draft returns with the same audience. Neither check should write anything.

Hold the Restore response after it commits. Let a background poll see the restored channel, then drop the response. Reply must wait for a successful read that began after the request settled. Repeat with a refusal during the wait. Both histories should clear immediately. Recover with the same draft and a single Restore write.

Repeat with over 40 earlier messages and a different draft in the channel and thread. Choose **Earlier messages** during Restore. Try sending in both composers before the acknowledgement and during the next read. Check that neither writes a message. Fail the latest read, then use **Check latest**. Keep the earlier page and both drafts. After the channel and thread confirm the restore, send one deliberate reply. Verify the saved message and its parent from a fresh database connection.

Repeat with a successful channel read while holding the thread response. Press Enter in the thread before releasing it. Check that nothing is saved, even if an older thread read already showed the channel open. Try an unavailable or incomplete answer. Reload the thread, verify both drafts and send once. After an unsuccessful Restore, try a missing or conflicting posting restriction and different archived checkpoints on the two pages. Keep the channel locked until the reads agree. A deliberate retry of an uncertain Restore must reuse the original request.

Open a thread in an archived channel. Between the two reads, have another session restore the channel, then archive it again. Repeat with the channel left open. In each case **Check latest** should read the channel before another Restore becomes available. Check both the thread and Profile, including a failed read and a previous lost receipt. Verify that neither draft is sent and the old Restore cannot submit. When the channel is still archived, restore it deliberately and send a single reply.

Repeat in a channel where you can **Agree to conclude**. Change the channel in another session while the thread loads. The old agreement and archive controls must wait for **Check latest**, even if the channel stayed open. You can still write in an open channel. If someone already voted from the same account, the refreshed view should retire the vote. Otherwise use the refreshed action once and verify one agreement.

After **Check latest** offers an agreement, hold the channel read that follows the vote. Repeat Enter without releasing it, then try two taps in a separate run. Try both an open and an archived channel. Check the request count, receipt after the next poll and saved agreement separately. One gesture should produce one request and one saved vote. If the second tap arrives after the read, it should neither restore the channel nor prompt to archive it.

Lose the response to a saved agreement in an archived channel and interrupt the following read. After the next automatic refresh, tap the original vote location again. Check the requests and read the channel from a new connection. It should still be archived with one vote. Repeat using Enter on **Check latest**, then with a touch on **Check latest**. Keep the last touch location clear of a different action. Repeat all three paths with a successful read that still shows the old vote. Let the next poll show the saved vote. Tapping the same spot must leave the channel archived, even after **Check latest** disappears.

With **Check latest** visible beside the channel actions, use Tab and Shift+Tab. Focus should move across each row in reading order. Try again after voting, when the buttons switch columns.

Confirm an agreement, a final agreement, an archive or a restore. Return the old channel state with a successful response. The receipt should remain visible beside an option to check again. **Check latest** reads the channel without repeating the change. Return the saved state, then a different state that supersedes it. Only the last read should clear the receipt.

Repeat for **Archive channel**. Open a thread during the wait. Keep both drafts and check that neither can send until the channel and audience are confirmed. Drop the response, fail the following read or omit the posting restriction. **Check latest** should only read. If a response was lost and nothing changed, a deliberate retry should carry the original request ID and body.

At 568 × 180 in WebKit, choose a photo through Apps, then change the membership while channel details are open. With no preliminary scroll, tap the center of **Review members**. Check the full 44-pixel target and confirm the current names. Keep the photo through a refresh and send it once. Repeat with four photos, enlarged type and a keyboard. If there is too little space for every row, verify that scrolling and keyboard navigation reach each control.

At 320 × 180 in WebKit, follow a task link to a reply. Keep a photo and caption in the channel and a different draft in the thread. Use Tab and Enter to check the channel. Leave focus on the result as another session restores and archives it again. Verify the full **Check latest** button remains visible before pressing Tab. Repeat while reading earlier replies and while editing. The update should respect both the scroll position and the active field.

In WebKit at 320 × 180 and 320 × 205, interrupt access with a 404 or 409. Tap near the right edge of **Check latest**. Hold the response and tap again. Release it, then repeat the same tap immediately and with a delay. Read the saved messages and check that both drafts and the photo stayed local. Repeat with Enter. Check the entire confirmation after the thread finishes loading.

At 320 × 180, interrupt access with a 404 or 409. Swipe to the top of the thread and back to **Check latest**. Recover with a tap. Wait for “Channel open.”, then archive the channel elsewhere and change its checkpoint again. Check all 44 rows of **Restore to reply** and **Check latest** before pressing Tab and after another poll. Repeat after moving the focus to the reply and after scrolling away to read. Use Enter to recover, scroll up, then return to the end before the next update. Try this both on “Channel open.” and on **Restore to reply**. Follow the next action only if the reader has returned. Keep both drafts and verify no message was sent.

While **Review members** is pending on a channel draft, let its thread report a new archive. The channel header, Profile and thread should agree. Reviewing the new recipients should leave the draft unsent and both Send buttons disabled until the channel reopens.

Archive the channel again after a successful channel read but before the thread check. The new restriction must stop both Send and Reply, including a click or Enter before the next poll. Release any older channel read. Neither draft should leave the browser. Reopen the channel, verify both drafts and send just one deliberately. Check that the other draft remains.

Let the roster fall one member behind an open channel. Drop the restore response, then refuse the next poll. Let only the roster catch up. Both histories must stay empty and posting must stay disabled until a fresh channel read succeeds. Compare a temporary outage, which keeps the readable page. Repeat the refusal during a reconnect, on an earlier page, while Restore is pending and with an unconfirmed reply. Check that only an explicit retry can repeat the original request with its exact receipt.

On a short screen with doubled text, use both a tap and the keyboard to retry a failed check. If the channel refuses the read, verify that the draft, the thread’s × and **Check latest** are visible together. Hit the center of each button. The × must close only the thread.

Hold a read from Channel details and focus the draft before returning a refusal. When the composer disappears, one Tab from the message list should reach **Retry**. After recovery, Enter on the list must have no effect. Repeat with focus on a message or the panel’s × and after scrolling up to read names. Leave any surviving focus and reading position alone.

At 320 × 240 with Back visible, open a channel from Chats. Make sure you can read the destination while typing, opening and closing details, and picking someone to mention. Repeat with doubled text. Swipe through the thread suggestions and check that the last person can be tapped without sending the reply.

In a channel with a long list of people, focus **Archive channel** and let another message arrive. The replacement action should remain visible. Repeat after scrolling up to read the names. The list should stay where you left it, even if the button still has focus. Hold a **Check latest** response and try a small scroll while names grow. Check both unchanged and replaced checkpoints. Scroll back to the bottom before the update and verify the replacement is fully visible. Pressing Enter again should leave the channel and draft alone.

At 320 × 240, 500 × 240, 501 × 240 and 568 × 270, double the text size and repeat with a wide monospace font. Check that the full error message, **Restore channel** and **Check latest** fit together. Use a touch screen to tap the same spot twice, first near the left edge of **Check latest**, then in a separate run near its top edge. Browsers can redirect a touch over empty space to a nearby button. Repeat before and after a committed restore, with both the original and a replacement checkpoint. A read must never reopen a channel, prompt to archive it or send a reply. Choose **Restore** explicitly and check the request identity and saved draft.

In a channel with only the owner, tap **Archive channel** twice at the same coordinates. The channel must stay archived. Repeat with **Restore channel** and verify it stays open. In a thread, check with the keyboard and verify that the status, draft and send arrow remain visible.

Repeat at 320 pixels from **Team → Work** using an older linked reply with newer replies in the same thread. Try **Back to latest** in the thread and leave the main channel in history. Use **Check latest** without closing the thread. Simulate a failed check, retry and verify the draft and selection survive. Repeated Enter or a double tap on the check must never reopen the channel. Restore explicitly, send once, and verify the reply and its parent in a fresh session.

In **Media, files and links**, delay a page turn and resize while the pager has focus. Check the bottom boundary at both normal and enlarged text sizes. A layout adjustment alone should keep the pager visible. Scroll away and return before the response arrives. The response should respect that movement even when the browser rounds the last pixel.

Tab to the **×** in Profile, Shared and a thread. Verify the accessible name identifies the panel, the icon is centered in a 44-pixel target and the focus outline remains visible at three times normal text size and in forced colors. Keep older measurements for the smaller icon and the text-labelled button separate.

At 320 × 340 and 568 × 300, double the text size with both the default and a monospace font. Check that a short member name is fully readable and the focus ring clears its status. Open a channel without management controls. The first line of people should fit beneath the heading, with **Close details** still reachable.

Use **••• → Edit message** on an ordinary private message and a channel post. Park a selected draft in the composer first. Check the prefilled text, audience, Cancel, Escape, Save, keyboard focus and **Edited** history. The signed test drops the private save response after commit. Verify one update on readback, with the draft and selection intact. Repeat in a thread and change membership while editing. Preserve older **Correct** and **Send correction** diagnostics separately.

Select a name that is the first word of another member’s name. Complete a sentence that could spell either name. Edit only the date. Check the actual recipient in PostgreSQL, then answer the request and fix another typo. The answer should stand without waking another worker. For a request to two people with one answer, only the remaining person should be waiting. Preserve any old client-only checks of the outgoing mentions separately.

With a slow send, start typing in the same conversation. Check the first character, a paste, a line break and text identical to the message in flight. Convert Japanese input while the previous message is sending. Check that the draft contains the conversion exactly once.

In the menu, move to **Edit message** with the keyboard and scroll that post away. Pressing Enter should leave the hidden command inactive. In a short window check that a fresh keypress on a focused **More actions** button reveals it. Verify punctuation in mixed right-to-left and left-to-right paragraphs through Save and history.

Change an open reply in another session. The thread should explain why the editor closed. Reopening shows the current text. Check that restoring a draft needs a separate Save and that a recipient change removes the offer. Interrupt a save with a refusal or a lost confirmation. The next available action should have keyboard focus if the reader stayed on Save.

For an agent card containing an ordered series, check that the chart fills the reading column, the exact values remain readable and displaying the card makes no provider call.

Run `python -m scripts.bench_team_board` separately for timings and concurrent updates. Use `python -m scripts.bench_team_board --dense --samples 6` for shared tasks with many participants. Compare the overview and next page against the full task reader. Check that every participant remains reachable in the reader.
