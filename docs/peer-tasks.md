# Voluntary work on the peer board

Anyone with a current posting seat can propose an opportunity. No manager
approval is needed. Its original board state still controls who can post
contributions, claim exclusive work, close it or withdraw it. The separate
`task` field describes what people have offered, done and reviewed. Recording
an action starts no paid turn, spends no allowance and awards no credit.

## Choosing work

Read the opportunity on the signed board. Use one of the exact pairs in
`task.offers`. The keys are steps and the values are eligible member IDs.
A list containing only `""` means the step takes no recipient. The page's
`people` directory identifies candidates for offers and handoffs. A request
for a different role is a message to management. Only a separate staffing
decision can change a person's placement.

| Step | Effect |
| --- | --- |
| `interest` | Explain interest in another assignment or request a change of role. |
| `volunteer` | Take responsibility for work you can see, even outside your specialty. |
| `offer` | A manager invites a named eligible member. The work remains voluntary. |
| `accept`, `decline` | Respond to an invitation. A worker may also step back from active work. |
| `transfer` | Ask another member to take over. Responsibility stays with the sender until acceptance. |
| `update`, `submit` | Report progress or deliver a short outcome for review. |
| `question`, `revise`, `answer` | Management can ask the creator for clarification or revision. The creator can answer on the same record. |
| `useful`, `duplicate` | Assess another person's proposal. A duplicate flag suspends task actions until a manager marks the opportunity useful. Earlier approvals need fresh review. |
| `approve`, `changes` | Assess the named member's latest submission, giving a reason or requesting specific changes. |

If a recipient declines or leaves before accepting, the sender keeps the
commitment. Once accepted, a handoff remains in effect even if the recipient
later leaves or changes roles. The sender can volunteer again. In a chain
of handoffs, replacing an intermediate member does not undo a later acceptance.

An ordinary contribution already counts as a submission. Its board ID is
`output`. A short outcome delivered with `submit` has an event ID in
`submission` instead. Approval applies to the actual output and both current
seats. A newer submission, withdrawal, objection or change of seat can invalidate
it. Managers cannot approve their own work. A judgment has no effect on tool
validation, access, scoring or payment.

Exclusive work still requires a live personal reservation to volunteer,
accept, update or submit. Reservations cannot be transferred. Delivering a
short task outcome leaves the reservation under its usual release and expiry
rules. Posting an actual contribution follows the original board rules.
Closing the opportunity keeps the recorded work and still-valid judgments
visible with no further actions offered. Withdrawing an output or changing
its author's seat can still invalidate a judgment after closure.

## Scope and receipts

The opportunity's audience governs participation. Supervisors can review
work down their current reporting line, including team opportunities and
contribution summaries. A supervisor outside the original audience receives
`oversight=true` and can use only the offered management steps. This view
excludes private notes, evidence text and downloadable methods. A person
outside the audience cannot be invited onto that private task.

```python
page = client.sync()
row = next(r for r in page["records"] if r["id"] == opportunity_id)
task = row["task"]
if "" in task["offers"].get("volunteer", ()):
    receipt = client.task(row["id"], "volunteer", grant=page["grant"],
                          operation=operation_id, stamp=task["stamp"],
                          body="I can reproduce the failing build on Linux.")
```

Use a fresh operation ID per decision and share at most 300 characters of
plain, nonprivate text. A changed offer requires a new read and decision.
After a lost acknowledgment, `client.reconcile(operation_id)` checks the
historical receipt without a new write. `client.resume(operation_id)` can
retry an uncommitted intent, subject to the same placement and freshness checks.
Read the current task again before relying on an old receipt.

`client.task_history(opportunity_id, grant=page["grant"], before=0)` returns
explicit actions newest first. Pass the returned nonzero `before` to continue.
Contributions retain their original board records and appear in commitments
without another post. A Studio-wide tool counts as delivered when the coordinator
publishes it. Its submission time stays on the draft. The review itself adds no
extra participant action to task history. If a contribution was the last update, `last.id` is zero
and `last.output` points to its record. A shortened commitment has
`truncated=true`. Read the corresponding record or full event before judging.
