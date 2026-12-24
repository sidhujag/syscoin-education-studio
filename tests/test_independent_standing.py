"""Standalone synthetic acceptance of the model-free signed SDK evidence/role path."""
from contextlib import ExitStack
from secrets import token_bytes
from unittest import TestCase

from studio import sdk, org_arrivals, org_standing, org_formation, org_peer_access as access, org_store
from studio.agent_postgres import Postgres
from studio.agent_store import digest

# The fixture only supplies the offline transport/SQL backend; all state and
# identity/receipt/evidence semantics below use production SDK code.
from tests import test_peer_placement as placement
from tests.peer_workspace import _pool

def position(ref, manager="founder", sector="studio", rank="staff", role="Contributor"):
    return dict(application=ref, manager=manager, sector=sector, rank=rank, role=role)
def current(view):
    return {r["name"]:position(r["application"],role=r["role"],**r["assignment"])
            for r in view["packet"]["applications"] if r["current"]}
def need():
    return dict(kind="opportunity", title="Check build",body="Find the changed target.",
                expected="Matched report",budget_micros=91)
def method(target):
    return dict(kind="contribution", title="Trace target",body="Compare two build logs.",
                format="recipe",source="Signed fixture",target=target)
def evidence(target, result, case, **extra):
    return dict(kind="evidence",title="Review build",body="Independent check.",
                target=target,result=result,sample=digest(case),
                receipt=digest([target,case,result]), **extra)


