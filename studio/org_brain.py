"""Shared contact authorization and structured schema primitives.

Reference workers own their own prompts, memory and decisions.
"""

from . import org_roster

def _object(**props):
    return {"type":"object", "properties":props, "required":list(props), "additionalProperties":False}


def _choice(*values):
    return {"type":"string", "enum":list(values)}



def _contacts(db, who, incoming=()):
    """Return current reporting relationships without reading private activity."""
    fields = "id,name,role,sector,rank"
    contacts = {}
    head_id = org_roster.coordinator(db)
    parent = who["parent_id"]
    if parent:
        row = db.execute(f"SELECT {fields} FROM org_members WHERE active=1 AND id=%s", (parent,)).fetchone()
        if row:
            contacts[parent] = dict(row, relation="manager")
    if who["rank"] != "staff":
        for r in db.execute(f"SELECT {fields} FROM org_members WHERE active=1 AND parent_id=%s AND sector!='studio'", (head_id,)):
            if r["id"] not in (parent, who["id"]):
                contacts[r["id"]] = dict(r,relation="sector lead")
        for r in db.execute("""SELECT m.id,m.name,m.role,m.sector,m.rank,m.region
                 FROM org_members m WHERE m.parent_id=%s AND m.active=1""",
                 (who["id"],)):
            contacts[r["id"]] = dict(r,relation="direct report")
        # A lead may reply on this turn to a manager who just contacted
        # them. The same rule is rechecked at send and commit.
        if parent==head_id and who["sector"]!="studio":
            for msg in incoming:
                sender=msg.get("sender")
                if sender in contacts or msg.get("kind")!="handoff":
                    continue
                source=db.execute(f"""SELECT {fields} FROM org_members
                    WHERE id=%s AND active=1 AND rank='manager'""",(sender,)).fetchone()
                if source:
                    contacts[sender]=dict(source,relation="reply only")
    if incoming and head_id not in contacts:
        from . import org_setup
        if org_setup.reply_contact(db,who,incoming):
            head=db.execute(f"SELECT {fields} FROM org_members WHERE active AND rank='coordinator'").fetchone()
            if head:
                contacts[head["id"]]=dict(head,relation="reply only")
    return contacts
