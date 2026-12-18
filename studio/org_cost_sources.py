"""Read physical executions, preserving unknown charges and the original objective.

Do not infer dollar prices from a model name, a rental quote, a token count,
a clock or a grant ceiling. The caller holds the workspace snapshot.
"""
from heapq import heappush, heappushpop

from . import org_expenses


def _has(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())


def _missing(db, ref=None):
    """Older writers did not pin expenses. Recover only physical dispatches.

    These are the same source predicates as measured(). No parent or
    objective can be inferred from timestamps, nearby IDs or the current goal.
    The optional exact lookup is used by a late callback, never a table scan.
    """
    names={r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='table' AND name IN
             ('org_cost_usage','org_turns','org_route_uses','org_calls','org_compute','org_rentals','org_skill_trials')""")}
    family=key=None
    if ref is not None:
        family,_,key=ref.partition(":")
        if not key.isascii() or not key.isdecimal() or len(key)>19:
            return

    def rows(prefix,kind,source):
        if ref is not None and family!=prefix:
            return
        query=f"SELECT id,actor,started,parent FROM ({source}) x WHERE 1"
        params=[]
        if ref is not None:
            query+=" AND id=?"
            params.append(key)
        if "org_cost_usage" in names:
            query+=" AND NOT EXISTS (SELECT 1 FROM org_cost_usage WHERE usage_ref=?||x.id)"
            params.append(prefix+":")
        for ident,actor,started,parent in db.execute(query,params):
            usage=f"{prefix}:{ident}"
            if ref is None or usage==ref:
                yield usage,"helper" if parent else kind,actor,started or 0,f"turn:{parent}" if parent else ""

    if "org_turns" in names:
        parent="(SELECT parent FROM org_route_uses WHERE turn=t.id)" if "org_route_uses" in names else "NULL"
        yield from rows("turn","ordinary",f"""SELECT t.id,t.member_id actor,coalesce(t.sent_at,t.started_at) started,
                         {parent} parent FROM org_turns t WHERE t.charged=1""")
    if "org_calls" in names:
        yield from rows("voice","voice","""SELECT id,actor,start started,NULL parent
                         FROM org_calls WHERE remote!=''""")
    if "org_compute" in names:
        yield from rows("compute","compute","""SELECT id,actor,started,NULL parent
                         FROM org_compute WHERE worker!=''""")
        if "org_rentals" in names:
            yield from rows("rental","rentals","""SELECT r.id,j.actor,r.started,NULL parent
                            FROM org_rentals r JOIN org_compute j ON j.id=r.job""")
    if "org_skill_trials" in names:
        yield from rows("tool","tool_runs","SELECT id,actor,created started,NULL parent FROM org_skill_trials")


def recover(db, ref=None):
    """Persist missing physical identities without changing existing pins, prices or outcomes."""
    org_expenses.install(db)
    db.executemany("""INSERT INTO org_cost_usage(usage_ref,kind,actor,started,parent_ref,charge_ref,objective,state)
                      VALUES(?,?,?,?,?,?,?,'native') ON CONFLICT(usage_ref) DO NOTHING""",
                   ((*row,row[0],org_expenses.LEGACY) for row in _missing(db,ref)))


def identities(db):
    """A hosted read can precede the first write by the new worker."""
    refs=org_expenses.identities(db)
    for ref,kind,_,at,_ in _missing(db):
        refs[ref]=(org_expenses.LEGACY,kind,None,at)
    return refs


def measured(db, now, identities):
    """Only dispatches count. A queued job, cached alias or unused reservation does not."""
    def item(ref, default, actor, state, **measurements):
        _, kind, price, _ = identities.get(ref, (None,default,None,0))
        return ref,kind,actor,dict(
            reported_micros=price or 0, unknown=price is None, outcomes=0,
            pending=state in ("pending","working","running","opening","live","submitting","ordered","online","stopping"),
            failed=state in ("failed","cancelled","interrupted","unanswered","unknown","expired","uncertain","declined"),
            **measurements)

    if _has(db,"org_turns"):
        # An alternate child was already linked on some older deployments.
        # Do not guess relationships from adjacent IDs or from prose.
        children = ({x[0] for x in db.execute("SELECT turn FROM org_route_uses")}
                    if _has(db,"org_route_uses") else set())
        for key,actor,status,inputs,outputs in db.execute("""
                SELECT id,member_id,status,input_tokens,output_tokens FROM org_turns WHERE charged"""):
            yield item(f"turn:{key}","helper" if key in children else "ordinary",actor,status,
                       inputs=inputs or 0,outputs=outputs or 0,missing_usage=inputs is None or outputs is None)
    if _has(db,"org_calls"):
        final="c.usage_final" if any(r[1]=="usage_final" for r in db.execute("PRAGMA table_info(org_calls)")) else "NULL"
        # Live duration is cumulative. Backend responses are distinct usages
        # of this same call and are already unique by (call,response).
        for key,actor,state,seconds,finished,inputs,outputs,missing in db.execute(f"""
                SELECT c.id,c.actor,CASE WHEN c.status='live' AND c.channel='Studio call'
                       AND (c.expires<=? OR coalesce(c.last_ping,c.start)<?) THEN 'interrupted'
                       ELSE c.status END,c.live_seconds,{final} AS confirmed,
                       sum(v.inputs),sum(v.outputs),
                       count(*) FILTER(WHERE v.response IS NOT NULL AND (v.inputs IS NULL OR v.outputs IS NULL))
                FROM org_calls c LEFT JOIN org_voice_usage v ON v.call=c.id
                WHERE c.remote!='' GROUP BY c.id""", (now,now-120)):
            yield item(f"voice:{key}","voice",actor,state,seconds=seconds or 0,
                       inputs=inputs or 0,outputs=outputs or 0,
                       missing_usage=missing+int(seconds is None or finished==0
                                                 or (finished is None and state=="interrupted")))
    if _has(db,"org_compute"):
        # A reservation quote is not the provider's final bill. Treat an
        # attempted lease as usage even when its worker never arrived.
        if _has(db,"org_rentals"):
            for lease,actor,status in db.execute("""SELECT r.id,j.actor,
                    CASE WHEN r.until<=? AND r.state IN ('ordered','online','stopping') THEN 'released'
                         ELSE r.state END FROM org_rentals r JOIN org_compute j ON j.id=r.job""", (now,)):
                yield item(f"rental:{lease}","rentals",actor,status)
        for key,actor,state in db.execute("SELECT id,actor,state FROM org_compute WHERE worker!=''"):
            yield item(f"compute:{key}","compute",actor,state)
    if _has(db,"org_skill_trials"):
        for key,actor,success in db.execute("SELECT id,actor,ok FROM org_skill_trials"):
            yield item(f"tool:{key}","tool_runs",actor,"completed" if success else "failed")


def session_price(row):
    """The high-water mark is known spend, even if the final amount is disputed."""
    peak=max(row["spent"] or 0,row["peak"])
    pending=row["state"] not in ("completed","cancelled","failed","limit","rejected")
    return peak*10_000,pending or row["spent"]!=peak,pending


def operation_price(row):
    pending=row["outcome"] in ("pending","unknown")
    return row["spent_micros"],pending or row["spent_micros"] is None,pending


def _native_prices(db, family, key=None):
    """Read only IDs and accounting fields, never task evidence or approval text."""
    if family=="session":
        columns={r[1] for r in db.execute("PRAGMA table_info(org_sessions)")}
        if not columns:
            return
        high="peak_cents" if "peak_cents" in columns else "0"
        query=f"SELECT id,state,spent,{high} AS peak FROM org_sessions WHERE started>0"
        price=session_price
    else:
        if not _has(db,"org_grant_claims"):
            return
        query="""SELECT id,outcome,spent_micros FROM org_grant_claims
                 WHERE (action!='draft_pr' OR target NOT GLOB 'private-patch:*')"""
        price=operation_price
    rows=db.execute(query) if key is None else db.execute(query+" AND id=?",(key,))
    for row in rows:
        yield f"{family}:{row['id']}",price(row)


def cumulative(db, charge):
    """Native cumulative settlement. A missing row leaves the price unresolved."""
    family,_,key=charge.partition(":")
    # Portable uses cannot claim these two numeric namespaces.
    if family in ("session","operation") and key.isascii() and key.isdecimal():
        for _,values in _native_prices(db,family,key):
            return values[:2]
        return None,True


def usage_prices(db, kinds):
    """Private price pins for earlier usage, excluding claim ceilings and clocks."""
    prices={ref:(None,True,False) for ref,kind,*_ in _missing(db) if not kinds or kind in kinds}
    if org_expenses.installed(db):
        for ref,kind,state,price in db.execute("""SELECT usage_ref,kind,state,cost_micros
                FROM org_cost_usage LEFT JOIN org_cost_receipts USING(charge_ref)
                WHERE state!='native' OR (usage_ref NOT LIKE 'operation:%'
                AND usage_ref NOT LIKE 'session:%' AND usage_ref NOT LIKE 'study:%')"""):
            # Confirmed non-cumulative receipts cannot be repriced. A
            # payment removes an unpriced entry even when the amount is 0.
            if (not kinds or kind in kinds) and (price is None or state in org_expenses._OPEN):
                prices[ref]=price,price is None,state in org_expenses._OPEN
    for family in ("session","operation"):
        if not kinds or family in kinds:
            prices.update(_native_prices(db,family))
    return prices


def link(db, study, ref, price):
    """Explicitly reuse one settled receipt without counting it again as additional spend."""
    from . import org_store as store
    source = db.execute("""SELECT u.charge_ref,u.state,r.cost_micros FROM org_cost_usage u
        JOIN org_cost_usage s ON s.usage_ref='study:'||? AND u.objective=s.objective
        LEFT JOIN org_cost_receipts r ON r.charge_ref=u.charge_ref WHERE u.usage_ref=?""",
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
    # Managed session and grant receipts have their own reconciliation rules.
    return not ref.startswith(("operation:","session:"))


def _generated(db, ref):
    return (isinstance(ref,str) and ref.startswith("wasm:") and org_expenses.installed(db)
            and db.execute("""SELECT 1 FROM org_cost_usage u
                LEFT JOIN org_cost_receipts r USING(charge_ref)
                WHERE u.usage_ref=? AND charge_ref=u.usage_ref AND kind='tools'
                  AND r.charge_ref IS NULL AND state IN ('completed','failed')""", (ref,)).fetchone())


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
    refs=identities(db)
    if not (_generated(db,ref) or (isinstance(ref,str) and ref in refs and _manual(ref) and
            any(r==ref and not v["pending"] and v["unknown"] for r,_,_,v in measured(db,now,refs)))):
        raise store.Conflict("Refresh the list of unpriced usage.")
    amount=store.integer(data["cost_micros"],0,org_expenses.MAX,"cost in USD micros")
    if refs[ref][0]==org_expenses.LEGACY:
        recover(db,ref)
    org_expenses.settle(db,now,ref,amount)
    return dict(usage_ref=ref,cost_micros=amount)
