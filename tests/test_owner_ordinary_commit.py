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

    def owner_message(self, *, group):
        web=setup_fixture(self,test_cloud_people.Channels())
        path=web.service.swarm.db_path
        api=test_cloud_people.API
        version=web.ok(web.client.get(api+"settings"))["version"]
        payload=dict(version=version,request_id="fence-owner-group" if group else "fence-owner-dm",
                     body="Exact current fictional group check." if group else "Exact current fictional private check.")
        if group:
            payload.update(group_id=web.room,revision=1,mentions=[web.engineering])
        else:
            payload.update(member_id=web.engineering)
        thread=f"group:{web.room}" if group else "dm:"+web.engineering
        def state(db):
            events=tuple(map(tuple,db.execute("""SELECT id,member_id,kind,peer_id,body,unread FROM org_events
                WHERE member_id='owner' AND body=%s ORDER BY id""",(payload["body"],))))
            ids=[r[0] for r in events]
            logs=tuple(map(tuple,db.execute("SELECT event_id,thread FROM org_chat_log WHERE event_id=ANY(%s::bigint[]) ORDER BY event_id",(ids,))))
            routes=tuple(map(tuple,db.execute("SELECT event,member,room FROM org_chat_routes WHERE event=ANY(%s::bigint[]) ORDER BY event,member",(ids,))))
            receipts=tuple(map(tuple,db.execute("SELECT request_id,digest,response FROM org_receipts WHERE request_id=%s",(payload["request_id"],))))
            delivery=tuple(map(tuple,db.execute("SELECT event_id FROM org_delivery WHERE event_id=ANY(%s::bigint[]) ORDER BY event_id",(ids,))))
            return events,logs,routes,receipts,delivery
        def sent(before,after):
            self.assertEqual(before,((),(),(),(),()))
            event,=after[0]
            self.assertEqual(event[1:],("owner","group" if group else "message",None if group else web.engineering,payload["body"],0 if group else 1))
            self.assertEqual(after[1],((event[0],thread),))
            self.assertEqual(after[2],((event[0],web.engineering,web.room),) if group else ())
            self.assertEqual(len(after[3]),1)
            self.assertEqual(after[3][0][0],payload["request_id"])
            self.assertFalse(after[4])
        endpoint=api+("group-message" if group else "message")
        result=self.revoke(web,endpoint,payload,state,sent,module=organization)
        self.assertEqual(web.ok(web.client.post(endpoint,json=payload)),result)
        with org_store.database(path) as db:
            final=state(db)
        sent(((),(),(),(),()),final)
        self.assertEqual(final[0][0][0],result["event_id"])

    def test_owner_direct_message_and_receipt_commit_with_current_cookie(self):
        self.owner_message(group=False)

    def test_owner_group_message_and_route_commit_with_current_cookie(self):
        self.owner_message(group=True)

    def test_owner_group_membership_and_receipt_commit_with_current_cookie(self):
        web=setup_fixture(self,test_cloud_people.Channels())
        path=web.service.swarm.db_path
        api=test_cloud_people.API
        payload=dict(action="remove_group",group_id=web.room,revision=1,
            members=[web.marketing],teams=[],request_id="fence-owner-membership",
            version=web.ok(web.client.get(api+"settings"))["version"])
        def state(db):
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(web.room,)).fetchone()[0]
            members=tuple(map(tuple,db.execute("SELECT member_id,joined_after,seen FROM org_chat_members WHERE group_id=%s ORDER BY member_id",(web.room,))))
            changes=tuple(map(tuple,db.execute("SELECT revision,actor,action,members FROM org_chat_changes WHERE room=%s ORDER BY revision",(web.room,))))
            receipts=tuple(map(tuple,db.execute("SELECT request_id,digest,response FROM org_receipts WHERE request_id=%s",(payload["request_id"],))))
            return revision,members,changes,receipts
        def removed(before,after):
            self.assertEqual(before[0],1)
            self.assertEqual({r[0] for r in before[1]},{web.engineering,web.marketing})
            self.assertEqual(after[0],2)
            self.assertEqual(after[1],tuple(r for r in before[1] if r[0]!=web.marketing))
            self.assertEqual(after[2],before[2]+((2,"owner","removed",org_store.compact([web.marketing])),))
            self.assertFalse(before[3])
            self.assertEqual(len(after[3]),1)
            self.assertEqual(after[3][0][0],payload["request_id"])
        result=self.revoke(web,api+"group",payload,state,removed,module=organization)
        self.assertEqual((result["group_id"],result["removed"]),(web.room,1))
        with org_store.database(path) as db:
            saved=state(db)
        self.assertEqual(web.ok(web.client.post(api+"group",json=payload)),result)
        with org_store.database(path) as db:
            self.assertEqual(state(db),saved)

    def test_owner_attachment_removal_commits_with_current_cookie(self):
        from base64 import b64encode
        from uuid import uuid4
        from studio import agent_messages, cloud_media
        web=setup_fixture(self,test_cloud_people.Channels())
        api=test_cloud_people.API
        worker=web.fixture.agents["engineering"]
        agent_messages.poll(worker,worker.transport,media_previews=True)
        key=str(uuid4())
        data=b"\x89PNG\r\n\x1a\nfictional synthetic bytes"
        preview=b"\xff\xd8\xfffixture\xff\xd9"
        enc=lambda b:b64encode(b).decode()
        web.ok(web.client.post(api+"upload",json=dict(id=key,part=0,mime="image/png",size=len(data),preview=enc(preview),data=enc(data))))
        sent=web.owner_post("message",member_id=web.engineering,body="Synthetic attachment to remove.",media=[key])
        event=sent["event_id"]
        payload=dict(id=key,event_id=event,confirm=True)
        token=web.client.cookies[cloud.SESSION]
        other=web.open()
        web.login(client=other)
        other_token=other.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        def state(pg=None):
            if pg is None:
                with web.pool.connection() as connection:
                    return state(connection)
            row=tuple(pg.execute("SELECT size,preview,event_id,position FROM studio_media WHERE id=%s",(key,)).fetchone())
            chunks=tuple(map(tuple,pg.execute("SELECT part,data FROM studio_media_chunk WHERE id=%s ORDER BY part",(key,))))
            return row,chunks
        before=state()
        self.assertEqual(before,((len(data),preview,event,0),((0,data),)))
        deleted=((0,b"",event,0),())
        original=cloud_media.remove
        staged=[]
        def revoke_after_stage(pg,values):
            result=original(pg,values)
            self.assertIs(pg,web.pool.local.connection)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            staged.append(state(pg))
            self.assertEqual(staged[-1],deleted)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(web.service.identity.logout,token).result(timeout=5)
            self.assertIsNone(web.service.identity.validate(token))
            return result
        with patch.object(cloud_media,"remove",side_effect=revoke_after_stage):
            reply=web.client.post(api+"remove-media",json=payload)
        self.assertEqual(staged,[deleted])
        self.assertIsNotNone(web.service.identity.validate(other_token))
        if reply.status_code==200:
            self.assertEqual(state(),deleted)
            self.fail("Attachment removal committed after its exact ordinary owner session was revoked.")
        self.assertEqual(reply.status_code,401,reply.text)
        self.assertEqual(state(),before)
        self.assertEqual(web.client.post(api+"remove-media",json=payload).status_code,401)
        principal=web.service.identity.validate(other_token)
        with patch.object(web.service.identity,"_clock",return_value=principal.fresh_until):
            reply=other.post(api+"remove-media",json=payload)
        self.assertEqual(reply.status_code,200,reply.text)
        self.assertEqual(state(),deleted)
        self.assertEqual(web.ok(other.post(api+"remove-media",json=payload)),{"ok":True})
        self.assertEqual(state(),deleted)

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
