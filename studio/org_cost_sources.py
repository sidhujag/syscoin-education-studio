"""Read physical executions, preserving unknown charges and the original objective.

Do not infer dollar prices from a model name, a rental quote, a token count,
a clock or a grant ceiling. The caller holds the workspace snapshot.
"""
from heapq import heappush, heappushpop

from . import org_expenses, org_store as store


def _has(db, table):
    return db.table_exists(table)


def _physical_ref(ref):
    """Only canonical keys that the physical reader itself can emit."""
    if isinstance(ref,str):
        family, _, key = ref.partition(":")
        if family in ("turn","voice") and 1<=len(key)<=20:
            try:
                ident = int(key)
            except ValueError:
                return
            if str(ident)==key and -2**63<=ident<2**63:
                return family,ident


def measured(db, now, identities, *, selected=None):
    """Only dispatches count. A queued job, cached alias or unused reservation does not."""
    family, args = (None, ()) if selected is None else (selected[0],selected[1:])
    def item(ref, default, actor, state, **measurements):
        _, kind, price, _ = identities.get(ref, (None,default,None,0))
        return ref,kind,actor,dict(
            reported_micros=price or 0, unknown=price is None, outcomes=0,
            pending=state in ("pending","working","running","opening","live","submitting","ordered","online","stopping"),
            failed=state in ("failed","cancelled","interrupted","unanswered","unknown","expired","uncertain","declined"),
            **measurements)

    if family in (None,"turn") and _has(db,"org_turns"):
        # Use only an explicit child link; never guess relationships from
        # adjacent IDs or prose.
        children = ({x[0] for x in db.execute("SELECT turn FROM org_route_uses"+
                        (" WHERE turn=%s" if args else ""), args)}
                    if _has(db,"org_route_uses") else set())
        for key,actor,status,inputs,outputs in db.execute("""
                SELECT id,member_id,status,input_tokens,output_tokens FROM org_turns WHERE charged=1"""+
                (" AND id=%s" if args else ""), args):
            yield item(f"turn:{key}","helper" if key in children else "ordinary",actor,status,
                       inputs=inputs or 0,outputs=outputs or 0,missing_usage=inputs is None or outputs is None)
    if family in (None,"voice") and _has(db,"org_calls"):
        # Live duration is cumulative. Backend responses are distinct usages
        # of this same call and are already unique by (call,response).
        for key,actor,state,seconds,finished,inputs,outputs,missing in db.execute("""
                SELECT c.id,c.actor,CASE WHEN c.status='live' AND c.channel='Studio call'
                       AND (c.expires<=%s OR coalesce(c.last_ping,c.start)<%s) THEN 'interrupted'
                       ELSE c.status END,c.live_seconds,c.usage_final AS confirmed,
                       sum(v.inputs),sum(v.outputs),
                       count(*) FILTER(WHERE v.response IS NOT NULL AND (v.inputs IS NULL OR v.outputs IS NULL))
                FROM org_calls c LEFT JOIN org_voice_usage v ON v.call=c.id
                WHERE c.remote!=''"""+(" AND c.id=%s" if args else "")+" GROUP BY c.id",
                (now,now-120,*args)):
            yield item(f"voice:{key}","voice",actor,state,seconds=seconds or 0,
                       inputs=int(inputs or 0),outputs=int(outputs or 0),
                       missing_usage=missing+int(seconds is None or finished==0
                                                 or (finished is None and state=="interrupted")))
def operation_price(row):
    pending=row["outcome"] in ("pending","unknown")
    return row["spent_micros"],pending or row["spent_micros"] is None,pending


def _native_prices(db, family, key=None, *, keys=None):
    """Read only original native accounting identities and fields."""
    if not _has(db,"org_grant_claims"):
        return
    query="""SELECT g.id,g.outcome,g.spent_micros FROM org_grant_claims g
        WHERE (g.action!='draft_pr' OR g.target NOT LIKE 'private-patch:%%')
          AND EXISTS(SELECT 1 FROM org_cost_usage u
            WHERE u.usage_ref='operation:'||g.id::text AND u.charge_ref=u.usage_ref AND u.state='native')"""
    if keys is not None:
        rows=db.execute(query+" AND g.id=ANY(%s::bigint[])",(keys,))
    else:
        rows=db.execute(query) if key is None else db.execute(query+" AND g.id=%s",(key,))
    for row in rows:
        yield f"{family}:{row['id']}",operation_price(row)


def _operation_key(charge):
    family,_,key=charge.partition(":")
    if (family=="operation" and key.isascii() and key.isdecimal()
            and len(key)<=19 and 0<int(key)<2**63 and str(int(key))==key):
        return int(key)


