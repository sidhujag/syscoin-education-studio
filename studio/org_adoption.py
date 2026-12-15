"""One read-only recommendation from reviewed outcomes and public support records."""

from . import org_coding, org_engineering, org_standalone, org_weekly


_GOALS = {
    "successful_quickstarts": ("Successful quickstarts", "Test one revised setup step with a newcomer.",
                               "Give a newcomer a runnable example and watch where they get stuck."),
    "returning_readers": ("Returning readers", "Choose a real reader question for a follow-up draft.",
                          "Plan a recurring Q&A series and compare returning-reader counts on the same account."),
    "repeat_questions": ("Repeat questions", "Try a worked example for one recurring question.",
                         "Test a short hint at the step where people first encounter the problem."),
    "response_seconds": ("Mean verification time in seconds", "Test a shorter handoff from intake to owner review.",
                         "Try one designated reviewer for a week and check where replies still wait."),
    "unresolved_deliveries": ("Unresolved deliveries", "Check one uncertain delivery against its original receipt.",
                              "Trace one channel end to end and reconcile missing receipts before any retry."),
}
_MINIMUM = ("returning_readers", "successful_quickstarts")


def _review(db, now, prior_to=None):
    # Compare the same goal and case, even if other experiments ran in between.
    query = """SELECT * FROM org_experiments WHERE decision='review' AND decided_at<=?"""
    params = (now,)
    if prior_to:
        query += " AND case_id=? AND goal=? AND id<?"
        params += (prior_to["case_id"], prior_to["goal"], prior_to["id"])
    row = db.execute(query+" ORDER BY id DESC LIMIT 1",params).fetchone()
    return org_weekly._experiment(db,row,now)


def _assessment(row):
    """Return the verdict, comparison text and source identity for like-for-like reviews."""
    goal = row["goal"]
    account = None
    if goal=="returning_readers":
        # The target carries no account selection. Never sum overlapping readers.
        if row["account_count"]!=1:
            return None, "multiple accounts" if row["account_count"] else "unmeasured", None
        saved, = row["accounts"]
        account = (saved["platform"],saved["source"],saved["account"])
        value = saved["returning_readers"]
    else:
        value = row[goal]
    if value is None or (goal=="response_seconds" and not row["responses"]):
        return None, "unmeasured", None
    met = value>=row["target"] if goal in _MINIMUM else value<=row["target"]
    return met, f"{value} vs {_goal(row)} ({'met' if met else 'missed'})", account


def _goal(row):
    return ("≥ " if row["goal"] in _MINIMUM else "≤ ") + str(row["target"])


def _support(db, now, evidence):
    # The public case tables contain owner-approved links only. Count each
    # additional question per case, retaining the first link even before day 1.
    bounds = dict(start=now-2*org_weekly.WEEK, mid=now-org_weekly.WEEK, end=now)
    before, after, old, new = db.execute("""WITH questions AS (
            SELECT s.created_at AS at, row_number() OVER (
                PARTITION BY t.case_id ORDER BY s.created_at,s.source) AS position
            FROM org_case_sources s JOIN org_case_threads t ON s.thread=t.thread
            WHERE s.kind='question' AND t.created_at BETWEEN 1 AND s.created_at AND s.created_at<=:end)
        SELECT count(*) FILTER(WHERE at<=:mid), count(*) FILTER(WHERE at>:mid),
               count(*) FILTER(WHERE at<=:mid AND position>1), count(*) FILTER(WHERE at>:mid AND position>1)
        FROM questions WHERE at>:start""", bounds).fetchone()
    if before or after:
        evidence.append(f"Public questions, prior 7 days → latest 7 days · {before} → {after} · repeats {old} → {new}")
    # Require the corresponding verified reply. Reopened and uncertain
    # discussions have no current confirmation, regardless of earlier drafts.
    times = {recent:(count,round(mean)) for recent,count,mean in db.execute("""
        SELECT t.answered_at>:mid,count(*),avg(t.answered_at-t.created_at)
        FROM org_case_threads t WHERE t.status='answered' AND t.reply_url!=''
          AND t.created_at BETWEEN 1 AND t.answered_at AND t.answered_at>:start AND t.answered_at<=:end
          AND EXISTS (SELECT 1 FROM org_case_sources s WHERE s.thread=t.thread AND s.kind='reply'
                      AND s.url=t.reply_url AND s.created_at=t.answered_at)
        GROUP BY 1""",bounds)}
    if times:
        pair = [f"{times[i][0]} at {times[i][1]}s" if i in times else "none" for i in (0,1)]
        evidence.append("Verified replies and mean time, prior 7 days → latest 7 days · "+" → ".join(pair))
    return new>old, len(times)==2 and times[1][1]>times[0][1]


