"""Signed-in human roles, synthetic clock, disposable workspace. No service connections."""
import asyncio
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from studio import cloud_briefing, cloud_identity, cloud_view, org_cases, org_community as human, org_store as store
from tests import seeded_roster


class Community(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        self.now=self.start=1800000000
        self.path=seeded_roster.init(self,self.now)
        self.a=cloud_identity.Principal("owner@example.invalid","owner",self.now+3600,self.now+300)
        self.viewers=[cloud_identity.Principal(f"v{i}@example.invalid","viewer",self.now+3600,self.now+300)
                      for i in range(8)]
        self.b,self.c=self.viewers[:2]
        self.s=SimpleNamespace(swarm=SimpleNamespace(db_path=self.path),
                 config=SimpleNamespace(owner=self.a.email,viewers=tuple(p.email for p in self.viewers)))

    def read(self,user):
        return human.route(self.s,user,now=self.now)["projects"]

    def metrics(self):
        with store.database(self.path) as db:
            return {k["metric"]:k for k in human.evidence(db,self.now)}

    def act(self,user,op,member=None,**data):
        if member is not None:
            data.update(member=member["id"],revision=member["revision"])
        data.setdefault("request_id",uuid4().hex)
        payload=dict(data,action=op)
        result=human.route(self.s,user,payload,now=self.now)
        # A lost response followed by the very same request cannot repeat the effect.
        self.assertEqual(result,human.route(self.s,user,payload,now=self.now))
        return result["projects"]

    def invite(self,user,project=None,**extra):
        if not project:
            extra.update(label="Prueba voluntaria",brief="Usa solo datos públicos.")
            extra.setdefault("kind","general")
        return self.act(self.a,"invite",email=user.email,approved=True,project=project,**extra)[0]["id"]

    def member(self,user):
        return self.read(user)[0]["members"][0]

    def submit(self,user,op,**data):
        return self.act(user,op,self.member(user),**data)

    def empty_state(self):
        from tests.native_signed_checks import schema, stored_text
        with store.database(self.path) as db:
            # Current native Community relations are eagerly installed; an
            # unauthorized action must still leave every existing row and
            # relation unchanged, rather than creating a project or receipt.
            self.assertTrue(human.installed(db))
            for table in ("org_community_projects","org_community_members",
                          "org_community_posts","org_community_changes"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone())
            return schema(db),stored_text(db)

    def test_disabled_roles_decline_and_individual_authority(self):
        before=self.empty_state()
        self.assertEqual(self.read(self.b),[])
        self.assertEqual(self.metrics(),{})
        with self.assertRaises(PermissionError):
            self.act(self.a,"invite",approved=True,email="unknown@example.invalid")
        with self.assertRaises(PermissionError):
            self.act(self.b,"invite",approved=True,email=self.c.email)
        self.assertEqual(self.empty_state(),before)
        project=self.invite(self.b)
        self.assertEqual(self.read(self.c),[])
        entry=self.member(self.b)
        with self.assertRaises(PermissionError):
            self.act(self.c,"join",entry,consent=True)
        with self.assertRaises(ValueError):
            self.act(self.b,"join",entry,consent=False)
        with self.assertRaises(PermissionError):
            self.act(self.b,"question",entry,body="Did not consent")
        self.assertEqual(self.submit(self.b,"decline"),[])
        self.assertEqual(self.metrics(),{})
        with self.assertRaises(store.Conflict):
            self.invite(self.b,project)
        with self.assertRaises(store.Conflict):
            self.act(self.b,"join",entry,consent=True)
        self.assertEqual(self.read(self.a)[0]["members"][0]["state"],"declined")

    def test_project_posts_are_grouped_only_for_authorized_invitations(self):
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only
        project=self.invite(self.b,kind="general")
        for person in self.viewers[1:6]:
            self.invite(person,project)
        for i,person in enumerate(self.viewers[:5]):
            self.submit(person,"join",consent=True)
            self.submit(person,"proposal",body=f"Private first suggestion {i}")
            self.submit(person,"proposal",body=f"Private newest suggestion {i}")
        self.submit(self.viewers[4],"withdraw")
        self.now+=1
        other=self.invite(self.viewers[6],kind="general")
        self.submit(self.viewers[6],"join",consent=True)
        self.submit(self.viewers[6],"proposal",body="Separate invitation only.")
        def read(user,count):
            with trace_statements() as statements:
                result=self.read(user)
            assert_read_only(statements)
            posts=[q for q in statements if "FROM org_community_posts WHERE author" in q]
            self.assertEqual(len(posts),count)
            member_reads=[q for q in statements if "FROM org_community_members" in q]
            if user.role=="owner":
                self.assertEqual(len(member_reads),1,"The current owner projects share a member read")
                self.assertIn("project=ANY(%s::text[])",member_reads[0])
            else:
                self.assertEqual(len(member_reads),1,"One exact viewer membership lookup")
                self.assertIn("m.project=wanted.project AND m.identity=wanted.identity",member_reads[0])
                self.assertIn("m.state IN ('active','invited')",member_reads[0])
            return result
        report={p["id"]:p for p in read(self.a,1)}
        self.assertEqual(set(report),{project,other})
        # Standalone evidence batches exact aggregate fields in its snapshot.
        with trace_statements() as statements, store.database(self.path) as db:
            evidence=human.evidence(db,self.now)
        assert_read_only(statements)
        direct=[q for q in statements if "FROM org_community_members WHERE project=" in q]
        self.assertEqual(len(direct),1)
        self.assertIn("project=ANY(%s::text[])",direct[0])
        self.assertIn("SELECT project,state,updated,first_action,returned",direct[0])
        for key,p in report.items():
            self.assertEqual(p["evidence"],[row for row in evidence if row["subject"]==key])
        members=report[project]["members"]
        self.assertEqual(len(members),6)
        self.assertEqual([len(m["posts"]) for m in members],[2,2,2,2,0,0])
        self.assertEqual([m["state"] for m in members[-2:]],["withdrawn","invited"])
        # Independent, one-author lookup is the exact original projection,
        # including empty, withdrawn, ordered and complete post rows.
        with store.database(self.path) as db:
            for p in report.values():
                self.assertEqual([m["id"] for m in p["members"]],sorted(m["id"] for m in p["members"]))
                for member in p["members"]:
                    expected=[dict(r) for r in db.execute("""SELECT id,kind,body,source,state,reply,ticket,created
                        FROM org_community_posts WHERE author=%s ORDER BY id DESC""",(member["id"],))]
                    self.assertEqual(member["posts"],expected)
        viewer=read(self.b,1)
        self.assertEqual(viewer[0]["members"],[members[0]])
        self.assertNotIn("evidence",viewer[0])
        self.assertNotIn("Separate invitation only",str(viewer))
        self.assertNotIn("suggestion 1",str(viewer))
        self.assertEqual(read(self.viewers[4],0),[])
        invited=read(self.viewers[5],1)
        self.assertEqual(invited[0]["members"],[members[-1]])
        self.assertEqual(read(self.viewers[7],0),[])

    def test_repeatable_evidence_preserves_windows_with_bounded_project_reads(self):
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only

        # Disposable relational fixture: cross the 128-key batch boundary,
        # mix all participation states, missing/future observations and posts.
        start=self.now-3*human.WEEK
        with store.database(self.path,write=True) as db:
            self.assertFalse(db.repeatable_snapshot)
            projects=[f"{i:032x}" for i in range(130)]
            db.executemany("INSERT INTO org_community_projects VALUES(%s,%s,%s,%s,%s,%s)",
                           [(key,"Fictional cohort","Aggregate only","general",self.now+1 if i==129 else start,None)
                            for i,key in enumerate(projects)])
            for i,key in enumerate(projects):
                for j in range(6):
                    state=("invited" if i==0 else "withdrawn" if i==1 else "revoked" if j==5 else "active")
                    member=db.execute("""INSERT INTO org_community_members(project,identity,state,updated,first_action,returned)
                        VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (key,f"fictional-{j}",state,self.now+1 if j==4 and i%2 else self.now,
                         start+1 if j else None,start+human.WEEK+1 if j%2 else None)).fetchone()[0]
                    if state=="active":
                        for kind,decided,confirmed,repeated in (("question",start+2,1,0),
                            ("question",None,None,0),("question",start+2*human.WEEK,0,1),("proposal",None,None,0)):
                            db.execute("""INSERT INTO org_community_posts(author,kind,body,source,created,confirmed,decided,repeated)
                                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                                (member,kind,"Synthetic prose is not evidence","",start+1,confirmed,decided,repeated))
            with trace_statements() as old_queries:
                expected=human.evidence(db,self.now)
            self.assertGreater(len(expected),128)
            # The existing live writer path projects each selected project
            # independently. It is also an exact complete owner read oracle.
            viewers=frozenset(self.s.config.viewers)
            with trace_statements() as writer_query:
                owner=human._view(db,self.now,self.a,True,viewers)
        with trace_statements() as statements, store.database(self.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            self.assertEqual(human.evidence(db,self.now),expected)
        assert_read_only(old_queries);assert_read_only(statements)
        members=[q for q in statements if "FROM org_community_members WHERE project=" in q]
        questions=[q for q in statements if "FROM org_community_posts q JOIN" in q]
        self.assertEqual(len(members),2)
        self.assertEqual(len(questions),2)
        self.assertTrue(all("project=ANY(%s::text[])" in q for q in members+questions))
        self.assertTrue(all("SELECT m.project,q.author,q.decided,q.confirmed,q.repeated" in q for q in questions))
        self.assertGreater(len(old_queries),250)
        with trace_statements() as owner_query:
            current=human.route(self.s,self.a,now=self.now)
        assert_read_only(writer_query);assert_read_only(owner_query)
        self.assertEqual(current,owner)
        self.assertEqual(len(current["projects"]),130)
        self.assertEqual(sum("FROM org_community_members" in q for q in writer_query),130)
        self.assertEqual(sum("FROM org_community_members" in q for q in owner_query),2)
        self.assertEqual(sum("FROM org_community_posts WHERE author" in q for q in writer_query),130)
        self.assertEqual(sum("FROM org_community_posts WHERE author" in q for q in owner_query),4)
        self.assertGreater(sum("FROM org_community_posts q JOIN" in q for q in writer_query),120)
        self.assertFalse(any("FROM org_community_posts q JOIN" in q for q in owner_query))
        self.assertEqual(sum("FROM org_community_projects" in q for q in owner_query),1)
        for project in current["projects"]:
            for member in project["members"]:
                self.assertNotIn("identity",member)
                for post in member["posts"]:
                    self.assertEqual(set(post),{"id","kind","body","source","state","reply","ticket","created"})

    def test_viewer_membership_reads_do_not_scale_with_unrelated_projects(self):
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only

        def read(user, count, visible):
            with trace_statements() as statements:
                result=self.read(user)
            assert_read_only(statements)
            self.assertEqual(sum("FROM org_community_projects" in q for q in statements),1)
            self.assertEqual(sum("FROM org_community_members" in q for q in statements),count)
            self.assertEqual(sum("FROM org_community_posts WHERE author" in q for q in statements),visible)
            return result

        self.assertEqual(read(self.b,0,0),[])
        first=self.invite(self.b)
        self.submit(self.b,"join",consent=True,credit="Fictional reader")
        self.submit(self.b,"proposal",body="Fictional earlier suggestion")
        self.submit(self.b,"proposal",body="Fictional later suggestion")
        self.now+=1
        second=self.invite(self.b)
        self.now+=1
        self.invite(self.b)
        self.submit(self.b,"decline")
        expected=read(self.b,1,2)
        self.assertEqual([p["id"] for p in expected],[second,first])
        self.assertEqual([m["state"] for p in expected for m in p["members"]],["invited","active"])
        self.assertEqual([p["body"] for p in expected[1]["members"][0]["posts"]],
                         ["Fictional later suggestion","Fictional earlier suggestion"])
        self.assertEqual(read(self.viewers[7],1,0),[])

        # Unrelated historical projects are legal invitations to another viewer.
        # None of their exact per-project identities or private records belong
        # to either of the two readers above.
        keys=[uuid4().hex for _ in range(1000)]
        with store.database(self.path,write=True) as db:
            db.executemany("""INSERT INTO org_community_projects(id,label,brief,kind,started)
                VALUES(%s,%s,%s,'general',%s)""",
                [(key,"Unrelated project","Unrelated fictional brief",self.now-2*human.WEEK-i)
                 for i,key in enumerate(keys)])
            db.executemany("""INSERT INTO org_community_members(project,identity,updated)
                VALUES(%s,%s,%s)""",
                [(key,human._hash(key,self.c.email),self.now-2*human.WEEK-i)
                 for i,key in enumerate(keys)])
        self.assertEqual(read(self.b,1,2),expected)
        self.assertEqual(read(self.viewers[7],1,0),[])

    def test_general_project_accepts_exact_external_github_source(self):
        project=self.invite(self.b,kind="general")
        self.invite(self.c,project)
        self.submit(self.b,"join",consent=True)
        self.submit(self.c,"join",consent=True)
        source="https://github.com/Kteam/Krepo/pull/123#discussion_r42"
        for invalid in ("https://user@github.com/other/project/issues/123",
                        "https://github.com/other/project/issues/123#private",
                        "https://github.com.evil.invalid/other/project/issues/123",
                        "https://github.com/../project/issues/123",
                        source.replace("Kteam","Kteam"),source.replace("Krepo","Krepo"),
                        source.replace("Kteam","%4Bteam"),source.replace("Krepo","%E2%84%AArepo"),
                        source.replace("Kteam","Kteam%2Fother")):
            with self.assertRaises(ValueError):
                self.submit(self.b,"question",body="Private report",source=invalid)
        self.submit(self.b,"question",body="Private report",source=source)
        question,=self.member(self.b)["posts"]
        self.assertEqual(question["source"],source.lower())
        self.assertNotIn(source.lower(),str(self.read(self.c)))
        self.assertNotIn("Private report",str(self.read(self.c)))
        with self.assertRaises(PermissionError):
            self.submit(self.c,"resolve",post=question["id"])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_community_posts").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_case_threads").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        self.assertEqual(self.submit(self.b,"withdraw"),[])
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_community_posts").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_cases WHERE id=%s",(question["ticket"],)).fetchone())

    def test_signed_in_public_question_is_real_and_confirmation_is_requester_only(self):
        project=self.invite(self.b)
        self.invite(self.c,project)
        self.submit(self.b,"join",consent=True,credit="Blue Lantern")
        self.submit(self.c,"join",consent=True)
        self.submit(self.b,"proposal",body="A short example")
        self.submit(self.b,"question",body="Where is the violet screen?",
                    source="https://github.com/syscoin/syscoin/issues/407")
        q=self.member(self.b)["posts"][0]
        self.assertIsNotNone(q["ticket"])
        self.assertNotIn("violet",str(self.read(self.c)))
        self.assertNotIn("Lantern",str(self.read(self.c)))
        self.assertNotIn("violet",str(cloud_view.snapshot(self.s.swarm,now=self.now)))
        self.assertNotIn(self.b.email,str(self.read(self.a)))
        briefing=cloud_briefing.read(self.s.swarm,now=self.now)
        self.assertIn(q["ticket"],[r["id"] for r in briefing["items"] if r["category"]=="Case"])
        details=cloud_briefing.details(self.s.swarm,f"case:{q['ticket']}",now=self.now)
        self.assertEqual(details["lead_id"],"coordinator")
        self.assertNotIn("violet",str((briefing,details)))
        with store.database(self.path) as db:
            context={}
            for member_id in ("community","engineering","marketing","developers"):
                unrelated={}
                org_cases.attach(db,store.member(db,member_id),self.now,unrelated)
                self.assertNotIn("daily_cases",unrelated)
            who=store.member(db,"coordinator")
            org_cases.attach(db,who,self.now,context)
            case=context["daily_cases"][0]
            self.assertEqual(case["id"],q["ticket"])
            self.assertEqual(case["title"],f"Community question #{q['id']}")
            self.assertNotIn("violet",str(context))
            self.assertEqual(case["status"],"unanswered")
            self.assertEqual(db.execute("SELECT count(*) FROM org_case_threads").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
        member=self.member(self.b)
        with self.assertRaises(PermissionError):
            self.act(self.b,"answer",member,post=q["id"],body="Forged",approved=True)
        self.act(self.a,"answer",member,post=q["id"],body="Review the first step.",approved=True)
        self.assertEqual(self.metrics()["question_resolution"]["missing"],1)
        with self.assertRaises(store.Conflict):
            self.act(self.b,"resolve",member,post=q["id"])
        with self.assertRaises(PermissionError):
            self.submit(self.c,"resolve",post=q["id"])
        with self.assertRaises(PermissionError):
            self.act(self.a,"resolve",self.member(self.b),post=q["id"])
        self.submit(self.b,"reopen",post=q["id"])
        self.assertEqual(self.metrics()["repeat_questions"]["numerator"],1)
        self.act(self.a,"answer",self.member(self.b),post=q["id"],body="A clearer example.",approved=True)
        self.submit(self.b,"resolve",post=q["id"])
        self.assertEqual(self.metrics()["question_resolution"]["numerator"],1)
        with store.database(self.path) as db:
            self.assertFalse(org_cases.current(db,context))
            self.assertEqual(db.execute("SELECT status FROM org_cases").fetchone()[0],"answered")
            self.assertEqual(db.execute("SELECT count(*) FROM org_case_history").fetchone()[0],5)
        self.assertEqual(self.submit(self.b,"withdraw"),[])
        self.assertEqual(self.metrics()["question_resolution"]["numerator"],0)
        self.assertEqual(self.metrics()["question_resolution"]["withdrawn"],1)
        self.assertNotIn("violet",str(self.read(self.a)))
        self.assertNotIn("Lantern",str(self.read(self.a)))
        self.assertNotIn("Lantern",str(self.metrics()))

    def test_earlier_window_and_actual_return_withdrawal_and_missing(self):
        project=None
        for i,p in enumerate(self.viewers[:6]):
            project=self.invite(p,project)
            self.submit(p,"join",consent=True,credit=f"Hidden {i}")
            self.submit(p,"question",body=f"Question {i}")
            member=self.member(p)
            post=member["posts"][0]["id"]
            self.act(self.a,"answer",member,post=post,body="Guidance",approved=True)
            if i<5:
                self.submit(p,"resolve" if i<4 else "reopen",post=post)
        self.assertEqual(self.metrics()["question_resolution"]["missing"],1)
        self.assertIsNone(self.metrics()["question_resolution"]["value"])
        post=self.member(self.viewers[5])["posts"][0]["id"]
        self.submit(self.viewers[5],"reopen",post=post)
        self.now+=human.WEEK-1
        with self.assertRaises(store.Conflict):
            self.submit(self.b,"return",confirmed=True)
        self.now+=1
        for p in self.viewers[:3]:
            self.submit(p,"return",confirmed=True)
        self.assertEqual(self.metrics()["return_7d"]["missing"],6)
        self.assertIsNone(self.metrics()["return_7d"]["value"])
        self.now+=human.WEEK
        complete=self.metrics()["question_resolution"]
        self.assertEqual(complete["value"],4/6)
        self.assertEqual(complete["ended_at"],complete["followup_end"])
        a=self.metrics()["return_7d"]
        self.assertEqual((a["numerator"],a["denominator"],a["value"]),(3,6,0.5))
        self.assertEqual(a["source"],"community")
        self.assertEqual(a["subject"],project)
        self.assertFalse(a["simulated"])
        self.assertNotIn("Hidden",str(self.metrics()))
        self.assertNotIn("example.invalid",str(self.metrics()))
        self.now+=86400
        self.assertEqual(a,self.metrics()["return_7d"])
        self.submit(self.b,"withdraw")
        revised=self.metrics()["return_7d"]
        self.assertNotEqual(a["id"],revised["id"])
        self.assertEqual((revised["value"],revised["withdrawn"]),(2/5,1))
        self.act(self.a,"revoke",self.member(self.c))
        self.assertEqual(self.read(self.c),[])
        self.assertEqual(self.metrics()["return_7d"]["status"],"inconclusive")
        self.assertIsNone(self.metrics()["return_7d"]["value"])
        self.invite(self.b,baseline=project)
        self.assertEqual(self.read(self.a)[0]["baseline"],project)

    def test_no_credit_for_an_invite_a_login_or_an_early_return(self):
        self.invite(self.b)
        self.submit(self.b,"join",consent=True)
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_reactions(member_id,created_at,outcome,previous,result) VALUES(%s,%s,'would_try','','')",
                       ("spanish-examples",self.now))
        with self.assertRaises(ValueError):
            self.submit(self.b,"proposal",body="Not a real suggestion",simulated=True)
        self.assertEqual(self.metrics()["return_7d"]["initial"],0)
        self.now+=human.WEEK-1
        self.submit(self.b,"proposal",body="Try a label.")
        self.now+=1
        with self.assertRaises(store.Conflict):
            self.submit(self.b,"return",confirmed=True)
        self.now+=human.WEEK
        with self.assertRaises(store.Conflict):
            self.submit(self.b,"return",confirmed=True)
        self.assertEqual(self.metrics()["return_7d"]["numerator"],0)
        self.assertEqual(self.metrics()["return_7d"]["denominator"],1)
        self.assertIsNone(self.metrics()["return_7d"]["value"])

    def test_retired_domain_presets_and_actions_do_not_create_receipts(self):
        before=self.empty_state()
        for kind in ("es-zksys","zksys-build"):
            with self.assertRaises(ValueError):
                self.invite(self.b,kind=kind)
            self.assertEqual(self.empty_state(),before)
        self.invite(self.b)
        member=self.member(self.b)
        with self.assertRaises(ValueError):
            self.act(self.b,"join",member,consent=True,developer_consent=True)
        self.submit(self.b,"join",consent=True)
        member=self.member(self.b)
        for action,fields in (("attempt",{}),("outcome",{"step":"completed"}),
                              ("confirm_tutorial",{"scope":"old","confirmed":True}),
                              ("developer_result",{"receipt":{}})):
            with self.subTest(action=action),self.assertRaises(ValueError):
                self.act(self.b,action,member,**fields)
            self.assertEqual(self.member(self.b),member)
        self.assertEqual(set(self.metrics()),{"return_7d","question_resolution","repeat_questions"})
        with store.database(self.path) as db:
            for table in ("org_developer_plans","org_developer_consent","org_developer_receipts","org_tutorial_readings"):
                self.assertFalse(db.table_exists(table))
            columns = {row[0] for row in db.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_community_members'""")}
            self.assertTrue({"joined","first_action","returned"} <= columns)
            self.assertFalse({"attempted","stopped","completed"} & columns)

    def test_proposals_owner_feedback_removed_access_and_retry(self):
        self.invite(self.b,kind="general")
        self.submit(self.b,"join",consent=True,credit="Monitor")
        with self.assertRaises(ValueError):
            self.submit(self.b,"attempt")
        with self.assertRaises(ValueError):
            self.submit(self.b,"question",body="Bad source",source="https://example.invalid/private")
        m=self.member(self.b)
        self.act(self.b,"proposal",m,body="Try numbered buttons",request_id="saved_request_01")
        with self.assertRaises(store.Conflict):
            self.act(self.b,"proposal",m,body="Different text",request_id="saved_request_01")
        p=self.member(self.b)["posts"][0]
        self.act(self.a,"answer",self.member(self.b),post=p["id"],body="Thanks for sharing.",approved=True)
        self.assertEqual(self.member(self.b)["posts"][0]["state"],"reviewed")
        self.assertNotIn("onboarding_completion",self.metrics())
        self.s.config.viewers=(self.c.email,)
        with self.assertRaises(PermissionError):
            self.read(self.b)

    def test_withdraw_during_prepared_reply_does_not_match_next_case(self):
        project=self.invite(self.b)
        self.invite(self.c,project)
        for whom in (self.b,self.c):
            self.submit(whom,"join",consent=True)
        self.submit(self.b,"question",body="Old question")
        prepared={}
        with store.database(self.path) as db:
            org_cases.attach(db,store.member(db,"coordinator"),self.now,prepared)
            self.assertTrue(org_cases.current(db,prepared))
        self.submit(self.b,"withdraw")
        self.submit(self.c,"question",body="Different question")
        with store.database(self.path) as db:
            self.assertFalse(org_cases.current(db,prepared))
            fresh={}
            org_cases.attach(db,store.member(db,"coordinator"),self.now,fresh)
            self.assertTrue(org_cases.current(db,fresh))
            self.assertNotEqual(prepared["daily_cases"][0]["title"],fresh["daily_cases"][0]["title"])

    def test_same_person_cannot_fill_sample_and_late_confirmations_do_not_change_results(self):
        project=self.invite(self.b)
        self.submit(self.b,"join",consent=True)
        for j in range(6):
            self.submit(self.b,"question",body=f"Question {j}")
            row=self.member(self.b)
            post=row["posts"][0]["id"]
            self.act(self.a,"answer",row,post=post,body=f"Answer {j}",approved=True)
            if j<5:
                self.submit(self.b,"resolve",post=post)
        self.now+=human.WEEK*2
        before=self.metrics()
        questions=before["question_resolution"]
        self.assertEqual((questions["people"],questions["denominator"],questions["missing"]),(1,5,1))
        self.assertIsNone(questions["value"])
        returns=before["return_7d"]
        self.assertEqual(returns["initial_end"],returns["started_at"])
        self.assertEqual(returns["started_at"]+human.WEEK,returns["ended_at"])
        self.assertEqual(returns["initial_start"],self.start)
        self.now+=store.DAY
        self.submit(self.b,"resolve",post=post)
        self.assertEqual(self.member(self.b)["posts"][0]["state"],"resolved")
        self.assertEqual(before,self.metrics())
        with self.assertRaises(store.Conflict):
            self.invite(self.c,project)

    def test_return_is_voluntary_and_aggregate_is_replaceable_after_full_withdrawal(self):
        project=None
        for person in self.viewers[:5]:
            project=self.invite(person,project,kind="general") if project is None else self.invite(person,project)
            self.submit(person,"join",consent=True)
            self.submit(person,"proposal",body="Add captions")
        self.now+=human.WEEK
        with self.assertRaises(store.Conflict):
            self.submit(self.b,"return",confirmed=False)
        self.submit(self.b,"return",confirmed=True)
        with self.assertRaises(store.Conflict):
            self.submit(self.b,"return",confirmed=True)
        for p in self.viewers[:5]:
            self.read(p)
        self.now+=human.WEEK
        previous=self.metrics()["return_7d"]
        self.assertEqual(previous["value"],1/5)
        self.assertEqual(previous["status"],"observed")
        self.assertEqual(previous["cohort"],"general")
        for p in self.viewers[:5]:
            self.submit(p,"withdraw")
        latest=self.metrics()["return_7d"]
        self.assertEqual((latest["withdrawn"],latest["denominator"],latest["missing"]),(5,0,0))
        self.assertEqual(previous["subject"],latest["subject"])
        self.assertNotEqual(previous["id"],latest["id"])
        self.assertIsNone(latest["value"])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_community_posts").fetchone()[0],0)

    def test_scope_is_fixed_and_only_human_confirmations_count(self):
        project=self.invite(self.b)
        with self.assertRaises(ValueError):
            self.act(self.a,"invite",email=self.c.email,project=project,approved=True,brief="New scope")
        with self.assertRaises(ValueError):
            self.invite(self.c,baseline=project)
        for i,person in enumerate(self.viewers[:5]):
            if i:
                self.invite(person,project)
            self.submit(person,"join",consent=True)
            self.submit(person,"question",body=f"Private issue {i}")
            member=self.member(person)
            question=member["posts"][0]["id"]
            self.act(self.a,"answer",member,body="Try this step.",approved=True,post=question)
            self.submit(person,"resolve" if i<3 else "reopen",post=question)
        self.now+=2*human.WEEK
        results=self.metrics()
        self.assertEqual(results["question_resolution"]["value"],3/5)
        self.assertEqual(results["repeat_questions"]["value"],2/5)
        self.assertEqual(len({r["id"] for r in results.values()}),3)
        self.assertNotIn("Private issue",str(results))
        self.assertNotIn("Try this step.",str(results))
        self.invite(self.c,kind="general",baseline=project)
        self.assertEqual(self.read(self.a)[0]["baseline"],project)

    def test_private_confirmation_cannot_resolve_or_erase_public_support(self):
        self.invite(self.b)
        self.submit(self.b,"join",consent=True)
        self.submit(self.b,"question",body="Private issue")
        member=self.member(self.b)
        question=member["posts"][0]
        with store.database(self.path,write=True) as db:
            org_cases.act(db,self.now,dict(action="case_update",operation="link",revision=1,approved=True,
                          case_id=question["ticket"],url="https://github.com/syscoin/syscoin/issues/407"))
        self.act(self.a,"answer",member,body="Try this step.",approved=True,post=question["id"])
        self.submit(self.b,"resolve",post=question["id"])
        self.assertEqual(self.member(self.b)["posts"][0]["state"],"resolved")
        self.submit(self.b,"withdraw")
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM org_cases").fetchone()[0],"unanswered")
            self.assertEqual(db.execute("SELECT status FROM org_case_threads").fetchone()[0],"unanswered")
            self.assertEqual(db.execute("SELECT count(*) FROM org_community_posts").fetchone()[0],0)

    @skipUnless(all(find_spec(n) for n in ("fastapi","cryptography","psycopg","psycopg_pool")),
                "Needs hosted API dependencies")
    def test_signed_in_api_scope_with_no_external_network_and_native_pg(self):
        from studio import cloud
        self.enterContext(patch("time.time",return_value=self.now))
        service=cloud.Service.__new__(cloud.Service)
        service.config=self.s.config
        service.config.origin="https://studio.example.invalid"
        service.config.alias=""
        service.config.model="offline"
        service.swarm=self.s.swarm
        service.pool=self.path.pool
        actors={"allowed":self.b,"second":self.c,"owner":self.a,"old":self.a}
        def validate(token,fresh=False):
            return actors.get(token) if not fresh or token!="old" else None
        def confirm_owner_commit(token,expected,pg,*,fresh=True):
            from psycopg.pq import TransactionStatus
            # Only the external Google identity is synthetic. The final
            # owner confirmation must occur inside the current native writer.
            self.assertIs(service.pool.local.connection,pg)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            return validate(token,fresh=fresh)==expected==self.a
        service.identity=SimpleNamespace(validate=validate,confirm_owner_commit=confirm_owner_commit)
        app=cloud.routes(service)
        before=self.empty_state()

        async def request(session,op,data=None,origin=service.config.origin):
            body=json.dumps(data).encode() if data is not None else b""
            headers={"host":"studio.example.invalid","x-studio-request":"1",
                     "cookie":cloud.SESSION+"="+session,"content-type":"application/json","origin":origin}
            scope=dict(type="http",scheme="https",server=("studio.example.invalid",443),path="/api/studio",
                       method="POST" if data is not None else "GET",query_string=("op="+op).encode(),
                       headers=[(k.encode(),v.encode()) for k,v in headers.items()])
            events=[]
            async def send(event):
                events.append(event)
            async def receive():
                return {"type":"http.request","body":body,"more_body":False}
            await app(scope,receive,send)
            self.assertIn((b"cache-control",b"private, no-store"),events[0]["headers"])
            return events[0]["status"],json.loads(events[-1]["body"])

        def call(session,op="community",data=None,code=200,**kw):
            status,out=asyncio.run(request(session,op,data,**kw))
            self.assertEqual(status,code,out)
            return out

        invite=dict(action="invite",email=self.b.email,approved=True,kind="general",
                    label="First look",brief="Optional guide review",request_id=uuid4().hex)
        call("anonymous",code=401)
        self.assertEqual(call("allowed")["projects"],[])
        call("allowed","settings",code=403)
        call("allowed","messages",code=403)
        call("allowed","contribute",invite,403)
        call("old","contribute",invite,428)
        call("owner","contribute",invite,403,origin="https://other.example.invalid")
        self.assertEqual(self.empty_state(),before)
        call("owner","contribute",invite)
        member=call("allowed")["projects"][0]["members"][0]
        self.assertEqual(call("second")["projects"],[])
        reply=dict(member=member["id"],revision=member["revision"],action="join",
                   consent=True,request_id=uuid4().hex)
        call("second","contribute",reply,403)
        a=call("allowed","contribute",reply)
        self.assertEqual(a,call("allowed","contribute",reply))
        call("allowed","contribute",dict(reply,credit="Edited"),409)
        call("allowed","contribute",dict(reply,request_id=uuid4().hex),409)
        call("allowed","contribute",dict(reply,role="owner",request_id=uuid4().hex),400)
        service.config.viewers=()
        call("allowed",code=403)
        owner=call("owner")
        self.assertFalse(owner["can_invite"])
        m=owner["projects"][0]["members"][0]
        revoke=dict(member=m["id"],revision=m["revision"],action="revoke",request_id=uuid4().hex)
        call("owner","contribute",revoke)
        service.config.viewers=(self.b.email,)
        self.assertEqual(call("allowed")["projects"],[])


class PostgresCommunityReference(TestCase):
    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable PostgreSQL")
    def test_general_project_uses_same_exact_reference_and_scope(self):
        from tests.independent_pg_fixture import IndependentService
        f=IndependentService()
        self.addCleanup(f.doCleanups)
        f.setUp()
        community=Community()
        community.path=f.owner.swarm.db_path
        community.now=community.start=f.now
        community.a=cloud_identity.Principal(f.config.owner,"owner",f.now+3600,f.now+300)
        community.b=cloud_identity.Principal("reader@example.org","viewer",f.now+3600,f.now+300)
        community.c=cloud_identity.Principal("second@example.org","viewer",f.now+3600,f.now+300)
        community.s=SimpleNamespace(swarm=f.owner.swarm,config=SimpleNamespace(owner=community.a.email,
                                          viewers=(community.b.email,community.c.email)))
        community.test_general_project_accepts_exact_external_github_source()