def cumulative(db, charge):
    """Native cumulative settlement. A missing original pin leaves price unresolved."""
    key=_operation_key(charge)
    if key is not None:
        for _,values in _native_prices(db,"operation",key):
            return values[:2]
        return None,True


def cumulatives(db, charges):
    """Resolve exact canonical receipts in bounded batches within one read snapshot."""
    keys=sorted({key for charge in charges if (key:=_operation_key(charge)) is not None})
    found={f"operation:{key}":(None,True) for key in keys}
    for start in range(0,len(keys),256):
        for ref,values in _native_prices(db,"operation",keys=keys[start:start+256]):
            found[ref]=values[:2]
    return found


def usage_prices(db, kinds):
    """Private price pins for earlier usage, excluding claim ceilings and clocks."""
    prices={}
    if org_expenses.installed(db):
        for ref,kind,state,price in db.execute("""SELECT usage_ref,kind,state,cost_micros
                FROM org_cost_usage LEFT JOIN org_cost_receipts USING(charge_ref)
                WHERE state!='native' OR (usage_ref NOT LIKE 'operation:%'
                AND usage_ref NOT LIKE 'study:%')"""):
            # Confirmed non-cumulative receipts cannot be repriced. A
            # payment removes an unpriced entry even when the amount is 0.
            if (not kinds or kind in kinds) and (price is None or state in org_expenses._OPEN):
                prices[ref]=price,price is None,state in org_expenses._OPEN
    if not kinds or "operation" in kinds:
        prices.update(_native_prices(db,"operation"))
    return prices


def link(db, study, ref, price):
    """Explicitly reuse one settled receipt without counting it again as additional spend."""
    from . import org_store as store
    source = db.execute("""SELECT u.charge_ref,u.state,r.cost_micros FROM org_cost_usage u
        JOIN org_cost_usage s ON s.usage_ref='study:'||%s::text AND u.objective=s.objective
          AND s.state='native' AND s.charge_ref=s.usage_ref
        LEFT JOIN org_cost_receipts r ON r.charge_ref=u.charge_ref WHERE u.usage_ref=%s""",
        (study,ref)).fetchone()
    if not source or price is None or source[1] in org_expenses._OPEN:
        raise store.Conflict("Choose a confirmed usage receipt for the same objective.")
    charge, state, amount = source
    if state=="native" and (live:=cumulative(db,charge)) is not None:
        amount=None if live[1] else live[0]
    if amount != price:
        raise store.Conflict("Supply the confirmed final amount for this usage.")
    return charge


def _manual(ref):
    # Signed operation receipts have their own reconciliation rules.
    return not ref.startswith("operation:")


class ReceiptWindow:
    """Small owner-only selection. Never expose provider IDs or sample references."""

    def __init__(self):
        self.known=[]
        self.unpriced=[]
        self.studies=[]

    def add(self, refs, ref, kind, actor, values):
        if ref not in refs or values.get("pending"):
            return
        unknown=values["unknown"]
        if unknown and not _manual(ref):
            return
        goal,_,_,started=refs[ref]
        data=dict(usage_ref=ref,objective=goal,member=actor,kind=kind,started=started)
        if not unknown:
            data["cost_micros"]=values["reported_micros"]
        queue,limit=(self.unpriced,50) if unknown else (self.known,20)
        entry=(started,ref,data)
        (heappush if len(queue)<limit else heappushpop)(queue,entry)

    def view(self):
        return dict(unpriced_studies=self.studies,
                    unpriced=[x[2] for x in sorted(self.unpriced,reverse=True)],
                    confirmed_usage=[x[2] for x in sorted(self.known,reverse=True)])


def confirm(db, now, data):
    """Owner-only reconciliation of a missing USD report. No effect on spend controls."""
    from . import org_store as store
    if set(data)!={"action","usage_ref","cost_micros"}:
        raise ValueError("Choose one usage receipt.")
    ref=data["usage_ref"]
    selected=_physical_ref(ref)
    refs=org_expenses.identities(db,ref=ref) if selected else {}
    if not (selected and ref in refs and
            any(r==ref and not v["pending"] and v["unknown"] for r,_,_,v in measured(db,now,refs,selected=selected))):
        raise store.Conflict("Refresh the list of unpriced usage.")
    amount=store.integer(data["cost_micros"],0,org_expenses.MAX,"cost in USD micros")
    org_expenses.settle(db,now,ref,amount)
    return dict(usage_ref=ref,cost_micros=amount)
