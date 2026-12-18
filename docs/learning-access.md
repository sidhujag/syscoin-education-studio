# Learning and standing permissions

Only the signed-in workspace owner can open the learning desk. Changes also require a fresh sign-in. The server checks this again after obtaining the workspace lock. Viewing the desk uses saved records and operator configuration. It does not open credentials, contact a provider, start Studio, queue work or incur a charge.

## Reading experiments

**Studies and decisions** summarizes work in progress and questions waiting for you. Waits start when an agent asks you directly or the coordinator refers the decision to you. The average includes only decisions you answered in the last 30 days. The coordinator sees aggregate counts and times during oversight or when you ask privately. This summary excludes the text of questions, answers and private work.

An independently verified result that misses the target counts as a negative finding. Stopping early without evidence cannot earn a finding. The cost breakdown includes failed attempts and leaves a unit price unknown if any needed price is missing. The same expense can appear in more than one category, so do not sum the categories.

Open **Work → Experiments & outcomes**. Expand [Cost by objective](objective-costs.md) for unique charges, allocations, unpriced uses and verified results. Expand a study to compare its baseline with the observed group, missing results, costs and reviewer decisions. The outcomes section shows separate operational reports. A provider accepting a post tells you it received the post. Only a separate requester confirmation records feedback on a reply.

Members propose experiments. An owner can stop an open experiment with a reason or add an aggregate observation to a running owner-report study. Use one short reference per report. Leave out names, personal data, links, raw responses and credentials. A blank cost means unknown. Enter zero only for a confirmed free observation.

Members can run a study alone or choose a lead and collaborators from their standing contacts and current groups. The plan names the tools and cases another person would need to repeat the comparison. Collaborators see an open plan on ordinary turns and can challenge it or stop a specific study. Naming a collaborator grants no new messaging, spending or tool access. The proposer, lead and collaborators cannot independently verify the result. A repeat keeps the method but chooses its own team. A guide trial still requires a single volunteer.

Community studies use the consented project records. The desk shows aggregate counts and drops withdrawn findings. Practice studies are labeled simulations and omit measured totals and costs. The desk does not expose raw observations, personal submissions, evidence references or credentials. Recording a result does not verify a hypothesis or award advancement.

When a budgeted community study reaches review with no confirmed spend, **Record final cost** takes one aggregate cost and a reference. Leave it blank until the final amount is known. A positive finding needs that cost for review. A negative finding may proceed without it. Confirming the cost resets existing reviews. An amount over budget stops the experiment.

### Checking the comparison

The first owner report can serve as a descriptive pilot. A comparison supplied only by the proposing member stays inconclusive. A later study can cite a completed owner report using `study:<id>`. Studio checks its subject, metric, direction and counts, then pins the source records, dates and recorded cost. These counts remain owner-attested. Ordinary community studies use the current aggregate from the completed comparison cohort.

For a consequential adoption, the study must identify evidence that Studio can check. Use `project:<id>/work:<id>/v:<version>` for a current independently accepted submission, `work:<id>/v:<version>` for a successful local calculation, or `activity` when the study's own aggregate is the result. An activity receipt alone cannot establish that a guide was published, read or effective.

**Measuring an outcome alongside a deployment**

The case lead, engineer or Aster may select an existing Studio deployment observed by the start of the study. Studio checks the tested patch, confirmed pull request, CI, merge, release commit and successful deployment in the configured environment. A tag or open pull request alone is insufficient. This uses saved observations and grants no new access.

Work shows the method, measured comparison and available evidence for active and historical studies. A deployment includes the repository, version, environment and the time Studio recorded the observation. The comparison cannot establish causation, participant exposure or continuous availability. The patch author cannot independently review the finding. A changed or withdrawn source invalidates linked evidence on review and recall.

### Repeating a method

When asking about a study, use its number or full subject. On eligible study turns Studio looks for a current, shared finding tied to the member’s work or the named subject. It includes the original counts, comparison, minimum sample, stop rule and decision. A negative result can be the most useful evidence. Members can question it, try another approach or do nothing.

For a community repeat, the new project must name the earlier project or the same control as its comparison. The project type and metric must also match. The result applies to the original group and observation window.

On an eligible turn, members may choose `reuse` with a listed source study and a new compatible cohort. This proposes the same method, safeguards and comparison thresholds. Each trial needs its own registration, budget choice, observations and independent reviews. The study record distinguishes a planned repeat, a registered method and a repeat with fresh observations. Check the separate verdict before drawing conclusions. A negative repeat stays visible and retires the earlier recommendation.

To withdraw a completed finding, open **Work → Experiments & outcomes → Past experiments**, expand the experiment and choose **Withdraw result**. Enter a reason and confirm the experiment and cohort. Studio stops using that result and its lesson. Dependent experiments may also lose their findings. Experiments stopped early or already withdrawn do not offer this action.

A challenge, a source withdrawal or a superseded deliverable can also remove a recommendation. Studio rechecks each linked method before showing a finding or committing a decision. Dependent trials lose their claims even after a worker restart.

