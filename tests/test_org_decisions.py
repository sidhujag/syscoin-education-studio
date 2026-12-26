"""Historical private question projections and exact owner receipt transactions.

No hosted agent turn is executed. Seed prior question/recommendation records
through their ledger APIs; exercise only today's read and owner-answer paths.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from tests import historical_hosted_receipts as archived
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, cloud_view, org_chat, org_coordination, org_decisions
from studio import org_store as store, org_work, organization
from tests.historical_workspace_fixture import History, BRIEF

QUESTION="Should our build stay in internal review or move to public release?"
RECOMMEND="Keep it in internal review. Should the team wait for the next build?"
DIRECTION="Keep this version internal."


class Decisions(TestCase):
    def setUp(self):
        self.f=f=History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})

    def inbox(self):
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            return org_chat.inbox(db,self.f.now)

    def work(self):
        return [i for i in cloud_briefing.read(self.f.swarm,self.f.now)["items"] if i["category"]=="Decision"]

    def request(self,actor="engineering",*,draft=False,direct=False,body=QUESTION,job=None):
        f=self.f
        f.now+=5
        with store.database(f.path,write=True) as db:
            who=store.member(db,actor)
            work=org_work.save(db,f.now,who,org_work.prepare(dict(BRIEF,revision_of=0),{}),[]) if draft else None
            event=store.event(db,f.now,actor,"owner" if direct else "delegate","Build decision",body,
                              attention=True,work_id=work)
            if direct:
                archived.direct(db,f.now,event)
            else:
                org_decisions.queue(db,f.now,event)
            if job is not None:
                org_decisions.bind_review(db,event,job)
            return event

    def recommend(self,event,body=RECOMMEND,*,action="escalate",job=None):
        f=self.f
        f.now+=5
        with store.database(f.path,write=True) as db:
            context={"messages":[],"projects":[]}
            schema={"properties":{"signal":{"enum":[]}},"required":[]}
            org_decisions.attach(db,store.member(db,"coordinator"),context,schema,f.now)
            self.assertEqual(context["decision_request"]["event_id"],event)
            org_decisions.answer(db,f.now,context,dict(team_decision=dict(action=action,body=body)),review_job=job)
            return db.execute("SELECT answer_id FROM org_decision_queue WHERE event_id=%s",(event,)).fetchone()[0]

    def escalate(self,actor="engineering",**options):
        event=self.request(actor,**options)
        self.recommend(event)
        return next(i for i in self.work() if i["id"]==event)

    def payload(self,item):
        return dict(action="decision",request_id="owner."+str(item["id"]),event_id=item["id"],
            member_id=item["lead_id"],work_id=item["work_id"],work_version=item["work_version"],
            revision=item["revision"],version=self.f.one("SELECT version FROM org_control")[0],body=DIRECTION)

    def answer(self,payload):
        return organization.act(self.f.swarm,payload,now=self.f.now)

    def test_reopen_read_then_return_one_private_direction(self):
        f=self.f
        item=self.escalate()
        f.restart()
        self.assertEqual(self.inbox(),cloud_view.snapshot(f.swarm,f.now,owner=True)["inbox"])
        self.assertNotIn(QUESTION,json.dumps(cloud_view.snapshot(f.swarm,f.now)))
        entry,=self.inbox()["latest"]
        self.assertEqual((entry["kind"],entry["id"],entry["sender"]),("decision",item["revision"],"engineering"))
        self.assertEqual(cloud_briefing.details(f.swarm,entry["thread"],f.now),item)
        self.assertEqual((item["question"],item["recommendation"]),(QUESTION,RECOMMEND))
        payload=self.payload(item)
        result=self.answer(payload)
        f.restart()
        self.assertEqual(result,self.answer(payload))
        with self.assertRaises(store.Conflict):
            self.answer(dict(payload,body="Changed answer."))
        with self.assertRaises(store.Conflict):
            self.answer(dict(payload,request_id="duplicate"))
        self.assertFalse(self.work())
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:engineering")["items"]
            self.assertEqual(history[-1]["reply"]["id"],item["id"])
            self.assertEqual(history[-1]["body"],DIRECTION)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE member_id='owner' AND kind='decision'").fetchone()[0],1)
        with self.assertRaises(store.Conflict):
            cloud_briefing.details(f.swarm,entry["thread"],f.now)

    def test_exact_attached_work_and_unrouted_historical_recommendation(self):
        f=self.f
        item=self.escalate(draft=True)
        f.update("UPDATE org_events SET peer_id=NULL,work_id=NULL WHERE id=%s",item["revision"])
        f.restart()
        self.assertEqual(self.work(),[item])
        work=cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)["work"]
        self.assertEqual(work,dict(body=BRIEF["body"],title=BRIEF["title"]))
        payload=self.payload(item)
        for edits in (dict(work_id=0),dict(work_version=0),dict(member_id="marketing"),dict(revision=item["id"])):
            with self.assertRaises(store.Conflict):
                self.answer(dict(payload,**edits))
        result=self.answer(payload)
        self.assertEqual(f.one("SELECT work_id FROM org_events WHERE id=%s",result["event_id"])[0],item["work_id"])

    def test_same_title_decisions_are_independent_even_if_one_dm_is_read(self):
        f=self.f
        old_dm=f.ask("engineering","Please ask about the build.")
        first=self.escalate()
        second=self.escalate()
        with store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(thread="dm:engineering",through=old_dm))
        self.assertEqual([r["id"] for r in self.inbox()["latest"]],[second["revision"],first["revision"]])
        with self.assertRaises(store.Conflict):
            self.answer(dict(self.payload(first),revision=second["revision"]))
        self.answer(self.payload(second))
        self.assertEqual(self.work(),[first])
        self.assertEqual(self.inbox()["unread"],1)


    def test_lost_private_delivery_rolls_back_and_racing_tabs_commit_only_once(self):
        f=self.f
        item=self.escalate()
        payload=self.payload(item)
        with patch.object(store,"event",side_effect=RuntimeError("offline fault")),self.assertRaises(RuntimeError):
            self.answer(payload)
        self.assertEqual(self.work(),[item])
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_log")[0],0)
        def send(index):
            try:
                return self.answer(dict(payload,request_id=f"tab{index}"))["event_id"]
            except store.Conflict:
                return None
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(len(list(filter(None,pool.map(send,range(4))))),1)
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE member_id='owner' AND kind='decision'")[0],1)


    def test_a_new_revision_cannot_be_answered_from_the_old_card(self):
        f=self.f
        item=self.escalate(draft=True)
        with store.database(f.path,write=True) as db:
            next_work=org_work.prepare(dict(BRIEF,revision_of=item["work_id"]),{})
            org_work.save(db,f.now,store.member(db,"engineering"),next_work,[])
        f.restart()
        self.assertFalse(self.work())
        self.assertEqual(self.inbox()["unread"],0)
        with self.assertRaises(store.Conflict):
            self.answer(self.payload(item))


    def test_answer_follows_the_asker_across_a_manager_change(self):
        f=self.f
        item=self.escalate("protocol")
        old=self.payload(item)
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"engineering"),"Change lead.",True)
        with self.assertRaises(store.Conflict):
            self.answer(old)
        self.assertEqual(self.work(),[item])
        result=self.answer(self.payload(item))
        recipient=f.one("SELECT peer_id FROM org_events WHERE id=%s",result["event_id"])[0]
        self.assertEqual(recipient,"protocol")
        self.assertNotEqual(recipient,successor)


    def test_replacing_the_asker_does_not_transfer_the_private_question(self):
        f=self.f
        item=self.escalate()
        with store.database(f.path,write=True) as db:
            successor=store.retire(db,f.now,store.member(db,"engineering"),"Change lead.",True)
        self.assertFalse(self.work())
        self.assertFalse(self.inbox()["latest"])
        for target in (successor,item["lead_id"]):
            with self.assertRaises(store.Conflict):
                self.answer(dict(self.payload(item),member_id=target))


    def test_archived_source_on_question_work_or_recommendation_is_withheld(self):
        f=self.f
        item=self.escalate(draft=True)
        with store.database(f.path,write=True) as db:
            project=archived.brief(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            rev=org_coordination.brief(db,project)["revision"]
            org_coordination.owner_review(db,f.now,dict(project_id=project,revision=rev,decision="archive"))
        for family,ref in (("event",item["id"]),("work",item["work_id"]),("event",item["revision"])):
            f.update("INSERT INTO org_brief_links VALUES(%s,%s,%s)",family,ref,project)
            self.assertEqual(self.inbox()["unread"],0)
            self.assertFalse(self.work())
            with self.assertRaises(store.Conflict):
                cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)
            with self.assertRaises(store.Conflict):
                self.answer(self.payload(item))
            f.update("DELETE FROM org_brief_links WHERE family=%s AND ref=%s",family,ref)
        self.assertEqual(self.work(),[item])
