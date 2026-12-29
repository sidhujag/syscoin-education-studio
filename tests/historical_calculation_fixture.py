"""Seed historical work and receipts directly. No source is parsed or run."""

from studio import org_store as store


def snapshot(source, fixture, result, *, title, body, revision_of=0, ok=True, kind="program"):
    return dict(kind=kind, title=title, body=body, revision_of=revision_of, source_code=source,
                input_data=fixture, output=store.compact(result) if ok else "Calculation failed.",
                ok=ok, chart=result if ok and kind=="chart" else None)


def receipt(db, work, failed, now, cases, *, method="owner", status="checked"):
    db.execute("""INSERT INTO org_calculation_checks(work,failed,at,method,status,cases)
        VALUES(%s,%s,%s,%s,%s,%s)""", (work,failed,now,method,status,store.compact(cases)))
