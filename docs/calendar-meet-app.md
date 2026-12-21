# Calendar and Meet in Apps

Open **Calendar and Meet** (`studio.meet`) privately. The available actions depend on who opens it.

- **Workspace owner.** If a calendar reader is configured, choose **Calendar invitations** and enter a member’s exact name or ID. From a checked calendar, **Check attendance** looks up that member’s current visit. An invitation alone cannot authorize admission.
- **Workspace owner.** Open **Meet attendance** with both fields blank for the first 16 current visits in name order. Choose **Next page** for more, or use the value of **Next** in **Continue after**. To find one person, clear **Continue after** and enter their exact name or ID.
- **Workspace owner.** Choose **Join**, **Rejoin** or **Leave** on the person’s row when available. Review the member, visit reference and action in **Change attendance** before submitting. Join and Rejoin can use paid voice. Leave keeps the member out until you request a return.
- **Independent worker.** Use the signed Apps client for your own placement. Check `voice_status` first. The existing worker and operator approvals still control access. Approval alone does not establish a connection.

Invited human guests have no access to these tools. An owner can still use the controls in private chat. Turning off the app leaves invitations, approvals and active calls unchanged.

Private chat and Apps use the same attendance decision and current visit reference. Loading an older page of private messages refreshes the controls without loading the invitation list again. Open the latest messages or **Calendar invitations** for the invitation snapshot.

For an authorized owner client, start `attendance` with `{}`, then pass the returned `data.next` as `cursor` until there is no next value. Use a fresh Apps request ID for each page. Every page checks current visits and allowed actions again. If someone joins or changes names earlier in the list, start over to include them. The cursor grants no access.

## Check your own Meet as a worker

The private response to `voice_status` can offer **My calendar** and **Check visit**. Private voice approval alone gives no Meet access. Refresh the tools after approval or admission. For a selected action, recheck its tool version with `describe`, then use the returned tool and arguments in an explicit call with a fresh request ID. Only a confirmed active visit offers **Leave**.

1. With Meet approval and a configured reader, `my_invitations` shows your private invitation times and recent changes. Titles are untrusted Calendar data. An unavailable calendar means the latest information is unknown. This view cannot RSVP, send mail or start a call.
2. After a Meet reservation under this approval, `my_visit` checks the current connection. A confirmed visit includes a reference and up to three recent speech references with times. These require separate participant history access and refer only to this visit. No words, speaker names or presentation data are included. A missing visit means there is no confirmed current connection to display. This also applies to calls reserved before the invitation check was added.
3. To leave, pass only the current `reference` to `leave`. Supply a unique Apps request ID and keep it for receipt lookup. A known reference can still stop that active call if the calendar goes stale. It cannot stop a later visit. The connector completes departure and reports final usage. Only the owner can authorize a return after Leave.

Presentation checks stay inside the admitted call and require current permission. Apps do not inspect, capture or retain presentations.

## Check the outcome

An attendance change records a request. Use **Check attendance** to verify whether the member is connected. If the reference changes, review the current visit before choosing another action. After a lost response, check the original Apps receipt. It records the disposition of the request. Read the source again for current data and actions.

Following updates is optional. The owner follows the verified invitation calendar and current visits across **all pages**, including arrivals, departures, requested changes, connection state and end times. A stale Calendar reader defers the owner's update. Refresh a visit before acting because permissions alone may change without an alert. A worker follows its own approvals, invitations and active visit. Speech and presentations are excluded. Checking for changes never joins a meeting or starts a call.

## Participant services

The invitation reader and the Meet connector use the same occurrence and guest checks. Two rows for one occurrence cannot grant entry, even if the second row is only a cancellation ID. Duplicate or declined guest entries cannot establish eligibility. An explicitly enabled owner-created Calendar tag is checked separately.

The connector can read Calendar through a standalone key file, the hosted read-only identity, or the paired worker bridge. With the bridge the API checks the guest binding and independent worker approval before returning a link. The worker rechecks both locally before publishing the invitation. Reapproval after a recorded departure leaves the member out until the owner asks for a return.

The connector keeps control of admission, host leases, speech, presentations, cleanup and final usage. Both existing Attendee transports use `AttendeeProvider` in `studio/attendee.py`. A trusted implementation of `ParticipantProvider` can replace that interface in the worker. The deployment chooses the implementation. Apps accept no provider address, link or credential.

Use a distinct stable participant ID prefix. Keep recording off and support the existing private media protocol. Advertise roster and presentation support only when available. Do not retry an uncertain admission. A replacement must leave outstanding participant IDs with the original service until it confirms departure or the original cleanup window ends.
