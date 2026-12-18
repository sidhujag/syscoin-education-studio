"""Join the original study observations to invoice lines without rewriting evidence.

A shared unallocated bill is one expense, even when it describes several
metrics. An owner can specify a separate invoice ID and a share in micros
for each observation. Never infer equal shares from the number of metrics.
"""
from collections import defaultdict
from hashlib import sha256
from unicodedata import normalize

from . import org_cost_sources, org_store as store


def _exists(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone())


def _key(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def _charge(scope, ref, expense_ref=None):
    # Legacy aggregate references are local to a cohort. An explicit
    # invoice has workspace scope, even across cohorts and reporting dates.
    key = ["invoice", _key(expense_ref)] if expense_ref else ["report", scope, _key(ref)]
    return "bill:" + sha256(store.compact(key).encode()).hexdigest()


def _old(db, *, missing=False):
    for table in ("org_study_samples", "org_study_costs"):
        if _exists(db, table):
            extra = (" AND NOT EXISTS (SELECT 1 FROM org_study_expenses e WHERE e.observation=r.dedup)"
                     if missing else "")
            for dedup, study, scope, ref, price in db.execute(f"""
                SELECT r.dedup,r.study,s.scope,r.ref,r.cost_micros FROM {table} r
                JOIN org_studies s ON s.id=r.study WHERE s.source!='simulation'{extra}"""):
                yield (dedup, study, _charge(scope, ref), price, None)


def install(db, *, reconcile=False):
    if not _exists(db, "org_study_expenses"):
        db.execute("""CREATE TABLE org_study_expenses(
            observation TEXT PRIMARY KEY, study INTEGER NOT NULL REFERENCES org_studies(id),
            charge_ref TEXT NOT NULL, cost_micros INTEGER, allocation_micros INTEGER)""")
        db.execute("CREATE INDEX org_invoice_lines ON org_study_expenses(charge_ref)")
        db.executemany("INSERT INTO org_study_expenses VALUES(?,?,?,?,?)", _old(db))
    elif reconcile:
        # Older binaries can still write observations after rollback.
        db.executemany("INSERT INTO org_study_expenses VALUES(?,?,?,?,?)", _old(db, missing=True))
    db.execute("""CREATE INDEX IF NOT EXISTS org_study_bills
                  ON org_study_expenses(study,charge_ref)""")


def record(db, row, data, dedup, ref, price):
    from .org_learning import _ref, _amount
    expense = _ref(data["expense_ref"]) if "expense_ref" in data else None
    share = _amount(data.get("allocation_micros"))
    if row["source"] == "simulation":
        if share is not None or expense:
            raise ValueError("A simulation cannot issue expense receipts.")
        return price
    if share is not None and (not expense or price is None or share > price):
        raise ValueError("Provide a separate invoice reference, total and an allocation within that total.")
    if expense and expense.casefold().startswith("usage:"):
        charge = org_cost_sources.link(db, row["id"], expense[6:], price)
    else:
        charge = _charge(row["scope"],ref,expense)
    previous = list(db.execute("""SELECT study,cost_micros,allocation_micros
        FROM org_study_expenses WHERE charge_ref=?""", (charge,)))
    if charge.startswith("bill:") and previous:
        late=db.execute("SELECT cost_micros FROM org_cost_receipts WHERE charge_ref=?", (charge,)).fetchone()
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
            FROM (SELECT ? AS study UNION SELECT study FROM org_study_expenses WHERE charge_ref=?) x
            LEFT JOIN org_cost_usage u ON u.usage_ref='study:'||x.study""", (row["id"],charge))}
        if len(origins) > 1:
            raise store.Conflict("Use explicit allocations across different objectives.")
    if not db.execute("INSERT INTO org_study_expenses VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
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
    if _exists(db,"org_study_expenses"):
        for charge,old,split in db.execute("""SELECT charge_ref,cost_micros,count(allocation_micros)
                FROM org_study_expenses WHERE study=?
                AND (charge_ref LIKE 'session:%' OR charge_ref LIKE 'operation:%')
                GROUP BY charge_ref,cost_micros""",(study,)):
            live=org_cost_sources.cumulative(db,charge)
            if live is None:
                continue
            amount,unknown=live
            unsettled |= unknown
            if not split:
                delta+=(amount or 0)-(old or 0)
    return delta,unsettled


def prices(db):
    """Return unique bill amounts and explicit study allocations for the board.

    Queries on an old store can run read-only. Keep contradictory historical
    amounts unknown rather than choosing the cheapest or the most recent.
    """
    if not _exists(db,"org_study_expenses"):
        rows = _old(db)
    elif _exists(db,"org_cost_receipts"):
        rows = db.execute("""SELECT e.observation,e.study,e.charge_ref,
            coalesce(e.cost_micros,r.cost_micros),e.allocation_micros FROM org_study_expenses e
            LEFT JOIN org_cost_receipts r ON r.charge_ref=e.charge_ref""")
    else:
        rows = db.execute("SELECT * FROM org_study_expenses")
    bills = defaultdict(list)
    for _,study,charge,price,share in rows:
        bills[charge].append((study,price,share))
    for charge, lines in bills.items():
        amounts = {p for _,p,_ in lines if p is not None}
        total = next(iter(amounts)) if len(amounts) == 1 else None
        allocations = {}
        for study,_,share in lines:
            allocations[study] = None if share is None else allocations.get(study,0) + share
        live=org_cost_sources.cumulative(db,charge)
        total,unknown=live if live is not None else (total,total is None)
        yield charge, total, allocations, unknown


def rollup(db):
    """Summarize each invoice once, independently of its observation count."""
    return list(prices(db)) if _exists(db,"org_studies") else []

def exposure(bills):
    """Per-study accounting coverage. No change to signed observation prices or votes."""
    billed={study for _,_,shares,_ in bills for study in shares}
    unknown={study for _,_,shares,unsettled in bills if unsettled for study in shares}
    return billed,unknown


def confirm(db, now, data):
    """Enter one previously unpriced owner invoice using its original report identity."""
    from . import org_expenses, org_learning
    if set(data)!={"action","id","source_ref","cost_micros"} or not org_learning.installed(db):
        raise ValueError("Choose one study and the original aggregate report.")
    ident=store.integer(data["id"],1,org_expenses.MAX,"study")
    price=store.integer(data["cost_micros"],0,org_expenses.MAX,"confirmed USD micros")
    ref=org_learning._ref(data["source_ref"])
    org_expenses.install(db)
    install(db,reconcile=True)
    entry=db.execute("SELECT scope,metric FROM org_studies WHERE id=? AND source='owner'",(ident,)).fetchone()
    if entry:
        dedup=org_learning._digest([entry[0],entry[1],_key(ref)])
        found=db.execute("""SELECT e.charge_ref FROM org_study_expenses e
            WHERE e.study=? AND e.observation=? AND e.charge_ref LIKE 'bill:%'
              AND NOT EXISTS (SELECT 1 FROM org_study_expenses p
                              WHERE p.charge_ref=e.charge_ref AND p.cost_micros IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM org_cost_receipts r WHERE r.charge_ref=e.charge_ref)""",
            (ident,dedup)).fetchone()
        if found:
            org_expenses._price(db,now,found[0],price)
            return dict(id=ident,cost_micros=price)
    raise store.Conflict("Check the study and original report. Only an unpriced invoice can be confirmed.")