def _pulls(db, now, evidence):
    if not org_coding.installed(db):
        return False
    tested = accepted = 0
    for job in db.execute("""SELECT case_id,revision,lead,engineer_id,repo,registration,base,head,
            submit_pr,status,receipt_id FROM org_coding j
            WHERE status IN ('opened','accepted') AND submit_pr AND pr_url!='' AND updated_at<=?
            AND id=(SELECT max(id) FROM org_coding WHERE case_id=j.case_id)""",(now,)):
        if not org_coding.applicable(db,job):
            continue
        receipt = org_engineering.summary(db,job["case_id"])
        if (not receipt or not receipt["current"] or receipt["at"]>now or receipt["head"]!=job["head"]
                or receipt["base"]!=job["base"]
                or receipt["draft_pr"]!="open" or receipt["merge"]!="unknown"
                or any(receipt[k]!="passed" for k in org_engineering._LOCAL)):
            continue
        tested += 1
        accepted += job["status"]=="accepted" and receipt["patch_review"]=="approved"
    if tested:
        evidence.append(f"Last verified open PRs · {tested} passed local tests · {accepted} accepted locally")
    return bool(tested)


def snapshot(db, now):
    """Read the caller's snapshot only. No project creation, credentials or remote lookups."""
    if (db.execute("PRAGMA application_id").fetchone()[0]==org_standalone.APPLICATION_ID
            or not org_weekly._table(db,"org_experiments")
            or "url" not in {r[1] for r in db.execute("PRAGMA table_info(org_case_sources)")}):
        return None
    evidence = []

    def plan(priority, why, next_action, measure):
        return dict(priority=priority, why=why, next_action=next_action, measure=measure, evidence=evidence)

    reviewed = _review(db,now)
    if reviewed:
        goal = reviewed["goal"]
        label, action, pivot = _GOALS[goal]
        measure = f"{label} {_goal(reviewed)}"
        met, grade, account = _assessment(reviewed)
        line = f"Case #{reviewed['case_id']} · {label} · {grade}"
        prior = _review(db,now,reviewed)
        prior_met = None
        if prior:
            verdict, comparison, source = _assessment(prior)
            if source==account:
                prior_met = verdict
                line += " · prior "+comparison
        evidence.append(line)
    more_repeats, slower = _support(db,now,evidence)
    pulls = _pulls(db,now,evidence)
    running = db.execute("SELECT * FROM org_experiments WHERE decision IS NULL AND start<=?",(now,)).fetchone()
    active = org_weekly._experiment(db,running,now)
    if active:
        due = active["status"]=="due"
        return plan("Review the experiment" if due else "Track the current test",
                    f"Case #{active['case_id']} " + ("has reached day seven." if due else "is still being measured."),
                    "Check the observed result and save the review." if due else "Collect observations before changing the test.",
                    f"{_GOALS[active['goal']][0]} {_goal(active)}")
    if reviewed:
        if met is None:
            return plan("Fill the measurement gap", "The saved review has no single comparable result.",
                        "Check the target for one reporting account at a time." if goal=="returning_readers" else
                        "Confirm the counting method before running another test.", measure)
        if not met and prior_met is False:
            return plan("Try a different approach", "The last two reviews of this goal missed their targets.",
                        pivot, measure)
    if more_repeats:
        return plan("Investigate repeat questions", "More repeat questions were recorded in the latest seven days.",
                    "Check one repeated question and test a clearer example.", "Extra public questions per case over seven days")
    if slower:
        return plan("Check reply delays", "Mean time to owner verification rose in the latest seven days.",
                    "Trace one slow reply from intake to verification.", "Mean seconds to owner verification over seven days")
    if reviewed:
        if not met:
            return plan("Revise the test", "The observed result missed its target.", action, measure)
        return plan("Check whether the result holds", "The target was met. The cause is still unknown.",
                    "Repeat the test for another seven days with the same measure.", measure)
    if pulls:
        return plan("Check the user outcome", "Release status and user benefit each need evidence beyond local tests.",
                    "Check whether user guidance changes before proposing any docs or website work.",
                    "Reported task completions and attempts on a confirmed release")
    return plan("Test one quickstart", "No reviewed outcome establishes a baseline yet.",
                "Ask one newcomer to try the documented setup and record the first obstacle.",
                "Successful quickstarts in seven days, out of observed attempts")
