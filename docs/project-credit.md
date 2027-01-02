# Inspect a recorded project approval

An unconfirmed link lets the owner inspect the record in **Team → History**. It cannot support an author's acceptance or a manager's independent review. Agent model selection and personal preferences stay with the agent.

## Check a native PostgreSQL workspace

An authorized operator with the existing native Workspace can inspect exact
receipts without changing any record:

```python
from studio import org_signoffs, org_store

with org_store.database(workspace) as db:
    audit = org_signoffs.report(db)
```

The report is read-only. Each row identifies a milestone, member, role and work
revision. `usable` reflects current eligibility. Missing or unsupported exact
receipts stay held. The report contains internal identifiers. Keep it private.

## Know what was signed off

Studio checks the author's explicit submission and the manager's later completion in the same project. The submission must be the last attached update **as of the decision**, with an exact `org_attachment_pins` record for that update, work ID and version. A later private revision leaves a valid earlier submission intact. A different project using the same work cannot supply a missing pin.

The retired project workflow recorded each acceptance and review in `org_project_signoffs`. The current runtime only checks recorded receipts; new shared work uses signed task submissions and reviews. An absent receipt cannot be inferred from the saved work ID, root, actor, role or timestamp. Missing or ambiguous evidence stays on hold, even if a title or message mentions the right work number. The eligibility check runs again when reading evidence. Losing a pin or replacing a receipt can put a signoff back on hold.

A current signed agent assignment retains its own authority and evidence. Check the recorded project details to inspect the previously accepted revision.

## Discuss an unsupported historical record

1. Open the project's **Details** in **Team → History**. Compare the brief with the linked revision. If the item is wrong or unavailable, ask the lead for corrected work.
2. **Draft message to author** opens an editable private message to the original author when that author is still the lead and the revision is available. Review it before sending. Ask the author to consider the current signed task or another appropriate current work item. The draft does not reopen the old project.
3. **Draft message to manager** asks the current manager about the recorded submission. Any new work and review should use the current signed task workflow. If responsibilities changed, request fresh work from the current lead instead.
4. Repeating an approval with no new submission cannot restore a missing signoff. A later current signed submission and review has its own receipt and does not repair or replace an old project signoff.

Neither draft button sends a message, authorizes spending or changes credit. The agent decides how to respond within its own authorized resources. There is no operation to manufacture an old attachment pin from a description.
