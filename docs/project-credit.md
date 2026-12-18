# Recheck a historical project approval

An unconfirmed link lets the owner inspect the record in **Work**. It cannot support an author's acceptance, a manager's review, a promotion, higher default effort, engineer selection or a model choice earned by review. The performance review lists unsupported awards for reassessment. A member's ordinary model permissions and a separately commissioned specialist role follow their own rules.

## Check a workspace before upgrading

For a **local SQLite** workspace, stop the writers first. Take a consistent backup before opening it in the new build. From the repository root, set the path to an existing file.

```sh
WORKSPACE=/path/to/organization.sqlite
sqlite3 "$WORKSPACE" ".backup 'before-signoffs.sqlite'"
python -B -m studio.org_signoffs "$WORKSPACE" --dry-run > signoffs-before.json
python -B -m studio.org_signoffs "$WORKSPACE" --apply > signoffs-after.json
python -B -m studio.org_signoffs "$WORKSPACE" --apply
```

The preview opens the file read-only. Each row identifies a milestone, member, role, work revision and any award. `usable` reflects eligibility at the time of the read. `would_bind` and `would_hold` predict the upgrade. The `reassessment` list names the affected award IDs. A second apply reports `added: 0`. The report contains internal identifiers. Keep it private.

Opening a local workspace with `org_store.init` also runs the migration. Hosted workspaces use Studio's workspace transaction, including on **Start**. A read of an older image without receipts withholds project credit until migration. To preview a hosted image, an authorized operator with the existing workspace object can use the functions below. The PostgreSQL workspace stays inside the service.

```python
from studio import org_signoffs, org_store
import time

with org_store.database(workspace) as db:
    preview = org_signoffs.report(db)

# After reviewing the preview and taking a workspace backup
with org_store.database(workspace, write=True) as db:
    added = org_signoffs.upgrade(db, int(time.time()))
    audit = org_signoffs.report(db)
```

The upgrade adds an audit table and, when importing older awards, an index. It leaves projects, historical messages, work, submission pins, milestones and promotions in place. If it is interrupted, retry the same command. To roll back an offline rehearsal, keep all writers stopped, restore the backup to a fresh path and verify it before reopening.

```sh
sqlite3 restored.sqlite ".restore 'before-signoffs.sqlite'"
sqlite3 restored.sqlite "PRAGMA integrity_check"
```

Use the matching snapshot for hosted rollback. Older workers can still count unsupported awards. Keep them stopped until the evidence checks are in place. A backup predating later work will also predate those later changes.

## Know what was signed off

Studio checks the author's explicit submission and the manager's later completion in the same project. The submission must be the last attached update **as of the decision**, with an exact `org_attachment_pins` record for that update, work ID and version. A later private revision leaves a valid earlier submission intact. A different project using the same work cannot supply a missing pin.

Each new acceptance and review gets its own receipt in `org_project_signoffs`. Older receipts can be imported only when the saved work ID, root, actor, role and timestamp identify one independent signoff and its pinned submission. Missing or ambiguous evidence stays on hold, even if a title or message mentions the right work number. The eligibility check runs again when reading evidence or applying a promotion. Losing a pin, withdrawing linked evidence or replacing a receipt can put an existing award back on hold.

If the manager also requests a separate task in the same turn, its budget or research review can still block that task. The approved project keeps both the author and reviewer receipts. Check the project details to see the accepted revision.

## Request a fresh review

1. Open the project's **Details** in **Work**. Compare the brief with the linked revision. If the item is wrong or unavailable, ask the lead for corrected work.
2. **Draft resubmission request** opens an editable private message to the original author when that author is still the lead and the revision is available. Review it before sending. The author checks the assignment and explicitly attaches the current revision in a new update. This reopens a completed project.
3. Open **Details** again and check the new work ID and version, especially if the author revised the work. **Draft review request** asks the current manager to examine that exact submission. Only an independent reviewer can complete it for credit. If responsibilities changed, request fresh work from the current lead instead.
4. The next regular performance review can use the new milestone to restore an unsupported award. Repeating an approval with no new submission cannot restore it. Restoring an award preserves its prior receipt in `org_advance_history`. A previous model selection stays with its original evidence.

Neither draft button sends a message, authorizes spending or changes credit. A submitted chat request follows the existing worker budget. There is no operation to manufacture an old attachment pin from a description.
