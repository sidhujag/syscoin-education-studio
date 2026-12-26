"""Exact local developer-attestation fixture. No hosted cognition or service claims."""
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from time import monotonic_ns
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from scripts import developer_sample
from studio import catalog, cloud_identity, developer_evidence, org_community, org_developers, org_learning, org_projects, org_store as store, org_work
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace

OBJECTIVE = "Increase the number of developers who successfully build and return to a zkSYS sample."
CONTROL = "Build the sample on the test network. Diagnose the second RPC batch with the original app."
GUIDE = ("Build the sample on zkSYS Genesis (57057), not Tanenbaum NEVM (5700). "
         "Diagnose the second RPC batch with the original app.")
MANAGER = "developer-experiments"
AUTHOR = "zksys-lab"
WEEK = 7 * store.DAY


class HistoricalDeveloper:
    """Test exact invitation, consent, local sample artifact and historical credit records."""

    def __init__(self, testcase, directory, objective=OBJECTIVE, budget=96):
        self.directory = Path(directory)
        self.testcase=testcase
        self.now = 1_800_000_000
        self.path=seeded_roster.init(testcase,self.now)
        self.secret = Ed25519PrivateKey.generate()
        self.public = developer_sample.public_key(self.secret)
        self.owner = self.principal("owner", "owner")
        self.people = [self.principal(f"viewer{i}") for i in range(20)]
        self.config = SimpleNamespace(owner=self.owner.email, viewers=tuple(v.email for v in self.people))
        self.runs, self.moves, self.decisions = [], [], []
        self.counts = dict(invitations=0, consents=0, witnessed_runs=0, owner_cost_reports=0, withdrawals=0)
        self.artifact = self.reused = None
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET goal=%s,budget=%s",(objective,budget))
        self.restart(cold=False)

    def principal(self, name, role="viewer"):
        deadline = self.now + 90 * store.DAY
        return cloud_identity.Principal(name+"@example.invalid", role, deadline, deadline)

    def restart(self, *, cold=True):
        if cold:
            previous=self.path
            self.path=reopen_workspace(self.testcase,previous)
            previous.pool.close()
        self.swarm = SimpleNamespace(
            db_path=self.path,
            catalog=catalog._load_catalog(Path(__file__).resolve().parents[1]/"sources"),
            org_community_viewers=lambda: self.config.viewers)
        self.service = SimpleNamespace(swarm=self.swarm, config=self.config)

    def approved_brief(self, guide=GUIDE, approval="Verified both IDs in the pinned guide."):
        # Ordinary project handoff and explicit approval of a precise work revision.
        with store.database(self.path, write=True) as db:
            lead, author = store.member(db, MANAGER), store.member(db, AUTHOR)
            project = org_projects.apply(db, lead, self.now, dict(action="create", id=0,
                title="zkSYS Genesis sample", body="Make network selection explicit.",
                lead_id=AUTHOR, status="active"))
            copy = org_work.prepare(dict(kind="brief", title="Choose the sample chain", body=guide,
                                         code="", fixture="", revision_of=0), {})
            source = self.swarm.catalog["network-status"]
            work = org_work.save(db, self.now, author, copy, [dict(title=source["title"], url=source["url"])])
            update = dict(action="update", id=project, title="", body="Please check the label.", status="", lead_id="")
            org_projects.apply(db, author, self.now, update, work_id=work)
            org_projects.apply(db, lead, self.now, dict(update, status="done", body=approval))
            if not org_projects.confirmed(db, project, work):
                raise RuntimeError("The original brief was not approved.")
            self.artifact = f"project:{project}/work:{work}/v:1"

    def projects(self, person):
        return org_community.route(self.service, person, now=self.now)["projects"]

    def member(self, person):
        return self.projects(person)[0]["members"][0]

    def send(self, person, action, **data):
        if action != "invite" and "member" not in data:
            member = self.member(person)
            data.update(member=member["id"], revision=member["revision"])
        data.setdefault("request_id", uuid4().hex)
        return org_community.route(self.service, person, dict(action=action, **data), now=self.now)["projects"]

    def enroll(self, people, brief=CONTROL, baseline=None):
        project = None
        for person in people:
            invitation = dict(project=project) if project else dict(kind=org_developers.KIND, label="Offline zkSYS",
                          baseline=baseline, brief=brief, observer=self.public)
            self.send(self.owner, "invite", approved=True, email=person.email, **invitation)
            self.counts["invitations"] += 1
            project = self.projects(person)[0]["id"]
            self.send(person, "join", consent=True, developer_consent=True)
            self.counts["consents"] += 1
        return project

    def execute(self, person, chain=developer_evidence.GENESIS):
        challenge = self.member(person)["developer"]["challenge"]
        first, later = developer_evidence.split(challenge)
        app = self.directory / (first + ".pyz")
        if not later:
            developer_sample.build(app, challenge, chain)
        _, digest, output = developer_sample.execute(app, challenge)
        diagnosis = output["results"][-1]["status"] if later else ""
        receipt = developer_sample.witness(self.secret, app, challenge, human_present=True,
                                            diagnosis=diagnosis, clock=lambda: self.now)
        verified = developer_evidence.verified(self.public, challenge, receipt)
        if verified["artifact"] != digest:
            raise RuntimeError("Inconsistent local runs.")
        self.runs.append(dict(verified, sample=app.name, output=output, observation=receipt))
        self.counts["witnessed_runs"] += 1
        return receipt

    def exercise(self, start, people, networks, returning):
        # The fixture specifies choices and participation. The app and verifier determine all results.
        self.now = start + store.DAY
        self.restart()
        for user, chain in zip(people, networks, strict=True):
            self.send(user, "developer_result", receipt=self.execute(user, chain))
        self.now += store.DAY
        self.restart()
        for user in returning:
            self.send(user, "developer_result", receipt=self.execute(user))
        self.now = start + 2*WEEK
        self.restart()

    def study(self, number):
        with store.database(self.path) as db:
            rows = [r for r in org_learning.view(db, self.now) if r["id"] == number]
            return rows[0] if rows else {}
