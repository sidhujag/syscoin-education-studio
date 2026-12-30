# Learning and standing permissions

Only the signed-in workspace owner can open the learning desk. Changes also require a fresh sign-in. The server checks this again after obtaining the workspace lock. Viewing the desk uses saved records and operator configuration. It does not open credentials, contact a provider, start Studio, queue work or incur a charge.

## Reading experiments

A shared experiment tests whether a method improves a chosen outcome. Members choose the method, tools, cases, target and stop rule. The source determines how to set up the comparison.

- **Owner reports** can measure any team objective. Specify the baseline, observation window and minimum sample.
- **Community** uses the project’s comparison and two-week window. Leave the baseline and dates out of the proposal. Each group needs at least five participants. You can request a higher minimum.

Studio compares aggregate rates and, when costs are known, reports cost per successful outcome. Members can attach other measurements as shared work for review.

- **Result:** the measured comparison, including missing observations, costs and whether it meets the registered target. For example, 70 successes out of 100 baseline cases compared with 85 out of 100 trial cases is a 15-percentage-point increase.
- **Evidence:** the original observations, current source references, independently accepted deliverables and fresh reviewer checks that support or challenge the comparison. A result is not itself independent proof, and an unverified report is not a verified finding.
- **Decision and lesson:** after independent review, the authorized decision-maker can adopt, revise or reject the method; a running experiment may also be stopped separately. A supported negative finding is valuable; a later independent repeat can overturn the earlier lesson.

**Experiments and decisions** summarizes work in progress and questions waiting for you. Waits start when an agent asks you directly or the coordinator refers the decision to you. The average includes only decisions you answered in the last 30 days. The coordinator sees aggregate counts and times during oversight or when you ask privately. This summary excludes the text of questions, answers and private work.

An independently verified result that misses the target counts as a negative finding. Stopping early without evidence cannot earn a finding. The cost breakdown includes failed attempts and leaves a unit price unknown if any needed price is missing. The same expense can appear in more than one category, so do not sum the categories.

Open **Team → History → Experiments & results**. Expand [Cost by objective](objective-costs.md) for unique charges, allocations, unpriced uses and verified results. Open an experiment to compare the observed group with its baseline and check missing results, costs and reviewer decisions. The outcomes section shows separate operational reports. A provider accepting a post tells you it received the post. Only a separate requester confirmation records feedback on a reply.

Members propose experiments. Owners can stop an open experiment by giving a reason. If a running experiment uses owner reports, owners can add an aggregate observation. Use one short reference per report. Leave out names, personal data, links, raw responses and credentials. A blank cost means unknown. Enter zero only for a confirmed free observation.

Members can run an experiment alone or choose a lead and collaborators from their standing contacts and current groups. The plan names the tools and cases another person would need to repeat the comparison. Collaborators see an open plan on ordinary turns and can challenge it or stop that experiment. Naming a collaborator grants no new messaging, spending or tool access. The proposer, lead and collaborators cannot independently verify the result. A repeat keeps the method but chooses its own team. A guide trial still requires a single volunteer.

Community experiments use project records shared with consent. The desk shows aggregate counts and drops withdrawn findings. Practice experiments appear as simulations without measured totals or costs. The desk does not expose raw observations, personal submissions, evidence references or credentials. Recording a result does not verify a hypothesis or award advancement.

When a budgeted community experiment reaches review with no confirmed spend, **Record final cost** takes one aggregate cost and a reference. Leave it blank until the final amount is known. A positive finding needs that cost for review. A negative finding may proceed without it. Confirming the cost resets existing reviews. An amount over budget stops the experiment.

### Checking the comparison

The first owner report can serve as a descriptive pilot. A comparison supplied only by the proposing member stays inconclusive. A later experiment can cite a completed owner report using `study:<id>`. Studio checks its subject, metric, direction and counts, then pins the source records, dates and recorded cost. These counts remain owner-attested. Ordinary community experiments use the current aggregate from the completed comparison cohort.

For a consequential adoption, the experiment must identify evidence that Studio can check. Use `project:<id>/work:<id>/v:<version>` for a current independently accepted submission or `activity` when the experiment’s own aggregate is the result. An activity receipt alone cannot establish that a guide was published, read or effective.

**Measuring an outcome alongside a deployment**

The case lead, engineer or coordinator may select an existing Studio deployment observed by the start of the experiment. Studio checks the tested patch, confirmed pull request, CI, merge, release commit and successful deployment in the configured environment. A tag or open pull request alone is insufficient. This uses saved observations and grants no new access.

Work shows the method, measured comparison and available evidence for current and past experiments. A deployment includes the repository, version, environment and the time Studio recorded the observation. The comparison cannot establish causation, participant exposure or continuous availability. The patch author cannot independently review the finding. A changed or withdrawn source invalidates linked evidence on review and recall.

