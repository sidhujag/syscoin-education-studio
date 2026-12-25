"""Read-only historical study review eligibility and current adoption lineage.

Learning owns explicit study actions; independent agents choose their own work.
The retained reader resolves historical invited reviewers and never schedules,
installs or dispatches a central turn.
"""
from . import org_developers as developers, org_learning as studies, org_roster, org_store as store


def _active(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_study_offers'").fetchone()
                and store.settings(db)["enabled"])


def _people(db):
    return {r["id"]:r["sector"] for r in db.execute("""SELECT id,sector FROM org_members
        WHERE active AND id NOT IN (SELECT member_id FROM org_reading) ORDER BY id""")}


def _candidates(db, card, people):
    excluded={card["lead_id"],card["proposer_id"],card.get("guide_author"),card.get("deployment_author"),
              *card["collaborators"]}
    if card["metric"]==developers.METRIC:
        excluded.update((org_roster.coordinator(db),*card.get("guide_team",())))
    excluded.update(r[0] for r in db.execute(
        "SELECT actor FROM org_study_offers WHERE study=? AND declined",(card["id"],)))
    sector=people.get(card["lead_id"])
    # Rotate independent invitations, preferring a different team. Identity,
    # selection and voting rights always come from the current roster.
    ids=[p for p in people if p not in excluded]
    if ids:
        offset=card["id"]%len(ids)
        ids=ids[offset:]+ids[:offset]
        ids.sort(key=lambda a:(a==org_roster.coordinator(db),people[a]==sector))
    return ids


def _route(db, card, people):
    status,lead=card["status"],card["lead_id"]
    if status not in studies.OPEN or card["simulated"]:
        return
    if lead not in people and status=="proposed":
        return org_roster.coordinator(db),"stop_study"
    if card["contested"]:
        return org_roster.coordinator(db),"resolve"
    if status=="proposed":
        if card.get("registration_closed"):
            return
        choose=card["consequential"] or card["conflicts"]
        if card["conflicts"] and db.execute("""SELECT 1 FROM org_studies WHERE status='running'
                AND id IN (SELECT value FROM json_each(?))""",(store.compact(card["conflicts"]),)).fetchone():
            return org_roster.coordinator(db),"stop_study"
        return (org_roster.coordinator(db) if choose else lead),"start"
    if status!="review":
        return
    # Do not spend review turns on a positive, capped comparison whose final
    # cost is missing. Negative findings can still be checked and shared.
    if card.get("waiting_for")=="owner_final_cost":
        return
    if card["review_complete"]:
        return (org_roster.coordinator(db) if card["consequential"] or lead not in people else lead),"decide"
    voted={v["actor"] for v in card["reviewers"] if v["current"] and v["decision"]=="verify"}
    candidates=_candidates(db,card,people)
    selected=card["assigned_reviewers"] or candidates
    invited=[p for p in selected if p in candidates and p not in voted]
    if len(voted)+len(invited)<card["required_reviews"]:
        return org_roster.coordinator(db),"resolve"
    return invited[0],"review"


def _retired(db,now,report,evidence=None):
    """Retire an adoption against its own comparison, regardless of where it is recalled."""
    if report["decision"]!="adopt":
        return False
    for row in db.execute("""SELECT * FROM org_studies WHERE source=? AND metric=?
            AND decision IN ('reject','revise') AND end<=? AND (end,updated,id)>(?,?,?)
            AND json_extract(design,'$.method_digest')=? AND (source='community' OR scope=?)""",
            (report["source"],report["metric"],now,report["end"],report["updated"],report["id"],
             report["method_digest"],"live:"+studies._key(report["subject"]))):
        if evidence is None:
            evidence=studies._evidence(db,now)
        later=studies._report(db,now,row,evidence,org_roster.coordinator(db))
        if not later["verified"] or later["direction"]!=report["direction"]:
            continue
        if report["source"]=="owner" or (later["cohort"]==report["cohort"]
                and studies.related(report,later["baseline_subject"])):
            return True
    return False
