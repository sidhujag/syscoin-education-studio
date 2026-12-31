"""Ordinary owner writes must commit with their exact current cookie."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
from psycopg.pq import TransactionStatus

from studio import cloud, org_decisions, org_store, organization
from tests import shared_receipt_fixture, test_cloud_people, test_hosted_empty_archives
from tests.borrowed_fixture import setup_fixture


class OwnerCommits(TestCase):
    def revoke(self, web, endpoint, payload, state, check, *, module=org_store, projection=None):
        path=web.service.swarm.db_path
        client=web.client
        token=client.cookies[cloud.SESSION]
        other=web.open()
        web.login(client=other)
        other_token=other.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        original=module.database

        def saved():
            with org_store.database(path) as db:
                return state(db)

        before,revision=saved(),path.revision()
        projected=projection(other) if projection else None
        staged=[]
        @contextmanager
        def revoke_after_stage(location,write=False,**kwargs):
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    value=state(db)
                    self.assertNotEqual(value,before)
                    check(before,value)
                    self.assertIs(db._pg,web.pool.local.connection)
                    self.assertEqual(db._pg.info.transaction_status,TransactionStatus.INTRANS)
                    staged.append(value)
                    with ThreadPoolExecutor(1) as worker:
                        worker.submit(web.service.identity.logout,token).result(timeout=5)
                    self.assertIsNone(web.service.identity.validate(token))

        with patch.object(module,"database",side_effect=revoke_after_stage):
            reply=client.post(endpoint,json=payload)
        self.assertEqual(len(staged),1)
        self.assertIsNone(web.service.identity.validate(token))
        self.assertIsNotNone(web.service.identity.validate(other_token))
        if reply.status_code==200:
            self.assertEqual(saved(),staged[0])
            self.fail("Ordinary owner edit committed after its exact session was revoked.")
        self.assertEqual(reply.status_code,401,reply.text)
        self.assertEqual(saved(),before)
        self.assertEqual(path.revision(),revision)
        if projection:
            self.assertEqual(projection(other),projected)
        self.assertEqual(client.post(endpoint,json=payload).status_code,401)
        principal=web.service.identity.validate(other_token)
        with patch.object(web.service.identity,"_clock",return_value=principal.fresh_until):
            reply=other.post(endpoint,json=payload)
        self.assertEqual(reply.status_code,200,reply.text)
        check(before,saved())
        web.client=other
        return reply.json()

    def test_task_link_and_receipt_commit_with_current_owner(self):
        web=setup_fixture(self,test_cloud_people.Channels())
        founder=web.fixture.agents["coordinator"].work
        task=founder.publish(dict(kind="opportunity",title="Verify the guide",
            body="Check the caption.",expected="Reviewed caption"),
            grant=founder.sync()["grant"],operation="fence-publish")["id"]
        key=f"peer:{task}"
        event=web.owner_post("group-message",group_id=web.room,revision=1,
                             body="Current caption review.")["event_id"]
        thread=f"group:{web.room}"
        api=test_cloud_people.API
        card=web.ok(web.client.get(api+"worklog&item="+key))["card"]
        payload=dict(key=key,stamp=card["stamp"],thread=thread,event=event,
                     link=True,operation="fence-link")

        def state(db):
            return (tuple(map(tuple,db.execute("""SELECT task,event,thread,actor FROM org_task_threads
                         WHERE task=%s AND event=%s""",(key,event)))),
                    tuple(map(tuple,db.execute("""SELECT actor,operation,fingerprint FROM org_task_link_ops
                         WHERE actor='owner' AND operation IN ('fence-link','fence-unlink') ORDER BY operation"""))))

        def linked(before,after):
            self.assertEqual(before,((),()))
            self.assertEqual(after[0],((key,event,thread,"owner"),))
            self.assertEqual(len(after[1]),1)
            self.assertEqual(after[1][0][:2],("owner","fence-link"))

        result=self.revoke(web,api+"task-link",payload,state,linked)
        self.assertTrue(result["linked"])
        self.assertTrue(web.ok(web.client.post(api+"task-link",json=payload))["replay"])
        updated=web.ok(web.client.get(api+"worklog&item="+key))["card"]
        unlink=dict(payload,stamp=updated["stamp"],link=False,operation="fence-unlink")
        self.assertFalse(web.ok(web.client.post(api+"task-link",json=unlink))["linked"])
        self.assertTrue(web.ok(web.client.post(api+"task-link",json=unlink))["replay"])
        with org_store.database(web.service.swarm.db_path) as db:
            links,receipts=state(db)
        self.assertFalse(links)
        self.assertEqual(len(receipts),2)

    def test_current_question_answer_and_unread_direction_commit_with_owner(self):
        web=setup_fixture(self,test_cloud_people.Channels())
        path=web.service.swarm.db_path
        now=web.fixture.now
        with org_store.database(path,write=True) as db:
            question=org_store.event(db,now,web.engineering,"owner","Preview audience",
                                     "Should we keep the preview internal?",attention=True)
            shared_receipt_fixture.direct(db,now,question)
            card=next(org_decisions.owner_requests(db,now,question))
            version=org_store.settings(db)["version"]
        payload=dict(request_id="fence-decision",version=version,event_id=question,
            revision=card["revision"],member_id=card["lead_id"],work_id=card["work_id"],
            work_version=card["work_version"],body="Keep the preview internal.")

        def state(db):
            answers=tuple(map(tuple,db.execute("""SELECT id,member_id,kind,peer_id,body,unread FROM org_events
                WHERE reply_to=%s AND member_id='owner' ORDER BY id""",(question,))))
            receipts=tuple(map(tuple,db.execute("SELECT request_id,digest,response FROM org_receipts WHERE request_id=%s",
                                               (payload["request_id"],))))
            logs=tuple(map(tuple,db.execute("""SELECT event_id,thread FROM org_chat_log WHERE event_id=%s OR event_id
                IN (SELECT id FROM org_events WHERE reply_to=%s AND member_id='owner') ORDER BY event_id""",
                (question,question))))
            delivery=tuple(map(tuple,db.execute("""SELECT event_id FROM org_delivery WHERE event_id IN
                (SELECT id FROM org_events WHERE reply_to=%s AND member_id='owner') ORDER BY event_id""",(question,))))
            return (db.execute("SELECT resolved_at FROM org_events WHERE id=%s",(question,)).fetchone()[0],
                    answers,receipts,logs,delivery)

        def answered(before,after):
            self.assertIsNone(before[0])
            self.assertFalse(before[1] or before[2] or before[4])
            self.assertIsNotNone(after[0])
            answer,=after[1]
            self.assertEqual(answer[1:],("owner","decision",web.engineering,payload["body"],1))
            self.assertEqual(len(after[2]),1)
            self.assertEqual(after[2][0][0],payload["request_id"])
            self.assertIn((question,"dm:"+web.engineering),after[3])
            self.assertIn((answer[0],"dm:"+web.engineering),after[3])
            self.assertFalse(after[4])  # A local unread direction, not a provider delivery.

        api=test_cloud_people.API+"decision"
        result=self.revoke(web,api,payload,state,answered,module=organization)
        self.assertEqual(web.ok(web.client.post(api,json=payload)),result)
        with org_store.database(path) as db:
            actual=state(db)
        self.assertEqual(actual[1][0][0],result["event_id"])
        self.assertEqual(len(actual[1]),1)

    def archive(self, *, restoring):
        web=setup_fixture(self,test_hosted_empty_archives.ArchiveHTTP())
        web.seed(1)
        web.login()
        url=test_hosted_empty_archives.URL
        preview=web.client.get(url).json()["empty_archives"]
        row,=preview["rows"]
        group=row["group_id"]
        path=web.service.swarm.db_path
        with org_store.database(path) as db:
            event=db.execute("SELECT event_id FROM org_chat_log WHERE thread=%s",(f"group:{group}",)).fetchone()[0]
        payload=dict(archives=preview["digest"],selected=[row["key"]])

        def state(db):
            return (tuple(map(tuple,db.execute("SELECT * FROM org_chat_groups WHERE id=%s",(group,)))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_chat_members WHERE group_id=%s ORDER BY ordinal",(group,)))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_chat_log WHERE event_id=%s",(event,)))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_events WHERE id=%s",(event,)))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_closed_chats WHERE id=%s",(group,)))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_chat_trash ORDER BY id"))),
                    tuple(map(tuple,db.execute("SELECT * FROM org_delivery WHERE event_id=%s",(event,)))))

        def moved(before,after,*,restore=False):
            if restore:
                self.assertTrue(before[4] and before[5])
                self.assertFalse(after[4] or after[5])
                self.assertTrue(after[1])
                self.assertIn(f"group:{group}",after[2][0])
            else:
                self.assertFalse(before[4] or before[5])
                self.assertTrue(before[1])
                self.assertFalse(after[1])
                self.assertEqual(len(after[4]),1)
                self.assertEqual(len(after[5]),1)
                self.assertIn(f"trash:group:{group}",after[2][0])
                self.assertFalse(after[6])

        if restoring:
            first=web.client.post(url,json=payload)
            self.assertEqual(first.status_code,200,first.text)
            payload={"restore":first.json()["deleted"]}
        result=self.revoke(web,url,payload,state,lambda before,after:moved(before,after,restore=restoring),
                           projection=lambda client:client.get(url).json())
        page=web.client.get(url).json()
        if restoring:
            self.assertTrue(result["restored"])
            self.assertEqual(page["empty_archives"]["total"],1)
            self.assertFalse(page["deleted"])
            self.assertEqual(web.client.post(url,json=payload).status_code,409)
        else:
            self.assertEqual(result["count"],1)
            self.assertEqual(len(page["deleted"]),1)
            self.assertNotIn("empty_archives",page)
            self.assertEqual(web.client.post(url,json=payload).json(),result)

    def test_archive_trash_move_commits_with_current_owner(self):
        self.archive(restoring=False)

    def test_archive_trash_restore_commits_with_current_owner(self):
        self.archive(restoring=True)