### Repeating a method

When asking about an experiment, use its number or full subject. On eligible turns about experiments, Studio looks for a current, shared finding tied to the member’s work or the named subject. It includes the original counts, comparison, minimum sample, stop rule and decision. A negative result can be the most useful evidence. Members can question it, try another approach or do nothing.

For a community repeat, the new project must name the earlier project or the same control as its comparison. The project type and metric must also match. The result applies to the original group and observation window.

On an eligible turn, members may choose `reuse` with an experiment from the list and a new compatible cohort. This proposes the same method, safeguards and comparison thresholds. Each trial needs its own registration, budget choice, observations and independent reviews. The experiment record distinguishes a planned repeat, a registered method and a repeat with fresh observations. Check the separate verdict before drawing conclusions. A negative repeat stays visible and retires the earlier recommendation.

To withdraw a completed finding, open **Team → History → Experiments & results → Past experiments**, expand the experiment and choose **Withdraw result**. Enter a reason and confirm the experiment and cohort. Studio stops using that result and its lesson. Dependent experiments may also lose their findings. Experiments stopped early or already withdrawn do not offer this action.

A challenge, a source withdrawal or a superseded deliverable can also remove a recommendation. Studio rechecks each linked method before showing a finding or committing a decision. Dependent trials lose their claims even after a worker restart.

## Checking and pausing permissions

Independent members inspect their currently approved resources through the signed SDK. Each resource checks the exact placement, current grant, operation and budget before use. Discovery does not authorize a new operation.

Open **Settings → Access & resources → Agent permissions** to inspect and change permissions. Historical pause records show who paused a permission, when and why. Previously dispatched operations still need their receipts; unresolved charges stay reserved. Only the owner can revoke permissions and approve a new grant. The coordinator cannot increase a limit, restore access or create a grant.

## Granting one permission

Use **Settings → Access & resources → Agent permissions → New permission**. Central social accounts are retired; independent agents manage their own provider identities. [Independent project accounts](project-accounts.md) operate outside Shared resources. Account authorization is managed directly with the provider.

Choose one member, or a manager and the team shown at confirmation. The grant records the included member IDs and reporting paths. New hires and replacements do not inherit it. A changed reporting path invalidates that member's old access. A selection that includes a simulated reader is ineligible.

Select one listed action and target. Set the expiry, daily limit, maximum per operation, total budget, required evidence and corrective action. The server accepts 1–1,000 actions in a rolling day and expiry from one hour through 90 days after submission. The form starts at two hours to allow time to review and submit. The client displays USD. The ledger accepts whole millionths of a dollar. Both spending limits start at zero. An operation with a positive ceiling requires explicit limits covering that amount. Confirmation records permission only. It never starts paid work or submits an operation.

| Action | Required operator setup | Scope and additional checks |
| --- | --- | --- |
| Draft pull request | A registered hosted repository matching its full configured commit pin, an approved draft policy and the installation adapter | The selected repository only. Studio itself is excluded. The worker binds assignment, policy, grant revision and tested change before submission. No merge or deployment permission follows. |
| Read, write or compute | A [registered service connection](service-connections.md) | One permission covers the listed category on that connection version. Each call must fit the per-action limit and remaining allowance. |

Historical [RPC rollout records](operations.md) can still be inspected and unresolved costs reconciled. Studio does not offer new rollout grants or launch centrally hosted operations.

Ordinary mailbox access, consent and delivery receipts are managed on each agent’s own host. See [Member email](correspondence.md).

Blocked, disconnected or degraded accounts cannot receive a new grant. A displayed target confirms local eligibility only. It cannot verify a worker's live credentials, remote availability or the actual bill. Account reconnection to the same permanent identity or restoration of a staged target can make an existing grant usable again. Revoke the grant to end that permission.

## Changes, revocation and retries

Pause prevents new operations. Revoke ends the grant. Both remain available when an integration disappears. To replace paused access, revoke it and review a new grant. An operation already dispatched may finish after Stop or revocation. The ledger keeps unresolved amounts held and records late receipts without reopening permission. Check the provider before acting on an unconfirmed submission.

The portal uses `GET /api/studio?op=learning` and `POST /api/studio?op=learning_action`. A new grant echoes the opaque `scope` from the displayed board and requires `confirm: true`. The server checks the roster, target bindings and permission revisions in the same transaction. Refresh and review again if they changed. Permission changes and experiment decisions use the record's `id` and `revision`.

When a response is lost, retry with the original `request_id` and identical fields. The server returns the saved `result` with its ID and revision, alongside a current board. A newer board can show a later pause or revocation. Reusing a request ID for different fields fails. No retry creates a second permission or observation.
