"""Historical support receipts and exact human correction binding. No hosted authoring."""
from . import org_cases as cases, org_store as store


REOPEN = """CREATE FUNCTION org_public_reopened() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE org_public_questions SET confirmed=NULL,evidence='' WHERE source=OLD.thread;
        RETURN NEW;
    END
    $$"""


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_public_briefs(
        case_id BIGINT PRIMARY KEY REFERENCES org_public_questions(case_id), connection BIGINT NOT NULL,
        permission BIGINT NOT NULL, revision BIGINT NOT NULL, subject TEXT NOT NULL, language TEXT NOT NULL,
        held INTEGER NOT NULL DEFAULT 0, draft_revision BIGINT, reply_key TEXT)""")
    db.execute(REOPEN)
    db.execute("""CREATE TRIGGER org_public_reopen AFTER UPDATE OF status,reply_url ON org_case_threads
        FOR EACH ROW WHEN (OLD.status='answered' AND
            (NEW.status!='answered' OR OLD.reply_url IS DISTINCT FROM NEW.reply_url))
        EXECUTE FUNCTION org_public_reopened()""")


def installed(db):
    return db.table_exists("org_public_briefs")


def bind_reply(db,now,thread,source,url):
    """Only an edit of the same public reply can be verified again after a correction."""
    if not installed(db):
        return False
    row=db.execute("""SELECT q.case_id,q.provider,a.handle,b.held,
        COALESCE(b.reply_key,(SELECT source FROM org_case_sources WHERE thread=q.source AND kind='reply'
         ORDER BY ordinal LIMIT 1)) AS original
        FROM org_public_questions q LEFT JOIN org_public_briefs b USING(case_id)
        LEFT JOIN org_public_accounts a ON a.provider=q.provider AND a.account_id=q.account_id
        WHERE q.source=%s""",(thread,)).fetchone()
    if not row:
        return False
    if row["held"] or not row["handle"]:
        raise store.Conflict("Check the original discussion and project account first.")
    if row["provider"]=="x" and "/i/web/status/" not in url and url.split("/")[3]!=row["handle"].lower():
        raise ValueError("Check the project's own reply in the original discussion.")
    if row["original"] and source!=row["original"]:
        raise store.Conflict("Correct the original reply in place. Do not send a second reply.")
    # An observed mismatch still consumes the one native ID. The thread remains
    # uncertain until its text matches. A different URL must never invite a repost.
    if not row["original"] and not db.execute(
            "INSERT INTO org_case_sources(source,thread,url,kind,created_at) VALUES(%s,%s,%s,'reply',%s) ON CONFLICT(source) DO NOTHING",
            (source,thread,url,now)).rowcount:
        raise store.Conflict("This reply already belongs to a public discussion.")
    db.execute("""INSERT INTO org_public_briefs(case_id,connection,permission,revision,subject,language,reply_key)
        VALUES(%s,0,0,0,'','',%s) ON CONFLICT(case_id) DO UPDATE SET reply_key=excluded.reply_key""",
        (row["case_id"],source))
    return True
