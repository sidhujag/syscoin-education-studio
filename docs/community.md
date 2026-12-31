# Voluntary community projects

On **Team**, open **History** (or **Work** when it has that label), then **Community projects**. The owner can invite an existing, individually approved Google viewer there. The feature creates its first project only on the first approved invitation. Studio never sends an invitation email. A person needs their own Google sign-in, their exact address in the existing `CLOUD_VIEWERS` list and an invitation to that project. Only enroll people who already qualify for the shared viewer dashboard.

## Run a feedback project

1. Open **Start an opt-in project**. Give it a short label and a brief safe for every invited participant to read. Use **No baseline** for a new standalone project or choose a completed earlier cohort.
2. Enter one approved viewer address and confirm. Sharing a brief or owner reply requires a recent owner sign-in. Use **Invite one more viewer** to include another person in the same cohort. The scope and dates stay fixed.
3. Each invitee can join voluntarily with an optional credit name, decline or withdraw later. Only the owner and the individual see that person's posts, progress and replies. Participation grants no access to private chats, credentials, management, engineering controls or other participants’ submissions.
4. A participant can submit a proposal or ask for help, optionally citing a public source link. The link alone establishes neither authorship nor a verified public answer. An invitation supports up to 20 submissions.
5. Each question opens a shared case assigned to the current coordinator, regardless of the team’s departments. The case contains a fixed topic and follow-up instruction, not the participant’s private question or a generated answer. The owner reads the full question in **Community projects** and can write and share a reply with that person. Only the original participant can confirm a solution or ask again. A linked public support obligation requires its own verification.

The owner can remove access to an invitation even after removing a viewer from the allowlist. Removal or withdrawal clears the participant's posts, credit and progress from the project, removes private-only cases and recalculates the aggregate observations. Independent support or engineering records remain. The invitation keeps a project-specific identity digest and a final state to prevent accidental re-enrollment. A later trial requires a new invitation and consent. Removing a Google viewer blocks sign-in. Use **Remove participant** to withdraw an active participant's data from a project, or **Remove invitation** for an outstanding invitation.

## Observe the two weeks

The initial week starts when the owner creates the project. During the second week, participants can record a deliberate return to the project at least 24 hours after their first contribution. Sign-ins, page views, meetings and AI exercises earn no credit. An absent confirmation means Studio has no recorded return. Activity elsewhere remains unknown.

Reports stay inconclusive until the observation window closes, with at least five distinct contributors to that measure and no missing outcomes. The five-person floor is an eligibility check. It establishes no statistical significance. Compare similar cohorts and change one variable at a time. These are opt-in reports and observed portal actions; they cannot establish independent adoption or activity elsewhere.

| Measure | Numerator | Denominator | Missing |
|---|---|---|---|
| `return_7d` | Participants who explicitly returned in week two | Week-one participants with a proposal or question, after the follow-up window closes | Eligible participants while follow-up is still open |
| `question_resolution` | Questions the requester marked resolved | Questions with requester feedback by the end of week two | Questions awaiting feedback |
| `repeat_questions` | Questions for which the requester asked again at least once | Questions with requester feedback by the end of week two | Questions awaiting feedback |

Late replies can still help the requester. They do not change a closed measurement. Withdrawal can revise a closed observation or make it inconclusive again.

## Read two-week comparisons

Studio compares against a completed cohort. A Community project alone does not register a comparison. Register the experiment before the first contribution if measuring returns, or before the first question for either question measure. A late registration cannot support adoption.

The observation window closes after both weeks. A negative finding and its scope may remain in the review record. A favorable comparison requires independent review. A reviewed method applies to the measured cohort and reported behavior. Withdrawal in either cohort removes the finding from shared lessons.

The experiment budget is a limit for evaluating the method. It grants no spending authority. Without a declared budget, the comparison can proceed with unknown cost. For a declared budget, including zero, a favorable result waits for the owner to choose **Record final cost** in **Experiments & results** and enter the amount. Enter zero only when the complete cost is confirmed free. Leave unknown costs unreported. The reported amount is the owner's attestation. Studio does not infer it from enrollment, unrelated model calls or the budget itself.

Use one distinct aggregate billing reference per measurement. Allocate shared costs once. Do not include participant details. An amount above the limit stops the experiment. A cost receipt changes the evidence and requires fresh independent checks. It cannot change participant counts. A receipt cannot be replaced by resubmitting a different amount.

For an eligible community experiment in review, the owner action `observe` takes `id`, `revision`, `request_id`, `source_ref` and `cost_micros` (whole millionths of a US dollar). Omit all count fields. Retry a lost response with the same request ID and fields. See [Learning and standing permissions](learning-access.md).

## Learning integration

Call `studio.org_community.evidence(db, now)` with the current workspace transaction and UTC epoch seconds. The function returns no rows before participation. Use the opaque `subject` and `metric` together to replace a prior observation. An unchanged snapshot has the same `id`. A revised snapshot must replace prior credit, including when `withdrawn` increases or `value` becomes null.

Each row includes source `community`, cohort `general`, optional baseline subject, `started_at`, `ended_at`, `observed_at`, initial and follow-up boundaries, counts, status and an eligible fraction. The initial period includes its start and excludes its end. Follow-up starts at that same boundary and excludes its own end. Return progress includes `initial` and `recorded` before finalization. The aggregate contains no viewer address, credit name, free text, case number, private link or individual identifier.
