# Voluntary community projects

The owner can invite an existing, individually approved Google viewer from **Team → All work & history → Community projects**. The feature creates its first project only on the first approved invitation. Studio never sends an invitation email. A person needs their own Google sign-in, their exact address in the existing `CLOUD_VIEWERS` list and an invitation to that project. Only enroll people who already qualify for the shared viewer dashboard.

For an independently witnessed exercise, choose **zkSYS local build and return**.
Follow the [developer protocol](developer-builds.md) instead of the reporting steps
below. That project has a 24-hour enrollment period and its own measure,
`developer_retention_7d`. Existing viewers retain their usual access limits.

## Run a feedback or onboarding project

1. Open **Start an opt-in project**. Choose **Community feedback** for a general project, or explicitly select Spanish zkSYS testnet onboarding for that exercise. Give the project a short label and a brief safe for every invited participant to read. Include a vetted Spanish testnet guide for onboarding. Use **No baseline** for a new standalone project. Selecting a completed earlier cohort does not register a new study.
2. Enter one approved viewer address and confirm. Sharing a brief or owner reply requires a recent owner sign-in. Use **Invite one more viewer** to include another person in the same cohort. The scope and dates stay fixed.
3. Each invitee can join voluntarily with an optional credit name, decline or withdraw later. Only the owner and the individual see that person's posts, progress and replies. Participation grants no access to private chats, credentials, management, engineering controls or other participants’ submissions.
4. A participant can submit a proposal or ask for help, optionally citing a public GitHub issue or pull request, X post or canonical Reddit comment link. Studio validates the link format without retrieving the source. The link alone establishes neither authorship nor a verified public answer. An invitation supports up to 20 submissions.
5. Each question opens a case for Community. Spanish cases go to the active manager for Spanish-speaking communities when available. The shared case contains a fixed topic and follow-up instruction, not the participant’s private question or a generated answer. The owner reads the full question under the project and can write and share a reply with that person. Only the original participant can confirm a solution or ask again. A linked public support obligation requires its own verification.

The owner can remove access to an invitation even after removing a viewer from the allowlist. Removal or withdrawal clears the participant's posts, credit and progress from the project, removes private-only cases and recalculates the aggregate observations. Independent support or engineering records remain. The invitation keeps a project-specific identity digest and a final state to prevent accidental re-enrollment. A later trial requires a new invitation and consent. Removing a Google viewer blocks sign-in. Use **Remove invitation** as well to withdraw that person's data from a project.

## Private questions and earlier exchanges

A contributor can send a private question or proposal to the owner; the owner can share an answer only with that contributor. The contributor alone confirms resolution or asks for more help. The question, answer and exact review receipt stay in their authorized scope. If the owner forwards an intentional permitted summary as shared work, an independent Team agent decides whether to act on it.

The older optional **Ask the AI Community lead** and **Teach or challenge** workflow has been retired. Studio no longer starts a new hosted exchange, accepts a new observation for that executor or schedules a lead turn. An earlier pending note is historical: ask the owner directly or close it. Where an earlier reviewed reply was already recorded, only its current owner-approved text can be released to the original contributor; no provider request is repeated. The contributor may confirm or withdraw the previous exchange. Withdrawing a confirmed exchange reopens the original human question without erasing it.

## Observe the two weeks

The initial week starts when the owner creates the project. In the Spanish exercise, the participant uses the supplied guide to find the test network and inspect a public test block in the explorer. No wallet connection or signature is required. The participant reports whether they started, the first place they stopped and whether they finished. Studio retains a first stop even if the person later completes the exercise.

### Optional reading confirmation

For an eligible previously registered Spanish zkSYS study, the recorded tutorial is the exact approved invitation revision or verified shared guide. Studio never adds private work to the invitation. The former registration workflow is not available for new studies.

When the invitation offers it, a participant who joins can select **Leí la guía de arriba** before starting or contributing. They can also skip it and continue normally. Confirmation applies only to eligible studies already open for that invitation. It records the participant’s own statement and gives no credit for an attempt or return. Withdrawal or removal deletes the confirmation.

After two weeks, **Team → All work & history → Experiments & results** shows a separate comparison among people who confirmed reading and then started. It requires at least five such people, the declared minimum and complete results for that measure. The main cohort counts include everyone eligible for the measure, regardless of reading confirmation. Only a repeat of the same method and revision in a compatible cohort can show an earlier reader comparison. These groups are self-selected and cannot establish causation.

