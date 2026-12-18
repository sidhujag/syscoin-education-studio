"""One offline revision for the onboarding rehearsal. No public GitHub writer."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import quote

from studio import (cloud_ci, cloud_github, cloud_pull, org_ci_followup, org_coding,
                    org_engineering as eng, org_grants, org_patch, org_store as store)

TERMS = "One local onboarding draft and one fast-forward on that same draft after failed CI and independent review."
BUNDLE = "draft-revision.bundle"


def _require(ok, reason):
    if not ok:
        raise eng.Refused(reason)


def _git(path, *args, data=None):
    return org_patch._git(path, *args, data=data).decode().strip()


def _task(db, job):
    return db.execute("""SELECT d.*,j.repo,j.registration,j.branch,j.base,j.patch,j.epoch,j.engineer_id,
            f.authority,f.proposal FROM org_drafts d JOIN org_coding j ON j.id=d.job
            JOIN org_ci_followups f ON f.job=d.job WHERE d.job=?""", (job,)).fetchone()


def _scope(db, task):
    fields = ("job","repo","base","registration","epoch","engineer_id","branch","binding","scope",
              "grant_id","grant_revision","authority")
    return store.compact([store.settings(db)["goal"], *[task[k] for k in fields]])


def arm(db, job, now):
    """Pin one explicit standing allowance before the original draft is built."""
    task = _task(db, job)
    grant = task and org_grants.find(db, now, task["engineer_id"], "draft_pr", task["repo"])
    _require(grant and grant["id"] == task["grant_id"] and grant["evidence"] == TERMS
             and grant["day_limit"] == 2 and task["state"] == "waiting" and not task["number"],
             "The original assignment needs an explicit two-operation rehearsal grant.")
    db.execute("""CREATE TABLE pilot_draft_revision(
        job INTEGER PRIMARY KEY REFERENCES org_drafts(job), scope TEXT NOT NULL,
        claim INTEGER UNIQUE REFERENCES org_grant_claims(id), plan TEXT, receipt TEXT)""")
    db.execute("INSERT INTO pilot_draft_revision(job,scope) VALUES(?,?)", (job, _scope(db, task)))


class Revision:
    """Compare, reserve and fast-forward once. Every later attempt is inspection only."""

    def __init__(self, swarm, peer, reader, job, check, test, clock):
        self.swarm, self.peer, self.reader, self.job = swarm, peer, reader, job
        self.check, self.test, self.clock = check, test, clock
        self.out = Path(swarm.db_path).parent

    def _approval(self, db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='pilot_draft_revision'").fetchone():
            row = db.execute("SELECT * FROM pilot_draft_revision WHERE job=?", (self.job,)).fetchone()
            if row:
                return row
        raise eng.Refused("No standing approval for this draft.")

    def _current(self, db):
        now = self.clock()
        row = self._approval(db)
        task = _task(db, self.job)
        _require(task and _scope(db, task) == row["scope"] and task["number"] and task["state"] == "draft"
                 and cloud_pull._valid(db, self.swarm, now, task) and cloud_pull._permitted(db, now, task)
                 and task["proposal"] and org_ci_followup.current(db, task["proposal"], now),
                 "Review the current draft, repository, both permissions and CI evidence.")
        repair = db.execute("""SELECT j.* FROM org_patch_proposals p JOIN org_coding j ON j.id=p.job
            WHERE p.id=? AND p.grant_id=? AND p.decision='approve' AND p.case_id=j.case_id
              AND p.actor=? AND j.engineer_id=p.actor AND p.reviewer!=p.actor
              AND j.status='ready' AND NOT j.submit_pr AND j.pr_url=''""",
            (task["proposal"], task["authority"], task["engineer_id"])).fetchone()
        _require(repair and all(repair[k] == task[k] for k in ("repo","base","registration","epoch"))
                 and org_coding.applicable(db, repair)
                 and org_coding.verified_delivery(db, repair["case_id"], now, job_id=repair["id"]),
                 "No current independently reviewed private repair.")
        if row["plan"]:
            plan = json.loads(row["plan"])
            _require((task["number"], task["head"], repair["head"]) ==
                     (plan["number"], plan["original_head"], plan["private_head"]),
                     "The approved commits changed.")
        return dict(task), dict(repair)

    def _guard(self, write=False, *, starting=False):
        _require(not write, "Only read-only provider checks are supported.")
        with store.database(self.swarm.db_path) as db:
            self._current(db)

    @contextmanager
    def _permission(self):
        # A local ref swap takes no network calls. Serialize this final check with
        # Stop or withdrawal and release the writer before running compatibility.
        with store.database(self.swarm.db_path, write=True) as db:
            self._current(db)
            claim = self._approval(db)["claim"]
            _require(org_grants.current(db, self.clock(), claim), "Revision authority was withdrawn.")
            yield

    def _observe(self, task):
        # Same guarded reader, App identity and full pagination rules as the original draft.
        entry, request = self.reader._scope(task, self._guard)
        report = self.reader.observe(task, self._guard)
        for branch, expected in ((entry["branch"],task["base"]), (task["branch"],task["head"])):
            tip = request("/git/ref/heads/" + quote(branch, safe="/"))["object"]
            _require(tip["type"] == "commit" and tip["sha"] == expected, "The draft or base ref moved.")
        latest = request("/pulls/" + str(task["number"]))
        self.reader._verify(task, entry, latest)
        _require(report and report["status"] == "draft" and latest["draft"] is True
                 and latest["state"] == "open" and latest["base"]["sha"] == task["base"],
                 "The reviewed draft is no longer open on the approved base.")
        return report

    def _prepare(self, task, repair):
        """The private job used the original base. Reuse its tree on top of the failed draft."""
        work = self.out/"reviewed-revision"
        work.mkdir()
        _git(work,"init","--quiet","--template=","--object-format=sha1")
        for name, job in (("proposal", task), ("private-repair", repair)):
            loaded = _git(work,"bundle","unbundle",str(self.out/(name + ".bundle")))
            _require(loaded == job["head"]+" HEAD" and
                     _git(work,"show","-s","--format=%P",job["head"]) == task["base"],
                     "The supplied Git objects do not match the tested jobs.")
        tree = _git(work,"rev-parse",repair["head"]+"^{tree}")
        head = _git(work,"commit-tree",tree,"-p",task["head"],"-m","Preserve imported decimal chain IDs")
        _git(work,"update-ref","--no-deref","HEAD",head)
        patch = eng._diff(work,task["base"],head)
        _require(patch == repair["patch"].encode(), "The proposed tree differs from the private repair.")
        checks = cloud_ci.run(work, task["base"], head, [self.test], [], self.out/"revision-logs", self._guard)
        _require(set(checks) == set(eng._LOCAL) and all(v["status"] == "passed" for v in checks.values()),
                 "Fresh verification of the new commit failed.")
        bundle = self.out/BUNDLE
        _git(work,"bundle","create",str(bundle),"HEAD")
        return dict(repo=task["repo"], registration=task["registration"], branch=task["branch"], base=task["base"],
                    number=task["number"], grant_id=task["grant_id"], grant_revision=task["grant_revision"],
                    original_head=task["head"], private_head=repair["head"], tree=tree, head=head,
                    bundle=BUNDLE, bundle_sha256=sha256(bundle.read_bytes()).hexdigest(),
                    patch_sha256=sha256(patch).hexdigest(), checks=checks, required=self.check,
                    source_sha256=sha256(org_patch._git(work,"show",head+":sample.py")).hexdigest(),
                    original_ci_sha256=self.peer.check_digest, original_run=self.peer.runs[0])

    def deliver(self):
        with store.database(self.swarm.db_path) as db:
            if self._approval(db)["claim"]:
                return  # A missing acknowledgement is never permission to try the update again.
            task, repair = self._current(db)
        plan = self._prepare(task, repair)
        failure = self._observe(task)
        proof = self.peer.search.ci
        _require(failure.get("_failed_base") == task["base"] and failure["ci"] == "failed"
                 and failure["failed"] == [self.check] and proof["head"] == task["head"]
                 and proof["log_sha256"] == sha256(self.peer.check["log"].encode()).hexdigest(),
                 "The exact failure must still be current.")
        with store.database(self.swarm.db_path, write=True) as db:
            latest, candidate = self._current(db)
            _require((latest, candidate) == (task, repair), "The review changed during testing.")
            request = f"pilot-revision-{task['job']}-{task['number']}"
            claim = org_grants.claim(db, self.clock(), task["engineer_id"], "draft_pr", task["repo"],
                                     request, evidence=plan["head"], grant_id=task["grant_id"])
            _require(claim, "The one revision allowance was spent or withdrawn.")
            plan.update(claim=claim, request_id=request)
            db.execute("UPDATE pilot_draft_revision SET claim=?,plan=? WHERE job=?",
                       (claim, store.compact(plan), self.job))
        # The durable claim precedes the only write, including a crash before acknowledgement.
        try:
            self.peer.advance(task, plan, self.out/BUNDLE, self._permission)
        except (OSError, eng.Refused):
            with store.database(self.swarm.db_path, write=True) as db:
                org_grants.finish(db, self.clock(), claim, "unknown")

    def confirm(self):
        """Require fresh CI on the actual successor, even if delivery had a positive reply."""
        with store.database(self.swarm.db_path) as db:
            row = self._approval(db)
            if row["receipt"]:
                return json.loads(row["receipt"])
            _require(row["claim"], "Missing revision attempt.")
            plan = json.loads(row["plan"])
        try:
            with store.database(self.swarm.db_path) as db:
                task, _ = self._current(db)
            result = self._observe(dict(task, head=plan["head"]))
            check = self.peer.check
            run = self.peer.runs[-1]
            _require(result["ci"] == "passed" and not result["failed"]
                     and run["id"] != plan["original_run"]["id"] and run["head_sha"] == plan["head"]
                     and check["status"] == "success" and check["source_sha256"] == plan["source_sha256"],
                     "The updated draft has no complete passing CI evidence.")
            receipt = dict(plan, state="verified", draft=result, compatibility=check, checked_at=self.clock(),
                           ci_sha256=self.peer.check_digest, check_run=run, updates=list(self.peer.updates))
            with store.database(self.swarm.db_path, write=True) as db:
                self._current(db)
                _require(org_grants.finish(db, self.clock(), plan["claim"], "succeeded",
                        spent_micros=0, receipt=f"pull-{plan['number']}-{plan['head']}"), "Already resolved.")
                db.execute("UPDATE pilot_draft_revision SET receipt=? WHERE job=?", (store.compact(receipt),self.job))
            return receipt
        except (OSError, eng.Refused):
            with store.database(self.swarm.db_path, write=True) as db:
                org_grants.finish(db, self.clock(), plan["claim"], "unknown")
            return dict(plan, state="unconfirmed", updates=list(self.peer.updates),
                        draft=dict(number=plan["number"], head=None, status="unknown", ci="unknown",
                                   unconfirmed=True, failed=[]))