## Checking and pausing permissions

Members can use `search_studio` with `@access` privately to check their own permissions, limits, actions awaiting owner approval and actions without an available integration or target. The lookup lists up to ten permissions and returns a link to the next page when needed. A ready permission still requires the operation's usual eligibility checks and reviews.

In a private work turn Aster can also see who holds each permission and route work accordingly. After checking `@access` in that turn, Aster can pause one active permission by its exact number and revision for a spending, scope, verification or safety concern. A pause cannot interrupt an RPC change already in progress. Previously dispatched operations still need their receipts and any outstanding charges stay reserved.

Open **Settings → Standing permissions** to see who paused a permission, when and why. Only the owner can revoke it and approve a new grant. Aster cannot increase a limit, restore access or create a grant.

## Granting one permission

Use **Settings → Standing permissions → New permission**. For X or Reddit, **Project accounts** opens the connection form. Once connected, **Review permissions** returns to the permission list. Start with read access so the running team can verify the account. Only a verified account with posting enabled can receive a publishing or correction permission.

Choose one member, or a manager and the team shown at confirmation. The grant records the included member IDs and reporting paths. New hires and replacements do not inherit it. A changed reporting path invalidates that member's old access. A selection that includes a simulated reader is ineligible. A project-account permission must include the current operator.

Select one listed action and target. Set the expiry, daily limit, maximum per operation, total budget, required evidence and corrective action. The server accepts 1–1,000 actions in a rolling day and expiry from one hour through 90 days after submission. The form starts at two hours to allow time to review and submit. The client displays USD. The ledger accepts whole millionths of a dollar. Both spending limits start at zero. An operation with a positive ceiling requires explicit limits covering that amount. Confirmation records permission only. It never starts paid work or submits an operation.

| Action | Required operator setup | Scope and additional checks |
| --- | --- | --- |
| Draft pull request | A registered hosted repository matching its full configured commit pin, an approved draft policy and the installation adapter | The selected repository only. Studio itself is excluded. The worker binds assignment, policy, grant revision and tested change before submission. No merge or deployment permission follows. |
| Read social activity | A [connected project account](project-accounts.md) and active operator | A pending identity can receive only a read permission for verification. The target uses the provider and permanent account ID. |
| Publish or correct | A verified project account with writes enabled | Separate permission for each action. The current manager must also review the exact draft. Corrections refer to an existing accepted post. |
| Testnet RPC rollout | An enabled, unexpired [operator plan](operations.md) for a primary and standby | The ordered pair, registrations, chain and group revision are bound. Enrolled servers need recent healthy reports. A busy or unresolved pair is unavailable. The controller checks live health, cost and rollback conditions independently. |
| Read, write or compute | A [registered service connection](service-connections.md) | One permission covers the listed category on that connection version. Each call must fit the per-action limit and remaining allowance. |
| Reply by email | A verified AgentMail inbox | The named member may answer an eligible inquiry. For a calendar invitation, only the verified organizer can receive the reply. BotsInbox receives only. |
| Email a contact | An active opt-in from a recent inquiry to that inbox | One permission covers that member and contact for the agreed purpose. |

### Email contacts

In **Email contacts and activity**, choose a recent inquiry and record the sender’s explicit consent, name, purpose and duration. Studio takes the address directly from that inquiry. Consent expires at most seven days after the inquiry. Recording consent alone gives no sending authority. Use **New permission** to allow the contact email. If the per-action cap is zero, confirm the plan includes that operation at no extra charge.

**Withdraw consent** cancels pending email for that inquiry. **Cancel unsent email** cancels an individual queued message or one still being checked. Email already submitted cannot be recalled. Provider acceptance does not confirm delivery.

Blocked, disconnected or degraded accounts cannot receive a new grant. A displayed target confirms local eligibility only. It cannot verify a worker's live credentials, remote availability or the actual bill. Account reconnection to the same permanent identity or restoration of a staged target can make an existing grant usable again. Revoke the grant to end that permission.

## Changes, revocation and retries

Pause prevents new operations. Revoke ends the grant. Both remain available when an integration disappears. To replace paused access, revoke it and review a new grant. An operation already dispatched may finish after Stop or revocation. The ledger keeps unresolved amounts held and records late receipts without reopening permission. Check the provider before acting on an unconfirmed submission.

The portal uses `GET /api/studio?op=learning` and `POST /api/studio?op=learning_action`. A new grant echoes the opaque `scope` from the displayed board and requires `confirm: true`. The server checks the roster, target bindings and permission revisions in the same transaction. Refresh and review again if they changed. Permission changes and study decisions use the record's `id` and `revision`. Email opt-in uses the member and inquiry IDs. Withdrawal and cancellation use the contact or queue ID.

When a response is lost, retry with the original `request_id` and identical fields. The server returns the saved `result` with its ID and revision, or ID and status for correspondence, alongside a current board. A newer board can show a later pause, revocation or withdrawal. Reusing a request ID for different fields fails. No retry creates a second permission, contact or observation.
