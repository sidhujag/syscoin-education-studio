"""Synthetic, signed-in tutorial participation. No live identity, mail or RPC."""
from unittest import TestCase

from studio import cloud_identity, cloud_learning, cloud_readings, org_experiments
from studio import org_learning, org_projects, org_store as store, org_work
from tests import test_org_learning as fixtures
from tests import seeded_roster

WEEK=7*store.DAY
GUIDE="Elige zkSYS Genesis (57057) en el ejemplo. Comprueba el identificador sin conectar una cartera."


def marketing_copy(db,now,text,previous=0):
    draft=org_work.prepare(dict(kind="brief",title="Inicio rápido",body=text,
                               code="",fixture="",revision_of=previous),{})
    sources=cloud_readings.network(db,now,"zksys")["sources"]
    return org_work.save(db,now,store.member(db,"changes"),draft,sources)


def marketing_tutorial(db,now,text):
    """Marketing cites the local network reference. The manager accepts that revision."""
    lead=store.member(db,"editorial")
    project=org_projects.apply(db,lead,now,dict(action="create",id=0,
        title="Revisar inicio rápido",lead_id="changes",body="Distinguir las dos redes.",status="active"))
    work=marketing_copy(db,now,text)
    update=dict(action="update",id=project,title="",lead_id="",body="Listo para revisión.",status="")
    org_projects.apply(db,store.member(db,"changes"),now,update,work_id=work)
    org_projects.apply(db,lead,now,dict(update,status="done",body="Revisión aprobada."))
    return project,work


