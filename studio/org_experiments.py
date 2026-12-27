"""Current adoption lineage. Learning owns explicit reviewer assignments."""
from . import org_learning as studies, org_roster

def _retired(db,now,report,evidence=None):
    """Retire an adoption against its own comparison, regardless of where it is recalled."""
    if report["decision"]!="adopt":
        return False
    for row in db.execute("""SELECT * FROM org_studies WHERE source=%s AND metric=%s
            AND decision IN ('reject','revise') AND "end"<=%s AND ("end",updated,id)>(%s,%s,%s)
            AND design::jsonb->>'method_digest'=%s AND (source='community' OR scope=%s)""",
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
