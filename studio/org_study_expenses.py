"""Join the original study observations to invoice lines without rewriting evidence.

A shared unallocated bill is one expense, even when it describes several
metrics. An owner can specify a separate invoice ID and a share in micros
for each observation. Never infer equal shares from the number of metrics.
"""
from hashlib import sha256
from unicodedata import normalize

from . import org_cost_sources, org_store as store


def _key(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def _charge(scope, ref, expense_ref=None):
    # Aggregate report references are local to a cohort. An explicit
    # invoice has workspace scope, even across cohorts and reporting dates.
    key = ["invoice", _key(expense_ref)] if expense_ref else ["report", scope, _key(ref)]
    return "bill:" + sha256(store.compact(key).encode()).hexdigest()


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_study_expenses(
        observation TEXT PRIMARY KEY, study BIGINT NOT NULL REFERENCES org_studies(id),
        charge_ref TEXT NOT NULL, cost_micros BIGINT, allocation_micros BIGINT)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_invoice_lines ON org_study_expenses(charge_ref)")
    db.execute("CREATE INDEX IF NOT EXISTS org_study_bills ON org_study_expenses(study,charge_ref)")


def _pinned(db, study):
    return bool(db.execute("""SELECT 1 FROM org_cost_usage
        WHERE usage_ref=%s AND charge_ref=usage_ref AND state='native'""",
        (f"study:{study}",)).fetchone())


def record(db, row, data, dedup, ref, price):
    from .org_learning import _ref, _amount
    expense = _ref(data["expense_ref"]) if "expense_ref" in data else None
    share = _amount(data.get("allocation_micros"))
    if row["source"] == "simulation":
        if share is not None or expense:
            raise ValueError("A simulation cannot issue expense receipts.")
        return price
    if not _pinned(db,row["id"]):
        raise store.Conflict("The original experiment expense identity is unavailable.")
    if share is not None and (not expense or price is None or share > price):
        raise ValueError("Provide a separate invoice reference, total and an allocation within that total.")
    if expense and expense.casefold().startswith("usage:"):
        charge = org_cost_sources.link(db, row["id"], expense[6:], price)
    else:
        charge = _charge(row["scope"],ref,expense)
    previous = list(db.execute("""SELECT study,cost_micros,allocation_micros
        FROM org_study_expenses WHERE charge_ref=%s""", (charge,)))
    if charge.startswith("bill:") and previous:
        late=db.execute("SELECT cost_micros FROM org_cost_receipts WHERE charge_ref=%s", (charge,)).fetchone()
        if late and price is not None and price!=late[0]:
            raise store.Conflict("The amount differs from the confirmed invoice.")
    if any((amount is not None and price is not None and amount != price)
           or (allocated is None) != (share is None) for _, amount, allocated in previous):
        raise store.Conflict("The invoice amount or allocation method conflicts with an earlier report.")
    if share is not None and share + sum(line[2] for line in previous) > price:
        raise store.Conflict("The allocations exceed the invoice.")
    if share is None and previous:
        # A shared receipt can cover several metrics, not an unrelated
        # objective. Changing objectives requires an explicit split.
        origins = {r[0] for r in db.execute("""SELECT coalesce(u.objective,'unattributed')
            FROM (SELECT %s::bigint AS study UNION SELECT study FROM org_study_expenses WHERE charge_ref=%s) x
            LEFT JOIN org_cost_usage u ON u.usage_ref='study:'||x.study::text""", (row["id"],charge))}
        if len(origins) > 1:
            raise store.Conflict("Use explicit allocations across different objectives.")
    if not db.execute("INSERT INTO org_study_expenses VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                      (dedup,row["id"],charge,price,share)).rowcount:
        raise store.Conflict("That report is already recorded.")
    # Several distinct samples in *one* study can also share an invoice.
    # Store only the incremental amount in its immutable evidence snapshot.
    if share is None and price is not None and any(s == row["id"] and q is not None for s,q,_ in previous):
        return 0
    return share if share is not None else price


def adjustment(db, study):
    """Delta from immutable samples, once per linked cumulative charge.

    Explicit shares are fixed dollar amounts. A higher peak increases the
    unallocated balance rather than silently redistributing it across studies.
    """
    delta=0
    unsettled=False
    rows=db.execute("""SELECT e.charge_ref,e.cost_micros,count(e.allocation_micros)
            FROM org_study_expenses e JOIN org_cost_usage u ON u.usage_ref='study:'||e.study::text
                AND u.state='native' AND u.charge_ref=u.usage_ref WHERE e.study=%s
            AND e.charge_ref LIKE 'operation:%%'
            GROUP BY e.charge_ref,e.cost_micros""",(study,))
    prices=None
    if db.repeatable_snapshot:
        rows=list(rows)
        prices=org_cost_sources.cumulatives(db,{r[0] for r in rows})
    for charge,old,split in rows:
        live=prices.get(charge) if prices is not None else org_cost_sources.cumulative(db,charge)
        if live is None:
            continue
        amount,unknown=live
        unsettled |= unknown
        if not split:
            delta+=(amount or 0)-(old or 0)
    return delta,unsettled


def prices(db):
    """Return unique pinned bill amounts and explicit study allocations."""
    rows = db.execute("""SELECT e.study,e.charge_ref,
            coalesce(e.cost_micros,r.cost_micros),e.allocation_micros FROM org_study_expenses e
            JOIN org_cost_usage u ON u.usage_ref='study:'||e.study::text
                AND u.state='native' AND u.charge_ref=u.usage_ref
            LEFT JOIN org_cost_receipts r ON r.charge_ref=e.charge_ref""")
    # Retain only the agreed amount and per-study allocations, not every
    # historical observation row. Conflicting totals remain unknown.
    inconsistent=object()
    bills={}
    for study,charge,price,share in rows:
        line=bills.setdefault(charge,[None,{}])
        if price is not None:
            line[0]=price if line[0] in (None,price) else inconsistent
        allocations=line[1]
        allocations[study] = None if share is None else allocations.get(study,0) + share
    settled=org_cost_sources.cumulatives(db,bills) if db.repeatable_snapshot else None
    for charge,(price,allocations) in bills.items():
        total=None if price is inconsistent else price
        live=settled.get(charge) if settled is not None else org_cost_sources.cumulative(db,charge)
        total,unknown=live if live is not None else (total,total is None)
        yield charge, total, allocations, unknown


def rollup(db):
    """Summarize each invoice once, independently of its observation count."""
    return list(prices(db))

def exposure(bills):
    """Per-study accounting coverage. No change to signed observation prices or votes."""
    billed={study for _,_,shares,_ in bills for study in shares}
    unknown={study for _,_,shares,unsettled in bills if unsettled for study in shares}
    return billed,unknown


def confirm(db, now, data):
    """Enter one previously unpriced owner invoice using its original report identity."""
    from . import org_expenses, org_learning
    if set(data)!={"action","id","source_ref","cost_micros"} or not org_learning.installed(db):
        raise ValueError("Choose one experiment and the original aggregate report.")
    ident=store.integer(data["id"],1,org_expenses.MAX,"experiment")
    price=store.integer(data["cost_micros"],0,org_expenses.MAX,"confirmed USD micros")
    ref=org_learning._ref(data["source_ref"])
    entry=db.execute("SELECT scope,metric FROM org_studies WHERE id=%s AND source='owner'",(ident,)).fetchone()
    if entry and _pinned(db,ident):
        dedup=org_learning._digest([entry[0],entry[1],_key(ref)])
        found=db.execute("""SELECT e.charge_ref FROM org_study_expenses e
            WHERE e.study=%s AND e.observation=%s AND e.charge_ref LIKE 'bill:%%'
              AND NOT EXISTS (SELECT 1 FROM org_study_expenses p
                              WHERE p.charge_ref=e.charge_ref AND p.cost_micros IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM org_cost_receipts r WHERE r.charge_ref=e.charge_ref)""",
            (ident,dedup)).fetchone()
        if found:
            org_expenses._price(db,now,found[0],price)
            return dict(id=ident,cost_micros=price)
    raise store.Conflict("Check the experiment and original report. Only an unpriced invoice can be confirmed.")
