"""The coordinator's intended departments, including those still empty.

Placement alone changes reporting lines. A plan holds no service authority,
account information or invited addresses.
"""
from . import org_roster as roster, org_store as store
from .client_roster import department_schema as schema


def planned(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_team_plan'").fetchone():
        return []
    return [dict(name=name,purpose=purpose) for name, purpose in
            db.execute("SELECT name,purpose FROM org_team_plan ORDER BY rowid")]


def normalize(db, rows):
    if not isinstance(rows, list) or len(rows)>roster.MAX_REPORTS:
        raise ValueError("Choose at most one planned department for each direct report.")
    current = {roster._name_key(s):s for s, in db.execute(
        "SELECT DISTINCT sector FROM org_members WHERE active")}
    result, seen = [], set()
    for item in rows:
        if not isinstance(item,dict) or set(item)!={"name","purpose"}:
            raise ValueError("Give each department a name and a purpose.")
        name = roster.department(item["name"])
        key = roster._name_key(name)
        purpose = roster._label(item["purpose"], "department purpose", 180)
        if not purpose or key in seen or key == "studio":
            raise ValueError("Choose distinct departments with a purpose for each.")
        seen.add(key)
        result.append(dict(name=current.get(key, name), purpose=purpose))
    return result


def replace(db, rows, *, initial=False):
    if not db.in_transaction:
        raise ValueError("Plan the departments within the staffing transaction.")
    rows = normalize(db, rows)
    if rows != planned(db):
        db.execute("CREATE TABLE IF NOT EXISTS org_team_plan(name TEXT UNIQUE NOT NULL,purpose TEXT NOT NULL)")
        db.execute("DELETE FROM org_team_plan")
        db.executemany("INSERT INTO org_team_plan VALUES(:name,:purpose)", rows)
        if not initial:
            db.execute("UPDATE org_control SET version=version+1 WHERE id=1")
    return rows