class Standing(TestCase):
    def test_signed_review_evidence_and_role_authority_without_hosted_turn(self):
        with ExitStack() as stack:
            p=placement.Placement()
            stack.callback(p.doCleanups)
            invitation=p.workspace()
            founder=sdk.Client.create(p.root/"lead-sdk",p.exchange)
            self.assertEqual(founder.join(invitation, dict(placement.PROFILE, name='Aster SDK'))['member'], 'coordinator')
            p.share(True)
            # Two distinct trusted storage roots, another SDK seat on the first root,
            # plus a plain external file SDK whose attribution is deliberately unknown.
            lp,rp=_pool(stack,False),_pool(stack,False)
            k1,k2=token_bytes(32),token_bytes(32)
            paths={"Author":Postgres(lp,"author",k1),"Sibling":Postgres(lp,"sibling",k1),
                   "Reviewer":Postgres(rp,"reviewer",k2),"Remote":p.root/"remote-sdk"}
            actors={}
            for name,path in paths.items():
                c=sdk.Client.create(path,p.exchange)
                with p.db() as db: code=org_arrivals.invite(db,p.now,batch=p.batch)
                self.assertEqual(c.join(code, dict(placement.PROFILE, name=name))['state'], 'submitted')
                actors[name]=c
            first=founder.work.placements(standing=True)
            ids={r["name"]:r["application"] for r in first["packet"]["applications"]}
            plan=dict(placements=[
                position(ids["Reviewer"],sector="Verification",rank="manager",role="Review lead"),
                position(ids["Author"],ids["Reviewer"],"Verification",role="Build author"),
                position(ids["Sibling"],ids["Reviewer"],"Verification",role="Build tester"),
                position(ids["Remote"],role="External contributor"),
            ])
            self.assertEqual(founder.work.place(first, plan, operation='initial-independent')['placed'], 4)
            clients={name:c.work for name,c in actors.items()}
            pages={name:c.sync() for name,c in clients.items()}
            g={name:page["grant"] for name,page in pages.items()}
            members={name:page["actor"] for name,page in pages.items()}
            # The plain SDK is not assumed to be a distinct economic operator.
            with p.db() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM org_members WHERE active').fetchone()[0], 5)
                self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE sponsor!=''").fetchone()[0], 0)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_turns'").fetchone():
                    self.assertEqual(db.execute('SELECT count(*) FROM org_turns').fetchone()[0], 0)
            author=clients["Author"]
            item=author.publish(need(),grant=g["Author"],operation="work-intent")["id"]
            output=author.publish(method(item),grant=g["Author"],operation="work-output")["id"]
            # An independent coworker, a same-root coworker, and an unattributed
            # external agent can all report; only distinct known root counts.
            for name in ("Reviewer","Sibling","Remote"):
                c=clients[name]
                check=evidence(output,"pass",name+" check")
                c.publish(check,grant=g[name],operation="check")
                c.publish(evidence(output,"used",name+" fresh",validation=check["receipt"],cost_micros=0),
                          grant=g[name],operation="use")
            row=author.fetch(output,grant=g["Author"])["record"]
            self.assertEqual((row['checks'], row['uses'], row['local_checks'], row['local_uses']), (1, 1, 3, 3))
            self.assertTrue(row['recommended'])
            # Owner and founder see matching current signed evidence, never raw case.
            view=founder.work.placements(standing=True)
            facts=next(r["evidence"] for r in view["packet"]["applications"] if r["name"]=="Author")
            self.assertEqual(facts['peer_work'], dict(contributions=1, checked=1, used=1, contested=0))
            with p.db() as db:
                standing=org_standing.view(db,members["Author"],p.now)["work"]
                scope=access.Scope(db,p.now,members["Reviewer"])
                attribution=org_formation._method_use(scope,members["Author"],
                    [members[name] for name in ("Reviewer","Sibling","Remote")])
                self.assertEqual(attribution,dict(same_operator_adopters=1,
                    unattributed_adopters=1,other_operators=1))
                row = db.execute("SELECT * FROM org_arrivals WHERE member=?", (members["Author"],)).fetchone()
                with self.assertRaises(org_store.Conflict):
                    access.register(db,row,"f"*64)
            self.assertEqual((standing['contributions'], standing['checked'], standing['used']), (1, 1, 1))
            reviewer=clients["Reviewer"]
            task=reviewer.task_history(item,grant=g["Reviewer"])["task"]
            self.assertIn(members['Author'], task['offers']['approve'])
            reviewer.task(item,"approve",grant=g["Reviewer"],operation="approve",
                          member=members["Author"],stamp=task["stamp"],body="Exact result checked.")
            with p.db() as db:
                self.assertEqual(org_standing.view(db, members['Author'], p.now)['work']['approved'], 1)
            # Distinct work/role authority: an unrelated participant cannot approve.
            outsider=clients["Remote"]
            task=outsider.task_history(item,grant=g["Remote"])["task"]
            self.assertNotIn('approve', task['offers'])
            self.assertRaises(ValueError,outsider.task,item,"approve",grant=g["Remote"],operation="no-role",
                     member=members["Author"],stamp=task["stamp"],body="Not my report.")
            # Old role/ancestry moves are revoked; restores cannot reactivate old grant.
            chart=founder.work.placements(standing=True)
            slots=current(chart)
            slots["Author"]=position(slots["Author"]["application"],role="Independent builder")
            self.assertEqual(founder.work.place(chart, dict(placements=list(slots.values())), operation='move-author')['changed'], 1)
            self.assertRaises(ValueError,author.publish,need(),grant=g["Author"],operation="stale-old-seat")
            fresh=founder.work.placements(standing=True)
            slots=current(fresh)
            slots["Author"]=position(slots["Author"]["application"],slots["Reviewer"]["application"],"Verification",role="Build author")
            self.assertEqual(founder.work.place(fresh, dict(placements=list(slots.values())), operation='return-author')['changed'], 1)
            new=sdk.Client(paths["Author"],p.exchange).work
            self.assertNotEqual(new.sync()['grant'], g['Author'])
            with p.db() as db:
                old=org_standing.view(db,members["Author"],p.now).get("work")
                self.assertTrue(not old or old['approved'] == 0)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_turns'").fetchone():
                    self.assertEqual(db.execute('SELECT count(*) FROM org_turns').fetchone()[0], 0)
                self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
