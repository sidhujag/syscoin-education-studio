"""Owner history does not expose documents outside an exact authorized decision."""
from dataclasses import replace
from unittest import TestCase

from tests import test_cloud_portal_requests as web, test_org_owner_updates as updates
from studio import org_chat, org_store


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

    def coalesced(self,decision):
        t=self.fixture(updates.PrivateUpdates)
        f=t.f
        member="engineering"
        text="Is the new caption ready?" if decision else "We revised the caption."
        question=None if decision else f.ask(member,"What changed?")
        work=t.save_work(member,brief("Revised caption"))
        report=t.record_report(member,text,question=question,decision=decision,work=work if decision else None)
        self.assertFalse(t.notes())
        f.restart()
        self.web.service.swarm=f.swarm
        self.web.service.pool=f.path.pool
        for prefix in ("messages&member=","conversation&member=dm:"):
            page=self.get(prefix+member)
            item,=[m for m in page["items"] if m["member_id"]==member]
            self.assertEqual(item["body"],text)
            self.assertEqual(item["id"],report)
            self.assertNotIn("work",item)
            self.assertNotIn("work_unavailable",item)
            self.get(f"briefing&item=update:{report}",400)
        with org_store.database(f.path,write=True) as db:
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],1)
            org_chat.seen(db,dict(thread="dm:"+member,through=report))
        f.restart()
        self.assertFalse(t.notes())

    def test_historical_answer_without_explicit_link_has_no_attachment(self):
        self.coalesced(False)

    def test_historical_decision_without_explicit_link_has_no_attachment(self):
        self.coalesced(True)

    def test_decision_keeps_its_exact_revision_without_retargeting_the_chat(self):
        t=self.fixture(updates.PrivateUpdates)
        member="engineering"
        work=t.save_work(member,brief("Old caption"))
        first=t.record_report(member,"First draft.",decision=True,work=work)
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        read=f"briefing&item=decision:{first}"
        self.assertEqual(self.get(read)["work"]["body"],"Old caption")
        t.f.restart()
        revised=t.save_work(member,brief("New caption",work))
        second=t.record_report(member,"Correction.",decision=True,work=revised)
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        self.get(read,409)
        detail=self.get(f"briefing&item=decision:{second}")
        self.assertEqual((detail["work_id"],detail["work_version"],detail["work"]["body"]),
                         (revised,2,"New caption"))
        for prefix in ("messages&member=","conversation&member=dm:"):
            for before,ids in (("",[first,second]),(f"&before={second}",[first])):
                items=self.get(prefix+member+before)["items"]
                self.assertEqual([m["id"] for m in items],ids)
                for item in items:
                    self.assertNotIn("work",item)
                    self.assertNotIn("work_unavailable",item)
        t.f.request.assert_not_called()

    def test_not_a_general_work_reader_and_no_viewer_access(self):
        t=self.fixture(updates.PrivateUpdates)
        work=t.save_work("engineering",brief("Private decision evidence"))
        first=t.record_report("engineering","Review",decision=True,work=work)
        self.web.service.swarm=t.f.swarm
        self.web.service.pool=t.f.path.pool
        for event, in t.f.rows("SELECT id FROM org_events WHERE kind='work'"):
            self.get(f"briefing&item=update:{event}",400)
            self.get(f"briefing&item=decision:{event}",409)
        for principal,status in ((replace(self.web.owner,role="viewer"),403),(None,401)):
            self.web.service.identity.validate.return_value=principal
            self.get(f"briefing&item=decision:{first}",status)
            self.get(f"briefing&item=update:{first}",status)
