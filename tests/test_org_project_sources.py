"""Real worker commits, repeated cold reads and revocation of one approved span."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_directory, org_evidence, org_knowledge, org_store as store
from tests import test_org_quality as q, test_org_review_memory as fixture


LEAD="auxpow"
TITLE="Network documentation"
FACT=q.EVIDENCE[0]["quote"]
QUOTE="Verification record · «"+FACT+"»"
PLAN="Draft a table of client versions."
LAYOUT="Use legible headings on the Red v12 page."


def create(**changes):
    return dict(dict(action="create",id=0,title=TITLE,body=PLAN,lead_id=LEAD,status="active"),**changes)


def update(body,**changes):
    return dict(dict(action="update",id=1,title="",body=body,lead_id="",status=""),**changes)


def work(body,prior=0):
    return dict(kind="brief",title="Client reference",body=body,revision_of=prior)


class ProjectSources(TestCase):
    def setUp(self):
        self.t=t=fixture.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f,self.boss=t.f,t.boss

    def review(self,project,**extra):
        job,self.source=self.t.result()
        packet=self.t.turn(self.boss,quality=q.vote(job),project=project,**extra)
        self.assertIn(FACT,packet["quality_inbox"][0]["result"])
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",job)[0],"met")

    def card(self):
        board=cloud_briefing.read(self.f.swarm,self.f.now+2)
        item,=[row for row in board["items"] if row["category"]=="Project"]
        detail=cloud_briefing.details(self.f.swarm,"project:1",self.f.now+2)
        self.assertEqual(item.get("held_fields"),detail.get("held_fields"))
        self.assertEqual(item["revision"],detail["revision"])
        self.assertEqual(item["title"],detail["title"])
        return detail

    def latest_only(self):
        self.t.turn(self.boss,project=create())
        self.t.turn(LEAD)  # The assignment was already delivered.
        self.review(update(QUOTE))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE peer_id=? AND unread",LEAD))

    def test_creation_and_original_notice_retire_but_independent_update_and_work_survive(self):
        self.review(create(body=QUOTE))
        self.t.turn(self.boss,project=update(LAYOUT,attach_work=-1),deliverable=work(PLAN))
        before=self.card()
        self.assertEqual(before["body"],QUOTE)
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["held_fields"],["body"])
        self.assertEqual((after["title"],after["body"],after["latest"],after["work"]["body"]),(TITLE,"",LAYOUT,PLAN))
        packet=self.t.turn(LEAD,"Is anything ready?")
        self.assertNotIn(FACT,str(packet))
        self.assertEqual(packet["projects"][0]["last_update"],LAYOUT)
        self.assertEqual(packet["my_work"]["inspect"]["body"],PLAN)
        self.assertEqual(tuple(self.f.one("SELECT body,unread FROM org_events WHERE kind='project'")),
                         ("Project #1 (active)\n"+QUOTE,0))
        self.assertEqual([v[0] for v in self.f.rows("SELECT body FROM org_project_updates ORDER BY id")],[QUOTE,LAYOUT])

    def test_quote_reused_from_a_brief_does_not_taint_the_creation_or_notice(self):
        self.review(create(attach_work=-1),deliverable=work(QUOTE))
        packet=self.t.turn(self.boss,"Update our summary.",project=update(QUOTE,attach_work=-1),
                           deliverable=work("Rechecked: "+FACT,1))
        self.assertEqual(packet["my_work"]["inspect"]["body"],QUOTE)
        self.assertIn(FACT,self.card()["work"]["body"])
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["held_fields"],["latest","work"])
        self.assertNotIn("work",after)
        self.assertEqual((after["body"],after["latest"]),(PLAN,""))
        packet=self.t.turn(LEAD,"What can I read?")
        self.assertNotIn(FACT,str(packet))
        self.assertEqual(packet["projects"][0]["last_update"],"")
        self.assertTrue(any(m["kind"]=="project" and PLAN in m["body"] for m in packet["messages"]))

    def test_correction_in_flight_without_an_attachment_or_notification(self):
        self.latest_only()
        def correct():
            with store.database(self.f.path,write=True) as db:
                org_knowledge.supersede(db,self.source,now=self.f.now+1,title="Correction",
                                        body="Run the new version.",source="New trial")
        packet=self.t.turn(LEAD,"What did we check?",during=correct,project=update(QUOTE),
                           memory=QUOTE,report=QUOTE)
        self.assertIn(FACT,packet["projects"][0]["last_update"])
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertEqual(len(self.f.rows("SELECT * FROM org_project_updates")),2)
        self.assertFalse(self.t.active(QUOTE))
        self.assertNotIn(FACT,str(self.t.turn(LEAD)))

    def test_withdrawal_before_send_is_free_and_keeps_the_owner_question(self):
        self.latest_only()
        self.f.ask(LEAD,"What did we check?")
        count=len(self.f.sent)
        self.assertTrue(self.f.tick(after=10,task=fixture.IDLE,before=lambda:self.t.withdraw(self.source)))
        self.assertEqual(len(self.f.sent),count)
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",0))
        packet=self.t.turn(LEAD)
        self.assertIn("What did we check?",str(packet["messages"]))
        self.assertNotIn(FACT,str(packet))

    def test_old_milestone_does_not_interrupt_an_independent_new_update(self):
        self.latest_only()
        self.t.turn(self.boss,project=update(LAYOUT))
        packet=self.t.turn(LEAD,"Layout status?",during=lambda:self.t.withdraw(self.source),
                           project=update("The headings are ready."))
        self.assertEqual(packet["projects"][0]["last_update"],LAYOUT)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        after=self.card()
        self.assertNotIn("held_fields",after)
        self.assertEqual(after["latest"],"The headings are ready.")
        self.assertIn(QUOTE,[r[0] for r in self.f.rows("SELECT body FROM org_project_updates")])

    def test_new_quote_copied_from_current_milestone_retires_with_its_note(self):
        self.latest_only()
        repeated="Our checklist says "+FACT
        packet=self.t.turn(LEAD,project=update(repeated),memory=repeated)
        self.assertIn(QUOTE,str(packet["projects"]))
        self.assertTrue(self.t.active(repeated))
        self.assertEqual(self.card()["latest"],repeated)
        self.t.withdraw(self.source)
        self.assertFalse(self.t.active(repeated))
        self.assertEqual(self.card()["held_fields"],["latest"])
        self.assertNotIn(FACT,str(self.t.turn(self.boss)))

    def test_title_and_blocker_survive_as_links_only_as_long_as_the_fields_do(self):
        self.review(create(title=FACT,body=QUOTE,status="blocked"))
        self.t.turn(LEAD,project=update(LAYOUT))
        self.t.withdraw(self.source)
        after=self.card()
        self.assertEqual(after["held_fields"],["blocker","body","title"])
        self.assertEqual((after["title"],after["blocker"],after["latest"]),("Project #1","",LAYOUT))
        with store.database(self.f.path) as db:
            self.assertNotIn(FACT,str(org_directory.work(db,store.member(db,LEAD),self.f.now+1,"Project #1")))
        self.t.turn(self.boss,project=update(PLAN,title=TITLE,status="active"))
        current=self.card()
        self.assertEqual((current["title"],current["latest"],current["held_fields"]),(TITLE,PLAN,["body"]))

    def test_duplicate_creation_never_rebinds_an_independent_preexisting_project(self):
        self.t.turn(self.boss,project=create(body=QUOTE))
        self.review(create(body=QUOTE))
        self.t.withdraw(self.source)
        self.assertEqual(len(self.f.rows("SELECT * FROM org_project_updates")),1)
        self.assertNotIn("held_fields",self.card())
        self.assertEqual(self.card()["body"],QUOTE)

    def test_new_assignment_notice_does_not_inherit_a_replaced_body(self):
        self.review(create(body=QUOTE))
        next_lead="zk-research"
        self.t.turn(self.boss,project=update(LAYOUT,lead_id=next_lead))
        self.t.withdraw(self.source)
        packet=self.t.turn(next_lead)
        notice,=[m for m in packet["messages"] if m.get("kind")=="project"]
        self.assertIn(LAYOUT,notice["body"])
        self.assertNotIn(FACT,str(packet))
        self.assertEqual(self.card()["held_fields"],["body"])

    def test_inherited_title_reaches_new_notice_without_hiding_current_milestone(self):
        self.review(create(title=FACT))
        next_lead="zk-research"
        self.t.turn(self.boss,project=update(LAYOUT,lead_id=next_lead))
        self.t.withdraw(self.source)
        packet=self.t.turn(next_lead,"Is my assignment current?")
        self.assertNotIn(FACT,str(packet))
        self.assertIn(LAYOUT,str(packet["projects"]))
        self.assertEqual(self.card()["held_fields"],["title"])

    def test_corrected_checks_invalidate_the_project_without_replaying_execution(self):
        self.latest_only()
        def amend():
            self.f.update("UPDATE org_quality SET checks=? WHERE job=1",'{"failed":1}')
        with patch.object(org_evidence,"_resolve",side_effect=AssertionError):
            packet=self.t.turn(LEAD,"Status?",during=amend,memory=QUOTE)
            self.assertIn(QUOTE,str(packet["projects"]))
            self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
            self.assertFalse(self.t.active(QUOTE))
            self.assertEqual(self.card()["held_fields"],["latest"])
