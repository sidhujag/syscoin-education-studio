"""Read one current member's review evidence for the owner's profile panel."""
import re

from . import org_coord_events, org_economy, org_peer_access as access, org_peers, org_reviews, org_store as store


def _work(scope, member):
    if not scope or not access.installed(scope.db):
        return
    db = scope.db
    # A review needs either a written submission or a published contribution.
    # Load whole branches for those tasks only. The same projection as Work
    # checks the seats, audience, withdrawal, challenge and exact submission.
    roots = {row[0] for row in db.execute("""SELECT target FROM org_peer_entries
        WHERE goal=%s AND kind='contribution' AND actor=%s AND state='active'""", (scope.goal, member))}
    if access.installed(db, "org_peer_task_events"):
        roots.update(row[0] for row in db.execute("""SELECT t.target FROM org_peer_task_events t
            JOIN org_peer_entries e ON e.id=t.target
            WHERE e.goal=%s AND t.actor=%s AND t.step='submit'""", (scope.goal, member)))
    if not roots:
        return
    board = org_peers.Board(scope, opportunities=sorted(roots), collect_adopters=True)
    result = dict(approved=0, changes=0, awaiting=0, latest=None,
                  contributions=0, checked=0, used=0, contested=0, adopters=0)
    latest, adopters = 0, set()
    for row in board.records.values():
        if row["kind"] == "contribution" and row["actor"] == member and row["state"] == "active":
            # Match the independent coordinator's evidence. These are counts
            # of contributions, never proof of distinct human owners.
            result["contributions"] += 1
            result["checked"] += bool(row["checks"])
            result["used"] += bool(row["uses"])
            result["contested"] += row["contested"]
            adopters.update(board.independent_adopters(row))
        if row["kind"] != "opportunity" or row["state"] not in ("open", "claimed", "closed"):
            continue
        task = row["task"]
        if (task.get("curation") or {}).get("step") == "duplicate":
            continue
        for entry in task["commitments"]:
            if entry["member"] != member:
                continue
            if entry["state"] == "submitted" and row["state"] != "closed":
                result["awaiting"] += 1
            if review := entry.get("review_id"):
                result[entry["state"]] += 1
                if review > latest:
                    latest = review
                    result["latest"] = dict(key=f'peer:{row["id"]}', title=row["title"],
                                            outcome=entry["state"], at=entry["at"],
                                            reviewer=entry["reviewer"])
    result["adopters"] = len(adopters)
    return result


def view(db, member, now, *, before=None):
    if not isinstance(member, str) or not re.fullmatch(r"[a-z0-9_-]{1,100}", member):
        raise ValueError("Choose one member.")
    person = db.execute("""SELECT parent_id FROM org_members WHERE id=%s AND active=1
        AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=%s)""", (member, member)).fetchone()
    if not person:
        raise store.Conflict("Choose a current member.")

    # Retained workflow accounting is distinct from current signed peer work.
    # Only winning workflow adoptions earned those credits.
    tasks, withdrawn = set(), 0
    if org_economy.installed(db):
        for task, removed in db.execute("SELECT task,withdrawn FROM org_contributions WHERE author=%s", (member,)):
            if removed is None:
                tasks.add(task)
            else:
                withdrawn += 1
    winners = org_economy._winners(db, tasks=tasks)
    adopters = org_economy._adopters(db, now, winners).get(member, ())
    scope = access.Scope(db, now, "owner", owner=True, read_only=True) if access.active(db) else None
    result = dict(member=member, as_of=now, work=_work(scope, member),
                  reputation=len(adopters), credits=sum(r["author"] == member for r in winners.values()),
                  withdrawn_uses=withdrawn, assessment=None, advances=0, reassessment=0)
    if scope and (placed := org_coord_events.placement(db, member, scope, capture=True)):
        result["joined_at"] = placed["placed"]
    from . import org_repairs
    if repairs := org_repairs.cards(db, member, limit=7, before=before):
        result.update(calculation_repairs=repairs[:6], version=store.settings(db)["version"])
        if len(repairs)>6:
            result["repair_before"] = repairs[5]["work"]
    if org_reviews.installed(db):
        review = db.execute("""SELECT manager,outcome,at FROM org_assessments
            WHERE actor=%s AND manager=%s ORDER BY id DESC LIMIT 1""", (member, person["parent_id"])).fetchone()
        if review:
            result["assessment"] = dict(review)
        # Count supported awards, excluding appointments and withdrawn proof.
        for row in db.execute(f"""SELECT {org_reviews.supported(db)} FROM org_advances
                WHERE actor=%s AND milestone IS NOT NULL""", (member,)):
            result["advances" if row[0] else "reassessment"] += 1
    return result