class Tutorial(TestCase):
    def setUp(self):
        self.trial=trial=fixtures.Onboarding()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.f=f=trial.f
        with store.database(f.path,write=True) as db:
            org_experiments.install(db)
            db.execute("UPDATE org_control SET enabled=1,budget=96")
        controls,self.people=f.viewers[:6],f.viewers[6:]
        self.control=f.invite(controls[0])
        trial.period(controls,self.control,completions=2,resolved=2,returns=1)
        f.now+=WEEK
        # Marketing submits a public tutorial. Only the independently approved
        # revision can match the owner-approved Spanish invitation.
        with store.database(f.path,write=True) as db:
            project,self.work=marketing_tutorial(db,f.now,GUIDE)
            self.assertTrue(org_projects.confirmed(db,project,self.work))
            self.ref=f"project:{project}/work:{self.work}/v:1"

    def next_cohort(self):
        f=self.f
        until=f.now+40*store.DAY
        self.people=[cloud_identity.Principal(f"new{i}@example.invalid","viewer",until,until) for i in range(6)]
        f.s.config.viewers+=tuple(p.email for p in self.people)
        self.invite()

    def invite(self,brief=GUIDE):
        f=self.f
        self.project=f.act(f.a,"invite",email=self.people[0].email,approved=True,
            label="Desarrollo",kind="es-zksys",brief=brief,baseline=self.control)[0]["id"]

    def start(self,metric="return_7d",prior=0):
        p=self.trial.action("editorial","propose",title="Revised network label",
            hypothesis="Readers can pick the intended network.",source="community",subject=self.project,
            metric=metric,method="Name the network and show its chain ID.",tools=[],cases=["Spanish quickstart"],
            minimum=5,threshold=10,consequential=True,artifact=self.ref,prior_id=prior,
            stop_rule="Stop when the network label changes.")
        return self.trial.action("coordinator","start",p,reviewers=["protocol-research","engineering-tools"])

    def read(self,item):
        with store.database(self.f.path) as db:
            return org_learning.get(db,self.f.now,item["id"])

    def confirm(self,user):
        self.f.submit(user,"confirm_tutorial",scope=self.f.member(user)["tutorial"]["scope"],confirmed=True)

    def run_window(self,n=5,returns=3):
        f=self.f
        for i,user in enumerate(self.people):
            if i:
                f.invite(user,self.project)
            f.submit(user,"join",consent=True)
            if i>=6-n:
                self.confirm(user)
            f.submit(user,"attempt")
            f.submit(user,"outcome",step="network" if i==1 else "completed")
        f.now+=WEEK
        for user in self.people[:returns]:
            f.submit(user,"return",confirmed=True)
        f.now+=WEEK
        seeded_roster.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            org_learning.tick(db,f.now)

    def test_only_confirmed_readers_count_on_each_registered_measure(self):
        self.invite()
        visits=self.start()
        setup=self.start("onboarding_completion")
        self.assertEqual(visits["exposure"]["status"],"pending")
        self.run_window()
        for item,whole,paired in ((visits,3,2),(setup,5,4)):
            row=self.read(item)
            self.assertEqual((row["observed"]["numerator"],row["observed"]["denominator"]),(whole,6))
            self.assertEqual(row["exposure"],dict(revision=1,method_version=1,kind="es-zksys",status="observed",
                metric=item["metric"],confirmed=5,numerator=paired,denominator=5))
            self.assertEqual(cloud_learning._study(row)["exposure"],row["exposure"])
            self.assertNotIn(self.people[1].email,str(row))
            self.assertNotIn(GUIDE,str(row))
        self.f.submit(self.people[1],"withdraw")
        seeded_roster.init(self.f.path,self.f.now)
        for item in visits,setup:
            self.assertNotIn("exposure",self.read(item))
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_tutorial_readings").fetchone()[0],8)

    def test_optional_per_person_preregistration_before_action_or_consent_only(self):
        f=self.f
        self.invite()
        a,b,c,d=self.people[:4]
        self.assertNotIn("tutorial",f.member(a))
        f.submit(a,"join",consent=True)
        self.assertNotIn("tutorial",f.member(a))
        active=self.start()
        first=f.member(a)["tutorial"]["scope"]
        self.start("onboarding_completion")
        current=f.member(a)["tutorial"]["scope"]
        self.assertNotEqual(first,current)
        member=f.member(a)
        for other in b,f.a:
            with self.assertRaises(PermissionError):
                f.act(other,"confirm_tutorial",member,scope=current,confirmed=True)
        for token,confirmed in ((first,True),(current,False)):
            with self.assertRaises(store.Conflict):
                f.submit(a,"confirm_tutorial",scope=token,confirmed=confirmed)
        public=f.read(f.a)
        self.confirm(a)
        self.assertEqual(public,f.read(f.a))
        self.assertNotIn("tutorial",str(public))
        self.assertFalse(f.member(a)["first_action"])
        self.assertEqual(f.member(a)["tutorial"],{"confirmed":True})
        with self.assertRaises(store.Conflict):
            f.submit(a,"confirm_tutorial",scope=current,confirmed=True)
        for person,op in ((b,"attempt"),(c,"question")):
            f.invite(person,self.project)
            f.submit(person,"join",consent=True)
            scope=f.member(person)["tutorial"]["scope"]
            with self.assertRaises(store.Conflict):
                f.submit(person,"confirm_tutorial",scope=current,confirmed=True)
            f.submit(person,op,**({"body":"¿Dónde empiezo?"} if op=="question" else {}))
            self.assertNotIn("tutorial",f.member(person))
            with self.assertRaises(store.Conflict):
                f.submit(person,"confirm_tutorial",scope=scope,confirmed=True)
        f.invite(d,self.project)
        self.assertEqual(f.submit(d,"decline"),[])
        f.now+=WEEK
        with self.assertRaises(store.Conflict):
            f.submit(a,"return",confirmed=True)
        f.now+=WEEK
        self.assertEqual(self.read(active)["exposure"]["status"],"inconclusive")
        f.act(f.a,"revoke",f.member(a))
        with store.database(f.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_tutorial_readings").fetchone())

    def test_nonmatching_public_text_and_small_reader_group(self):
        f=self.f
        self.invite(GUIDE+" Otra instrucción.")
        study=self.start()
        f.submit(self.people[0],"join",consent=True)
        self.assertNotIn("tutorial",f.member(self.people[0]))
        self.assertNotIn("exposure",self.read(study))
        self.trial.action("owner","stop_study",study,reason="Unrelated public invitation.")
        f.now+=1
        self.invite()
        study=self.start()
        self.run_window(n=4,returns=5)
        row=self.read(study)
        self.assertTrue(row["complete"])
        self.assertEqual(row["observed"]["denominator"],6)
        self.assertEqual(row["exposure"],dict(status="inconclusive",kind="es-zksys",revision=1,
                                             method_version=1,metric="return_7d"))

    def test_replacement_even_with_identical_copy_invalidates_open_scope(self):
        self.invite()
        f=self.f
        a,b=self.people[:2]
        for index,user in enumerate((a,b)):
            if index:
                f.invite(user,self.project)
            f.submit(user,"join",consent=True)
        study=self.start()
        self.confirm(a)
        scope=f.member(b)["tutorial"]["scope"]
        with store.database(f.path,write=True) as db:
            marketing_copy(db,f.now,GUIDE,self.work)
        seeded_roster.init(f.path,f.now)
        self.assertNotIn("tutorial",f.member(a))
        self.assertNotIn("tutorial",f.member(b))
        with self.assertRaises(store.Conflict):
            f.submit(b,"confirm_tutorial",scope=scope,confirmed=True)
        self.assertNotIn("exposure",self.read(study))

    def keep(self,study):
        row=self.read(study)
        for actor in row["assigned_reviewers"]:
            row=self.trial.action(actor,"review",row,decision="verify",receipt=row["receipt"],
                evidence_ref="recount-"+actor,reason="Counted recorded activity in each window.")
        return self.trial.action("coordinator","decide",row,**fixtures.LEARN)

    def test_successor_uses_exact_method_and_withdrawal_cascades(self):
        from tests import test_org_experiments as agents
        f=self.f
        self.invite()
        study=self.start()
        self.run_window(n=6,returns=5)
        first=self.keep(study)
        self.assertTrue(first["shared"])
        old=self.people[0]
        self.next_cohort()
        seeded_roster.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            actor=store.member(db,"operations")
            ctx=agents.packet(db,f.now,actor["id"])[0]
            method=next(m for m in ctx["experiments"]["methods"] if m["id"]==first["id"])
            self.assertIn(self.project,method["subjects"])
            reuse=dict(action="reuse",prior_id=method["id"],subject=self.project,budget_micros=None)
            self.assertIn("proposed",org_experiments.apply(db,actor,f.now,ctx,dict(study=reuse)))
            proposal=org_learning.view(db,f.now)[0]
        second=self.trial.action("coordinator","start",proposal,reviewers=["protocol-research","engineering-tools"])
        self.assertEqual(second["method_digest"],first["method_digest"])
        self.assertNotIn("prior",second["exposure"])
        self.run_window(n=5,returns=1)
        row=self.read(second)
        self.assertFalse(row["meets_threshold"])
        self.assertEqual(row["exposure"]["prior"],dict(study=first["id"],method_version=1,
                                                       numerator=5,denominator=6))
        self.assertEqual(row["exposure"]["numerator"],0)
        self.assertFalse(row["verified"])
        f.submit(old,"withdraw")
        seeded_roster.init(f.path,f.now)
        for item in first,second:
            self.assertNotIn("exposure",self.read(item))
            self.assertTrue(self.read(item)["withdrawn"])

    def test_verified_studio_guide_requires_adoption_and_disappears_on_withdrawal(self):
        from studio import org_guides
        f=self.f
        def guide(op):
            new=op=="share_studio"
            card=dict(action=op,id=0 if new else 1,revision=0 if new else 1,source_note=0,
                      summary=GUIDE,title="Guía de red",url="https://docs.example.invalid/zk",example="")
            with store.database(f.path,write=True) as db:
                result=org_guides.apply(db,store.member(db,"changes"),{},dict(guide=card),f.now)
                self.assertNotIsInstance(result,store.Held,result)
        guide("share_studio")
        self.ref="guide:1/v:1"
        self.invite()
        original=self.start()
        self.assertNotIn("exposure",original)
        self.run_window(n=0,returns=5)
        approved=self.keep(original)
        self.next_cohort()
        current=self.start(prior=approved["id"])
        self.assertEqual(current["exposure"]["revision"],1)
        f.submit(self.people[0],"join",consent=True)
        self.confirm(self.people[0])
        guide("withdraw")
        seeded_roster.init(f.path,f.now)
        self.assertNotIn("exposure",self.read(current))
        self.assertTrue(self.read(current)["withdrawn"])