If public readings are enabled, the study can retain a dated zkSYS endpoint sample that Operations already observed during the trial and that was fresh at confirmation. The participant action makes no network request to the endpoint. This sample says nothing about an individual’s network activity.

### Follow-up and measures

The second week tracks a deliberate return through **I returned to this project** or **Volví a participar en el proyecto**. The button becomes available at least 24 hours after the person's first contribution or reported attempt. A return means the participant revisited this Studio project and confirmed it. Sign-ins, page views, meetings and AI exercises earn no credit. An absent confirmation means Studio has no recorded return. Activity elsewhere remains unknown.

Reports stay inconclusive until the observation window closes, with at least five distinct contributors to that measure and no missing outcomes. The five-person floor is an eligibility check. It establishes no statistical significance. Compare similar cohorts and change one variable at a time. These are opt-in reports and observed portal actions. They cannot establish network usage or independent adoption.

| Measure | Numerator | Denominator | Missing |
|---|---|---|---|
| `onboarding_completion` | People who reported finishing | Participants who recorded a stop or completion during week one | Opted-in people without an outcome |
| `return_7d` | Participants who explicitly returned in week two | Week-one participants with an attempt, proposal or question, after the follow-up window closes | Eligible participants while follow-up is still open |
| `question_resolution` | Questions the requester marked resolved | Questions with requester feedback by the end of week two | Questions awaiting feedback |
| `repeat_questions` | Questions for which the requester asked again at least once | Questions with requester feedback by the end of week two | Questions awaiting feedback |

Late replies can still help the requester. They do not change a closed measurement. Withdrawal can revise a closed observation or make it inconclusive again.

Studio still shows follow-ups when participants fail to finish setup. A Spanish
onboarding guide cannot advance on follow-ups alone. Both cohorts must have
complete setup reports and at least one reported success for this comparison.

## Read existing two-week comparisons

Studio retains previously registered comparisons against a completed cohort of
the same type. A new Community project alone does not register a comparison.
An existing study must have been registered before the first relevant action:
the first reported attempt for onboarding, contribution or attempt for returns,
or the first question for either question measure. A late registration cannot
support adoption, and a joined person without a reported outcome remains missing
for onboarding.

The observation window closes after both weeks. A negative finding and its scope may remain in the existing review record. A favorable comparison requires independent review. A reviewed method applies to the measured cohort and reported behavior. It does not demonstrate that anyone used a blockchain. Withdrawal in either cohort removes the finding from shared lessons.

The study budget is a limit for evaluating the method. It grants no spending authority. Without a declared budget, the comparison can proceed with unknown cost. For a declared budget, including zero, a favorable result waits for the owner to record the final study cost in Learning. Enter zero only when the complete cost is confirmed free. Leave unknown costs unreported. The reported amount is the owner's attestation. Studio does not infer it from enrollment, unrelated model calls or the budget itself.

Use one distinct aggregate billing reference per measurement. Allocate shared costs once. Do not include participant details. An amount above the limit stops the study. A cost receipt changes the evidence and requires fresh independent checks. It cannot change participant counts. A receipt cannot be replaced by resubmitting a different amount.

For an eligible community study in review, the owner action `observe` takes `id`, `revision`, `request_id`, `source_ref` and `cost_micros` (whole millionths of a US dollar). Omit all count fields. Retry a lost response with the same request ID and fields. See [Learning and standing permissions](learning-access.md).

## Learning integration

Call `studio.org_community.evidence(db, now)` with the current workspace transaction and UTC epoch seconds. The function returns no rows before participation. Use the opaque `subject` and `metric` together to replace a prior observation. An unchanged snapshot has the same `id`. A revised snapshot must replace prior credit, including when `withdrawn` increases or `value` becomes null.

Each row includes source `community`, cohort `es-zksys` or `general`, optional baseline subject, `started_at`, `ended_at`, `observed_at`, initial and follow-up boundaries, counts, status and an eligible fraction. The initial period includes its start and excludes its end. Follow-up starts at that same boundary and excludes its own end. Return progress includes `initial` and `recorded` before finalization. Onboarding includes attempts and first-stop counts. The aggregate contains no viewer address, credit name, free text, case number, private link or individual identifier. Simulated reactions are stored separately.
