"""An owner update links only its original, still-readable work revision."""
from dataclasses import replace
from tests import historical_hosted_receipts as archived
from unittest import TestCase

from tests import test_cloud_portal_requests as web, test_org_owner_updates as updates
from tests import test_cloud_direct_review as reviewed
from studio import org_review_links, org_chat, org_store, org_work


def brief(body,prior=0):
    return dict(kind="brief",title="Caption check",body=body,revision_of=prior)


class UpdateWork(TestCase):
    def fixture(self,kind):
        fixture=kind()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def setUp(self):
        self.web=self.fixture(web.PortalRequests)

    def get(self,query,status=200):
        result=self.web.client.get(web.API+query)
        self.assertEqual(result.status_code,status,result.text)
        return result.json()

    def pages(self,member,before=""):
        for prefix in ("messages&member=","conversation&member=dm:"):
            page=self.get(prefix+member+before)
            yield [m for m in page["items"] if m["kind"]=="owner_update"]

    def attach_saved(self,t,actor,text,work,reports=()):
        # Reconstruct the historical receipt with exactly the visible current
        # revisions that the old author saw. No hosted worker is enabled.
        with org_store.database(t.f.path,write=True) as db:
            who=org_store.member(db,actor)
            context=updates.visible_update_context(db,who,t.f.now)
            self.assertIn(work,context["my_work"]["revisable_ids"])
            if reports:
                self.assertEqual(len(reports),1)
                archived.link_update(db,reports[0],work)
                return reports[0]
            return archived.owner_update(db,t.f.now,who,context,updates.update(text,attach_work=work),None)

    def coalesced(self,decision,explicit):
        t=self.fixture(updates.PrivateUpdates)
        f=t.f
        member="engineering"
        text="Is the new caption ready?" if decision else "We revised the caption."
        question=None if decision else f.ask(member,"What changed?")
        work=t.save_work(member,brief("Revised caption"))
        report=t.record_report(member,text,question=question,decision=decision,work=work if decision else None)
        if explicit:
            self.attach_saved(t,member,text.upper(),work,[report])
        self.assertFalse(t.notes())
        f.restart()
        self.web.service.swarm=f.swarm
        self.web.service.pool=f.path.pool
        for prefix in ("messages&member=","conversation&member=dm:"):
            page=self.get(prefix+member)
            item,=[m for m in page["items"] if m["member_id"]==member]
            self.assertEqual(item["body"],text)
            read="briefing&item=update:"+str(item["id"])
            if explicit:
                self.assertEqual(item["work"]["id"],1)
                self.assertEqual(self.get(read)["work"]["body"],"Revised caption")
            else:
                self.assertNotIn("work",item)
                self.get(read,409)
        with updates.org_store.database(f.path,write=True) as db:
            self.assertEqual(updates.org_chat.inbox(db,f.now)["unread"],1)
            updates.org_chat.seen(db,dict(thread="dm:"+member,through=item["id"]))
        f.restart()
        self.assertFalse(t.notes())

    def test_explicit_attachment_on_same_answer_is_visible_once(self):
        self.coalesced(False,True)

    def test_explicit_attachment_on_same_decision_is_visible_once(self):
        self.coalesced(True,True)

    def test_historical_answer_without_explicit_link_has_no_attachment(self):
        self.coalesced(False,False)

    def test_historical_decision_without_explicit_link_has_no_attachment(self):
        self.coalesced(True,False)

    def test_new_owner_request_can_open_the_same_attachment(self):
        t=self.fixture(updates.PrivateUpdates)
        f=t.f
        member="engineering"
        text="Caption brief attached."
        t.record(member,[updates.update(text,attach_work=-1)],deliverable=brief("Use the shorter caption."))
        original=t.notes()[0][0]
        with updates.org_store.database(f.path,write=True) as db:
            updates.org_chat.seen(db,dict(thread="dm:"+member,through=original))
        f.restart()
        question=f.ask(member,"Could you send the brief again?")
        report=t.record_report(member,text,question=question)
        self.attach_saved(t,member,text,1,[report])
        self.assertEqual(len(t.notes()),1)
        f.restart()
        self.web.service.swarm=f.swarm
        self.web.service.pool=f.path.pool
        for prefix in ("messages&member=","conversation&member=dm:"):
            first,_,reply=self.get(prefix+member)["items"]
            self.assertEqual(reply["answers"],[question])
            self.assertEqual(first["work"],reply["work"])
            self.assertEqual(self.get("briefing&item=update:"+str(reply["id"]))["work"]["body"],
                             "Use the shorter caption.")

    def test_explicit_correction_replaces_link_without_retargeting_the_old_message(self):
        t=self.fixture(updates.PrivateUpdates)
        t.record("engineering",[updates.update("First draft.",attach_work=-1)],deliverable=brief("Old caption"))
        first=t.notes()[0][0]
        read=f"briefing&item=update:{first}"
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        self.assertEqual(self.get(read)["work"]["body"],"Old caption")
        t.f.restart()
        t.record("engineering",[updates.update("Correction.",attach_work=-1)],deliverable=brief("New caption",1))
        second=t.notes()[1][0]
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        self.get(read,409)
        ref=dict(id=2,version=2,title="Caption check")
        for stale,current in self.pages("engineering"):
            self.assertNotIn("work",stale)
            self.assertTrue(stale["work_unavailable"])
            self.assertEqual(current["work"],ref)
        for stale, in self.pages("engineering",f"&before={second}"):
            self.assertNotIn("work",stale)
        detail=self.get(f"briefing&item=update:{second}")
        self.assertEqual(detail,dict(message_id=second,work=dict(ref,body="New caption")))
        t.f.request.assert_not_called()

    def test_existing_reviewed_work_rechecks_withdrawal_when_opened(self):
        t=self.fixture(reviewed.DirectReview)
        author=reviewed.ACTOR
        with org_store.database(t.f.path,write=True) as db:
            who=org_store.member(db,author)
            spec=org_work.prepare(dict(brief(reviewed.FACT),code="",fixture=""),None)
            work=org_work.save(db,t.f.now,who,spec,[])
            # Explicitly restore the existing reviewed work's exact archived
            # source receipt; the current owner never invents that dependency.
            event=db.execute("SELECT id FROM org_events WHERE kind='work' AND work_id=%s",(work,)).fetchone()[0]
            org_review_links.bind(db,event,{t.job})
            packet=updates.visible_update_context(db,who,t.f.now)
            archived.owner_update(db,t.f.now,who,packet,updates.update("Compatibility check attached.",attach_work=work),None)
        key=t.f.one("SELECT id FROM org_events WHERE kind='owner_update'")[0]
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        for item, in self.pages(author):
            self.assertEqual(item["work"],dict(id=1,version=1,title="Caption check"))
        read=f"briefing&item=update:{key}"
        self.assertEqual(self.get(read)["work"]["body"],reviewed.FACT)
        t.withdraw()
        t.f.restart()
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        self.get(read,409)
        for item, in self.pages(author):
            self.assertTrue(item["held"])
            self.assertNotIn("work",item)
            self.assertNotIn("Caption check",str(item))

    def test_not_a_general_work_reader_and_no_viewer_access(self):
        t=self.fixture(updates.PrivateUpdates)
        t.record("engineering",[updates.update(attach_work=-1)],deliverable=brief("Attached"))
        t.record("engineering",[updates.update("Separate update.")],deliverable=brief("Unattached"))
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        first,second=(item[0] for item in t.notes())
        for attached,plain in self.pages("engineering"):
            self.assertEqual(attached["work"]["id"],1)
            self.assertNotIn("work",plain)
        self.get(f"briefing&item=update:{second}",409)
        for event, in t.f.rows("SELECT id FROM org_events WHERE kind='work'"):
            self.get(f"briefing&item=update:{event}",409)
        for principal,status in ((replace(self.web.owner,role="viewer"),403),(None,401)):
            self.web.service.identity.validate.return_value=principal
            self.get(f"briefing&item=update:{first}",status)
