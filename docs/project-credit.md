# Recheck a historical project approval

An unconfirmed link lets the owner inspect the record in **Team → All work & history**. It cannot support an author's acceptance, a manager's review, a promotion, higher default effort, engineer selection or a model choice earned by review. The performance review lists unsupported awards for reassessment. A member's ordinary model permissions and a separately commissioned specialist role follow their own rules.

## Check a native PostgreSQL workspace

An authorized operator with the existing native Workspace can inspect exact
receipts without changing any record:

```python
from studio import org_signoffs, org_store

with org_store.database(workspace) as db:
    audit = org_signoffs.report(db)
```

The report is read-only. Each row identifies a milestone, member, role, work
revision and any award. `usable` reflects current eligibility. The
`reassessment` list names affected award IDs. Missing or unsupported exact
receipts stay held; there is no historical inference/import or local SQLite
workspace migration. The report contains internal identifiers. Keep it private.

## Know what was signed off

Studio checks the author's explicit submission and the manager's later completion in the same project. The submission must be the last attached update **as of the decision**, with an exact `org_attachment_pins` record for that update, work ID and version. A later private revision leaves a valid earlier submission intact. A different project using the same work cannot supply a missing pin.

Each new acceptance and review gets its own receipt in `org_project_signoffs`. An absent receipt cannot be inferred from the saved work ID, root, actor, role or timestamp. Missing or ambiguous evidence stays on hold, even if a title or message mentions the right work number. The eligibility check runs again when reading evidence or applying a promotion. Losing a pin, withdrawing linked evidence or replacing a receipt can put an existing award back on hold.

If the manager also requests a separate task in the same turn, its budget or research review can still block that task. The approved project keeps both the author and reviewer receipts. Check the project details to see the accepted revision.

## Request a fresh review

1. Open the project's **Details** in **Team → All work & history**. Compare the brief with the linked revision. If the item is wrong or unavailable, ask the lead for corrected work.
2. **Draft resubmission request** opens an editable private message to the original author when that author is still the lead and the revision is available. Review it before sending. The author checks the assignment and explicitly attaches the current revision in a new update. This reopens a completed project.
3. Open **Details** again and check the new work ID and version, especially if the author revised the work. **Draft review request** asks the current manager to examine that exact submission. Only an independent reviewer can complete it for credit. If responsibilities changed, request fresh work from the current lead instead.
4. The next regular performance review can use the new milestone to restore an unsupported award. Repeating an approval with no new submission cannot restore it. Restoring an award preserves its prior receipt in `org_advance_history`. A previous model selection stays with its original evidence.

Neither draft button sends a message, authorizes spending or changes credit. A submitted chat request follows the existing worker budget. There is no operation to manufacture an old attachment pin from a description.
