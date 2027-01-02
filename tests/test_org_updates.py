"""Signed exchanges and notification isolation on disposable native PostgreSQL."""
from tests.borrowed_fixture import setup_fixture
from tests import seeded_roster
import asyncio
import os
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_peers, agent_resources
from studio import cloud_updates, org_chat, org_peer_compute, org_store as store, org_updates, pg_workspace
from tests import test_peer_compute as cpu, test_peer_hosts, test_peer_placement, test_peer_tasks
from tests import test_peer_services
from tests.independent_fixtures import current, place
from tests.native_pg_fixture import native_workspace
from tests.test_peer_records import need, records


class ChannelStateUpdates(TestCase):
    def test_signed_mention_callback_measures_exact_final_journal_placements(self):
        import json
        from studio import org_coord_events as coord
        from tests.test_agent_chat import Channels
        from tests.native_signed_checks import measured, assert_read_only

        f=setup_fixture(self,Channels())
        p=f.team
        room=f.create()
        f.join(room,f.ada,f.bob)
        ada,bob=f.ids["Ada"],f.ids["Bob"]
        collect,placed,recipients=org_updates.collect,org_updates._placed,coord.recipients
        targets=org_updates._coord_targets

        def sample(label):
            captured=[]
            def observe(db,watched):
                changes=org_updates._changed(db,watched)
                if not changes.get("coord_audience"):
                    return collect(db,watched)
                projection,callback,selected=[],[],[]
                def measure_placed(db,*,actors=None):
                    work=[]
                    with measured(db,work=work):
                        rows=placed(db,actors=actors)
                    projection.append((None if actors is None else sorted(actors),len(rows),sum(work)))
                    return rows
                def measure_recipients(db,now,event,current):
                    work,sql=[],[]
                    with measured(db,sql=sql,work=work):
                        rows=list(recipients(db,now,event,current))
                    assert_read_only(sql)
                    callback.append((event,len(current),len(rows),sum(work)))
                    return rows
                def measure_targets(db):
                    work,sql=[],[]
                    with measured(db,work=work,sql=sql):
                        found=targets(db)
                    assert_read_only(sql)
                    selected.append((found,sum(work)))
                    return found
                with patch.object(org_updates,"_placed",side_effect=measure_placed), patch.object(
                        coord,"recipients",side_effect=measure_recipients), patch.object(
                        org_updates,"_coord_targets",side_effect=measure_targets):
                    result=collect(db,watched)
                event,=changes["coord_audience"]
                kind=json.loads(db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(event,)).fetchone()[0])["type"]
                audience=set(r[0] for r in db.execute("""SELECT a.member FROM org_coord_audience c
                    JOIN org_arrivals a ON a.id=c.applicant WHERE c.event=%s""",(event,)))
                self.assertEqual(kind,"channel.mention")
                self.assertEqual(audience,{bob})
                applicants={r[0] for r in db.execute("SELECT applicant FROM org_coord_audience WHERE event=%s",(event,))}
                captured_applicants={int(r[0]) for r in db.execute("""SELECT prior FROM pg_temp.studio_changes
                    WHERE source='coord_audience' AND ref=to_jsonb(%s::bigint)""",(event,))}
                self.assertEqual(captured_applicants,applicants)
                self.assertEqual(result,("chat",{bob:"chat"}))
                self.assertEqual(set(changes),{"chat_log","coord_audience"})
                print("COORD_MENTION_JOURNAL",label,sorted(changes),projection,callback,selected,flush=True)
                captured.append((event,projection,callback,selected))
                return result

            with patch.object(org_updates,"collect",side_effect=observe), patch.object(cloud_updates,"publish") as publish:
                msg=f.ada.chat.post(f.ada.chat.get(room),"Current fictional report "+label+".",
                                    operation="measure-mention-"+label,mentions=[bob])
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[2:],("chat",{bob:"chat"}))
            event,projection,callback,selected=captured.pop()
            self.assertFalse(captured)
            self.assertEqual(set(f.bob.event_stamps([event])),{event})
            self.assertEqual(f.cam.event_stamps([event]),{})
            addressed=next(m for m in f.bob.inbox()["result"]["messages"] if m["id"]==msg["event_id"])
            f.bob.reply(addressed["id"],"",source=addressed["source"])
            return projection,callback,selected

        small,small_cb,small_selected=sample("small")
        with p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"unrelated-callback-{i:05d}" for i in range(4096)]
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at) VALUES(%s,%s,'engineering','staff',%s,
                'Fixture engineer','Global','','',1,%s)""",
                ((actor,ada,f"Unrelated active worker {i}",p.now) for i,actor in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((p.batch,actor,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
                  p.now+3600,p.now) for i,actor in enumerate(actors)))
            db.execute("ANALYZE org_members,org_arrivals")
        dense,dense_cb,dense_selected=sample("dense")
        self.assertEqual(len(small),1)
        self.assertEqual(len(dense),1)
        self.assertEqual(small[0][:2],([bob],1))
        self.assertEqual(dense[0][:2],([bob],1))
        self.assertLessEqual(dense[0][2],small[0][2]*2+100)
        self.assertEqual(len(small_cb),1)
        self.assertEqual(len(dense_cb),1)
        self.assertEqual(small_cb[0][1:3],(1,1))
        self.assertEqual(dense_cb[0][1:3],(1,1))
        self.assertLessEqual(dense_cb[0][3],small_cb[0][3]*2+100)
        self.assertEqual(len(small_selected),1)
        self.assertEqual(len(dense_selected),1)
        self.assertEqual(small_selected[0][0],(bob,))
        self.assertEqual(dense_selected[0][0],(bob,))
        self.assertLessEqual(dense_selected[0][1],small_selected[0][1]*2+100)

        # Only the final transaction journal is authoritative. A real
        # immutable audience INSERT within a rolled-back savepoint must not
        # leave either an applicant candidate or a published hint.
        with patch.object(cloud_updates,"publish") as publish:
            with p.db() as db:
                event=dense_cb[0][0]
                payload=json.loads(db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(event,)).fetchone()[0])
                audience=dict(db.execute("SELECT applicant,pin FROM org_coord_audience WHERE event=%s",(event,)))
                db.execute("SAVEPOINT rolled_callback")
                rolled=coord.emit(db,p.now,ada,payload["type"],payload["object"],payload["revision"],
                                  payload["facts"],audience,expires=payload["expires"])
                self.assertEqual({int(r[0]) for r in db.execute("""SELECT prior FROM pg_temp.studio_changes
                    WHERE source='coord_audience' AND ref=to_jsonb(%s::bigint)""",(rolled,))},set(audience))
                db.execute("ROLLBACK TO rolled_callback")
                db.execute("RELEASE rolled_callback")
                self.assertFalse(db.execute("""SELECT 1 FROM pg_temp.studio_changes
                    WHERE source='coord_audience' AND ref=to_jsonb(%s::bigint)""",(rolled,)).fetchone())
                self.assertFalse(db.execute("SELECT 1 FROM org_coord_events WHERE event=%s",(rolled,)).fetchone())
            publish.assert_not_called()

    def test_exact_branch_author_projection_matches_current_roster_and_private_reader(self):
        from studio import org_people_view, org_replies
        from tests.test_agent_chat import Channels

        f=setup_fixture(self,Channels())
        p=f.team
        room=f.create()
        f.join(room,f.ada,f.bob)
        bob,cam=f.ids["Bob"],f.ids["Cam"]
        root=f.ada.chat.post(f.ada.chat.get(room),"Earlier fictional root.",operation="author-root")["event_id"]
        f.join(room,f.ada,f.cam,"author-cam")
        with p.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            child=org_chat.post(db,p.now,dict(group_id=room,revision=rev,body="Later child.",
                reply_to=root),answer=True)["event_id"]
            floors=dict(db.execute("SELECT member_id,joined_after FROM org_chat_members WHERE group_id=%s",(room,)))
        current=f.cam.chat.post(f.cam.chat.get(room),"Current fictional root.",operation="author-current")["event_id"]
        branches={(room,floors[bob]):[root,child,current],(room,floors[cam]):[root,child,current]}

        def compare(*,retain=False):
            with store.database(p.path) as db:
                # The old complete current-roster view is the exact oracle
                # inside this same read transaction, not a guessed recipient.
                names=org_people_view._names(org_people_view._members(db))
                expected={scope:org_people_view._Room(db,p.now,dict(id=scope[0],joined_after=scope[1]),
                    names,committed=True,retain_authors=retain).discussion.visible(ids)
                    for scope,ids in branches.items()}
                actual=org_replies.visible_branches(db,p.now,branches,committed=True,retain_authors=retain)
                self.assertEqual(actual,expected)
                return actual

        initial=compare()
        self.assertEqual(initial[room,floors[bob]],{root,child,current})
        self.assertEqual(initial[room,floors[cam]],{current})
        with p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(cam,))
        denied=compare()
        self.assertEqual(denied[room,floors[bob]],{root,child})
        self.assertEqual(denied[room,floors[cam]],set())
        self.assertEqual(compare(retain=True),denied)
        with p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(cam,))
            store.retire(db,p.now,store.member(db,cam),"Retired.",False,owner=True)
        # Cam's retired placement is no longer a current recipient. Compare
        # only Bob's surviving stay; retained-author history is distinct from
        # an actionable current-source reply.
        del branches[room,floors[cam]]
        self.assertEqual(compare(),{(room,floors[bob]):{root,child}})
        self.assertEqual(compare(retain=True),{(room,floors[bob]):{root,child,current}})

    def test_signed_agreement_callback_batches_exact_current_room_recipients(self):
        from studio import org_coord_events as coord
        from tests.test_agent_chat import Channels
        from tests.native_signed_checks import measured, assert_read_only

        f = Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p = f.team
        room = f.create()
        f.join(room, f.ada, f.bob)
        # A native signed accept permits at most 64 active agent members.
        # Ada and Bob occupy two of those seats, so seed the remaining 62.
        actors = [f"fanout-{i:03d}" for i in range(62)]
        # Bulk equivalent of occupied independent seats, with their actual
        # membership marker. Only Ada and Bob need personal signed clients.
        with p.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                VALUES(%s,%s,'engineering','staff',%s,'Fixture engineer','Global','','',1,%s)""",
                ((actor, f.ids["Ada"], f"Fanout worker {i}", p.now) for i,actor in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                    invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((p.batch, actor, f"{i+10000:064x}", f"{i+20000:064x}", f"{i+30000:032x}",
                  p.now+3600, p.now) for i,actor in enumerate(actors)))
            boundary = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.executemany("INSERT INTO org_chat_members(group_id,member_id,joined_after,seen) VALUES(%s,%s,%s,%s)",
                           ((room,actor,boundary,boundary) for actor in actors))
            db.execute("UPDATE org_chat_groups SET revision=revision+1 WHERE id=%s",(room,))
            org_chat.membership(db,p.now,room,"owner","added",actors)
        f.ada.chat.post(f.ada.chat.get(room),"Review the current release.",operation="fanout-report")

        expected = {f.ids["Ada"], f.ids["Bob"], *actors}
        original = coord.recipients
        observed = []
        def paired(db, now, event, placed):
            # The real signed writer is still in its final-image collection
            # transaction. Measure real reads without EXPLAIN or timing noise.
            old, new = [], []
            with patch.object(coord,"_recipient_memos",return_value={}):
                with measured(db,sql=old):
                    scalar = list(original(db,now,event,placed))
            with measured(db,sql=new):
                actual = list(original(db,now,event,placed))
            self.assertCountEqual(actual,scalar)
            self.assertEqual(set(actual),expected)
            self.assertLess(len(new)*3,len(old))
            print("signed callback recipient queries:", len(actual), len(old), len(new))
            assert_read_only(old)
            assert_read_only(new)
            observed.append(event)
            return actual

        view = f.ada.chat.get(room)
        self.assertEqual({m["id"] for m in view["members"]},expected)
        self.assertEqual(len(view["members"]),64)
        with patch.object(coord,"recipients",side_effect=paired), patch.object(cloud_updates,"publish") as publish:
            f.ada.chat.conclude(view,operation="fanout-agreement")
        self.assertEqual(len(observed),1)
        publish.assert_called_once()
        self.assertEqual(publish.call_args.args[2:],("chat",dict.fromkeys(expected,"chat")))
        event = observed[0]
        self.assertEqual(set(f.bob.event_stamps([event])),{event})
        self.assertEqual(f.cam.event_stamps([event]),{})

        # A new transaction must not reuse prior room or placement facts.
        f.ada.chat.remove(f.ada.chat.get(room),f.ids["Bob"],operation="fanout-remove")
        self.assertEqual(f.bob.event_stamps([event]),{})
        self.assertEqual(len(f.ada.chat.get(room)["members"]),63)
        contact,=f.ada.chat.contacts(ids=[f.ids["Bob"]])["items"]
        invited=f.ada.chat.invite(f.ada.chat.get(room),contact,operation="fanout-rejoin")
        invitation=next(x for x in f.bob.chat.invitations()["items"] if x["id"]==invited["invitation"])
        f.bob.chat.accept(invitation,operation="fanout-rejoin-accept")
        self.assertEqual({m["id"] for m in f.bob.chat.get(room)["members"]},expected)
        self.assertEqual(f.bob.event_stamps([event]),{})
        with p.db() as db:
            prior = org_updates._placed(db)
            retired = actors[0]
            self.assertIn(retired,prior)
            # Retain the exact historical audience and old placed arrival,
            # while recording the same valid roster fields as retirement.
            db.execute("UPDATE org_members SET active=0,retired_at=%s,reason=%s WHERE id=%s",
                       (p.now,"Fixture retired seat.",retired))
            self.assertTrue(db.execute("""SELECT 1 FROM org_coord_audience
                WHERE event=%s AND applicant=%s""",(event,prior[retired])).fetchone())
            placed = org_updates._placed(db)
            self.assertNotIn(retired,placed)
            remaining = expected-{f.ids["Bob"],retired}
            self.assertEqual(set(coord.recipients(db,p.now,event,placed)),remaining)
            self.assertEqual(set(coord.recipients(db,p.now,event,prior)),remaining)

    def test_signed_channel_callbacks_scope_current_audience_lineage(self):
        import json
        from studio import org_coord_events as coord, org_peer_access as access, org_roster
        from tests.test_agent_chat import Channels

        f=setup_fixture(self,Channels())
        p=f.team
        room=f.create()
        f.join(room,f.ada,f.bob)
        ada,bob=f.ids["Ada"],f.ids["Bob"]
        unrelated="coord-unrelated"
        with p.db() as db:
            db.execute(org_roster._INSERT,(unrelated,"coordinator","studio","staff",
                "Unrelated callback worker","Reviewer","Global","","",p.now))
            db.execute("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                (p.batch,unrelated,"3"*32,"4"*64,"5"*32,p.now+3600,p.now))
        actual=coord.recipients
        project=access._roster_projection
        observed={}
        narrow={"channel.membership","channel.agreement","channel.mention"}

        def recipients(db,now,event,placed):
            kind=json.loads(db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(event,)).fetchone()[0])["type"]
            projections=[]
            def record(db,actors=None):
                result=project(db,actors)
                projections.append((actors is None,set(result[0])))
                return result
            with patch.object(access,"_roster_projection",side_effect=record):
                result=list(actual(db,now,event,placed))
            if kind in narrow:
                # Independently follow the original current recipient paths,
                # including ancestors but not an unrelated placed worker.
                audience={actor for actor,ident in db.execute("""SELECT a.member,a.id
                    FROM org_coord_audience c JOIN org_arrivals a ON a.id=c.applicant
                    WHERE c.event=%s AND a.state='placed'""",(event,)) if placed.get(actor)==ident}
                expected={r["id"] for actor in audience for r in org_roster._lineage(db,actor)}
                self.assertEqual(projections[0],(False,expected))
                self.assertNotIn(unrelated,expected)
            elif kind=="channel.invited":
                self.assertTrue(projections[0][0])
                self.assertIn(unrelated,projections[0][1])
            self.assertNotIn(unrelated,result)
            observed[kind]=(event,result)
            return result

        with patch.object(coord,"recipients",side_effect=recipients):
            msg=f.ada.chat.post(f.ada.chat.get(room),"Current report.",operation="scope-mention",mentions=[bob])
            mention,targets=observed["channel.mention"]
            self.assertEqual(targets,[bob])
            addressed=next(m for m in f.bob.inbox()["result"]["messages"] if m["id"]==msg["event_id"])
            self.assertTrue(addressed["can_acknowledge"])
            self.assertEqual(set(f.bob.event_stamps([mention])),{mention})
            self.assertEqual(f.dan.event_stamps([mention]),{})
            self.assertEqual(f.bob.reply(addressed["id"],"",source=addressed["source"])["result"]["state"],"read")
            self.assertFalse(f.ada.chat.conclude(f.ada.chat.get(room),operation="scope-agreement")["concluded"])
            self.assertTrue(f.bob.chat.conclude(f.bob.chat.get(room),operation="scope-final")["concluded"])
            agreement,targets=observed["channel.agreement"]
            self.assertCountEqual(targets,[ada,bob])
            f.owner_group(room,"archive_group")
            f.owner_group(room,"restore_group")
            f.ada.chat.remove(f.ada.chat.get(room),bob,operation="scope-remove")
            self.assertEqual(f.bob.event_stamps([mention,agreement]),{})
            self.assertIn("channel.membership",observed)
            contact,=f.ada.chat.contacts(ids=[bob])["items"]
            invite=f.ada.chat.invite(f.ada.chat.get(room),contact,operation="scope-invite")
            self.assertEqual(observed["channel.invited"][1],[bob])
            offered=next(i for i in f.bob.chat.invitations()["items"] if i["id"]==invite["invitation"])
            self.assertEqual(f.bob.chat.accept(offered,operation="scope-rejoin")["state"],"accepted")
            self.assertEqual(f.bob.event_stamps([mention,agreement]),{})
        p.share(False)
        with p.db() as db:
            placed=org_updates._placed(db)
            self.assertIn(unrelated,placed)
            self.assertNotIn(bob,recipients(db,p.now,mention,placed))
            self.assertNotIn(bob,recipients(db,p.now,agreement,placed))

    def test_signed_dm_and_mention_do_not_rewrite_the_recipient_record(self):
        from concurrent.futures import ThreadPoolExecutor
        from tests.test_agent_chat import Channels
        f=Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        room=f.create()
        f.join(room,f.ada,f.bob)
        p=f.team
        bob=f.ids["Bob"]
        view=f.ada.chat.get(room)
        pool=p.path.pool

        def committed(operation):
            # Exact real signed endpoints, each on its own PG transaction.
            # The bound detects a lock dependency, not wall-clock speed.
            with pool.connection() as pg:
                pg.execute("SET LOCAL lock_timeout='2s'")
                return operation()

        with patch.object(cloud_updates,"publish") as publish, ThreadPoolExecutor(max_workers=1) as worker:
            with pool.connection() as held:
                original=held.execute("SELECT xmin::text FROM org_members WHERE id=%s FOR NO KEY UPDATE",(bob,)).fetchone()[0]
                dm=worker.submit(committed,lambda:f.ada.post(bob,"Current signed DM.",operation="scheduler-free-dm",needs_reply=True)).result(timeout=10)
                note=worker.submit(committed,lambda:f.ada.chat.post(view,"Current signed mention.",operation="scheduler-free-group",mentions=[bob])).result(timeout=10)
                self.assertEqual(held.execute("SELECT xmin::text FROM org_members WHERE id=%s",(bob,)).fetchone()[0],original)
            hints=[call.args[3] for call in publish.call_args_list]
            self.assertEqual(len(hints),2)
            self.assertTrue(all(h.get(bob)=="chat" and f.ids["Dan"] not in h for h in hints))
        events={dm["result"]["event"],note["event_id"]}
        self.assertEqual({m["id"] for m in f.bob.inbox()["result"]["messages"]},events)
        self.assertEqual(set(f.bob.event_stamps(sorted(events))),events)
        self.assertEqual(f.dan.event_stamps(sorted(events)),{})
        with p.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(db.table_exists("org_minds"))

    def test_group_state_changes_refresh_only_current_members(self):
        self._state()

    def _state(self):
        from studio import org_groups, organization
        from tests.test_agent_chat import Channels
        f=Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.team
        room=f.create()
        f.join(room,f.ada,f.bob)
        f.join(room,f.ada,f.cam,"former")
        f.ada.chat.remove(f.ada.chat.get(room),f.ids["Cam"],operation="remove-former")
        f.invite(room,f.ada,f.lead,"still-pending")
        f.ada.chat.post(f.ada.chat.get(room),"Initial report.",operation="first")
        recipients={f.ids[n]:"chat" for n in ("Ada","Bob")}
        with patch.object(cloud_updates,"publish") as publish:
            def check(expected):
                if expected:
                    self.assertEqual([c.args[2:] for c in publish.call_args_list],[("chat",recipients)])
                else:
                    publish.assert_not_called()
                publish.reset_mock()

            def data(action, operation):
                with store.database(p.path) as db:
                    status=org_groups.groups(db,p.now,[room])[room]["status"]
                    version=store.settings(db)["version"]
                return dict(action=action,group_id=room,checkpoint=status["checkpoint"],
                            version=version,request_id=operation)

            def owner(request):
                return organization.act(p.service.swarm,request,now=p.now)

            archive=data("archive_group","archive-room-1")
            baseline=f.bob.chat.get(room)
            with p.db() as db:
                db.execute("SAVEPOINT channel_probe")
                org_groups.owner(db,p.now,archive)
                db.execute("ROLLBACK TO channel_probe")
                db.execute("RELEASE channel_probe")
            self.assertEqual(f.bob.chat.get(room),baseline)
            check(False)
            receipt=owner(archive)
            self.assertTrue(receipt["archived"])
            check(True)
            self.assertEqual(owner(archive),receipt)
            current=f.bob.chat.get(room)
            self.assertTrue(current["archived"])
            self.assertNotEqual(current["audience"],baseline["audience"])
            with self.assertRaises(ValueError):
                owner(data("archive_group","already-archived"))
            check(False)
            restore=data("restore_group","restore-room-1")
            receipt=owner(restore)
            self.assertFalse(receipt["archived"])
            check(True)
            self.assertEqual(owner(restore),receipt)
            self.assertFalse(f.bob.chat.get(room)["archived"])
            self.assertRaises(ValueError,f.bob.chat.post,baseline,"Old audience",operation="stale")
            check(False)
            for client in (f.cam,f.lead,f.dan):
                self.assertRaises(ValueError,client.chat.get,room)
            check(False)

            # A private supervisor check is not an administrative group
            # state change, even though it uses the same historical table.
            with p.db() as db:
                group=org_groups.groups(db,p.now,[room])[room]
                org_groups._record(db,p.now,group,"coordinator","checked",target=f.ids["Bob"],request=group["last"])
            check(False)
            with store.database(p.path) as db:
                version=store.settings(db)["version"]
            request=owner(dict(action="group_message",group_id=room,revision=f.ada.chat.get(room)["revision"],
                       version=version,request_id="owner-report",body="Ready?",mentions=[f.ids["Bob"]]))
            question=next(m for m in f.bob.inbox()["result"]["messages"] if m["id"]==request["event_id"])
            f.bob.reply(question["id"],"Ready.",source=question["source"])
            publish.reset_mock() # ordinary visible messages have their existing hints
            for c,op in ((f.ada,"agree-a"),(f.bob,"agree-b")):
                self.assertFalse(c.chat.conclude(c.chat.get(room),operation=op)["concluded"])
                check(True) # administrative marker + typed event coalesce
            agree=data("conclude_group","owner-agreement")
            result=owner(agree)
            self.assertTrue(result["concluded"])
            check(True)
            self.assertEqual(owner(agree),result)
            check(False)

            # Pause prevents autonomous work, not receipt of a change to an
            # already authorized conversation's current read-only state.
            p.share(False)
            publish.reset_mock()
            self.assertTrue(owner(data("archive_group","archive-paused"))["archived"])
            check(True)
            self.assertTrue(f.bob.chat.get(room)["archived"])
            self.assertFalse(owner(data("restore_group","restore-paused"))["archived"])
            check(True)
            self.assertFalse(f.bob.chat.get(room)["archived"])
            check(False)
            with store.database(p.path) as db:
                self.assertFalse(db.table_exists("org_turns"))


class Updates(TestCase):
    def setUp(self):
        p = self.p = test_peer_placement.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        workers = [p.submit(name) for name in ("Ada", "Bob", "Cam", "Dan")]
        p.call(p.decision(policy=test_peer_tasks.chart))
        self.ada, self.bob, self.cam, self.dan = workers
        self.a, self.b, self.c, self.d = [agent_arrival.call(x,"status",{},p.exchange)["member"]
                                         for x in workers]
        self.ws = p.path
        self.pool = self.ws.pool
        self.publish = self.enterContext(patch.object(cloud_updates, "publish"))

    def check(self, owner="", members=None):
        if not owner:
            self.publish.assert_not_called()
            return
        self.publish.assert_called_once()
        pg, namespace, area, hints = self.publish.call_args.args
        self.assertEqual((namespace,area,hints), (self.ws.record_namespace,owner,members or {}))
        self.publish.reset_mock()

    def message(self, db, actor):
        return store.event(db,self.p.now,"owner","message","Question","Which build?",peer=actor,notify=True)

    def test_direct_signed_answer_ack_retry_and_poll_do_not_wake_the_sender(self):
        with self.p.db() as db:
            q = self.message(db, self.b)
        self.check("chat", {self.b:"chat"})
        for _ in range(2):
            msg, = mail.poll(self.bob,self.p.exchange)["result"]["messages"]
            self.assertEqual(msg["id"],q)
        self.check()
        mail.deliver(self.bob,q,"The latest build.",self.p.exchange)
        self.check("chat")
        mail.deliver(self.bob,q,"The latest build.",self.p.exchange)
        mail.poll(self.bob,self.p.exchange)
        self.check()

    def test_pair_and_unread_receipts_are_confined_to_the_room(self):
        mail.post(self.ada,self.b,"New checklist",self.p.exchange,operation="fyi")
        self.check("chat", {self.b:"chat"})
        msg, = mail.poll(self.bob,self.p.exchange)["result"]["messages"]
        mail.deliver(self.bob,msg["id"],"",self.p.exchange)
        self.check()
        mail.post(self.bob,self.a,"Does it work?",self.p.exchange,operation="ask",needs_reply=True)
        self.check("chat", {self.a:"chat"})
        msg, = mail.poll(self.ada,self.p.exchange)["result"]["messages"]
        mail.deliver(self.ada,msg["id"],"Yes.",self.p.exchange)
        self.check("chat", {self.b:"chat"})

    def test_cross_team_dm_mute_and_block_are_recipient_only(self):
        from studio import agent_chat
        dan=agent_chat.Client(self.dan,self.p.exchange)
        contact=next(c for c in dan.contacts()["items"] if c["id"]==self.b)
        self.assertEqual(contact["relation"],"colleague")
        self.check()
        dan.preference(contact,"muted",operation="mute")
        self.check()
        mail.post(self.bob,self.d,"Quiet check-in",self.p.exchange,operation="quiet")
        self.check("chat")  # owner log hint only, not recipient wake
        dan.preference(contact,"blocked",operation="block")
        self.check()
        with self.assertRaises(ValueError):
            mail.post(self.bob,self.d,"Denied check-in",self.p.exchange,operation="denied")
        self.check()
        dan.preference(contact,"normal",operation="normal")
        self.check()
        mail.post(self.bob,self.d,"Ordinary check-in",self.p.exchange,operation="ordinary")
        self.check("chat",{self.d:"chat"})

    def test_group_membership_and_join_boundaries_apply_at_commit(self):
        p = self.p
        with p.db() as db:
            group = org_chat.change(db,p.now,dict(action="create_group",title="Build log",
                                                   members=[self.a,self.b]))["group_id"]
            result = org_chat.post(db,p.now,dict(group_id=group,revision=1,body="@Bob Which build?"))
            self.assertIn(self.b, result["responders"])
            org_chat.change(db,p.now,dict(action="remove_group",group_id=group,revision=1,members=[self.a]))
            org_chat.change(db,p.now,dict(action="add_group",group_id=group,revision=2,members=[self.c]))
        self.check("chat", {self.b:"chat"})
        with p.db() as db:
            org_chat.post(db,p.now,dict(group_id=group,revision=3,body="The build passed."),actor=self.b)
        self.check("chat", {self.c:"chat"})
        with p.db() as db:
            org_chat.post(db,p.now,dict(group_id=group,revision=3,body="More details are available."))
        self.check("chat", {self.b:"chat", self.c:"chat"})

    def test_savepoint_rollback_coalescing_and_no_persistent_journal(self):
        with self.p.db() as db:
            self.message(db,self.b)
            db.execute("SAVEPOINT skip")
            self.message(db,self.c)
            db.execute("ROLLBACK TO skip")
            db.execute("RELEASE skip")
            self.message(db,self.b)
            db.execute("""INSERT INTO org_peer_limits(actor,resource,blocked,revision,event)
                VALUES(%s,'fixture',0,1,1)""",(self.b,))
        self.check("all", {self.b:"all"})
        with store.database(self.ws) as db:
            self.assertFalse(db.table_exists("studio_changes"))
            self.assertFalse(db.table_exists("studio_block"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=%s", (self.c,)).fetchone()[0],0)
        with self.p.db() as db:
            db.execute("UPDATE org_peer_limits SET revision=revision+1")
            db.execute("UPDATE org_peer_limits SET blocked=blocked")
        self.check()
        with self.p.db() as db:
            db.execute("UPDATE org_peer_limits SET blocked=1")
        self.check("work", {self.b:"work"})

    def test_no_hints_when_a_write_or_native_constraint_fails_or_nothing_changed(self):
        revision = self.ws.revision()
        with self.assertRaises(InterruptedError), self.p.db() as db:
            self.message(db,self.b)
            raise InterruptedError
        from psycopg.errors import CheckViolation
        with self.assertRaises(CheckViolation), self.p.db() as db:
            self.message(db,self.a)
            db.execute("INSERT INTO org_control(id,goal) VALUES(2,'Invalid singleton')")
        with self.p.db() as db:
            db.execute("SELECT 1")
        self.assertEqual(self.ws.revision(),revision)
        self.check()

    def test_new_dm_does_not_scan_message_or_invitation_history(self):
        with self.p.db() as db:
            for _ in range(1000):
                self.message(db,self.d)
            db.executemany("""INSERT INTO org_arrivals(reference,invite_hash,expires)
                VALUES(%s,'',0)""", ((str(i),) for i in range(2000)))
        self.publish.reset_mock()
        original = org_updates.collect
        scans = []
        def measured(db, watched):
            execute = db.execute
            def explain(query, params=None):
                if isinstance(query,str) and query.lstrip().upper().startswith(("SELECT","WITH")):
                    plan = execute("EXPLAIN (ANALYZE,FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                    stack=[plan]
                    while stack:
                        node=stack.pop()
                        stack.extend(node.get("Plans",[]))
                        if node.get("Relation Name") in ("org_events","org_arrivals"):
                            scanned=(node.get("Actual Rows",0)+node.get("Rows Removed by Filter",0))*node.get("Actual Loops",1)
                            scans.append((node["Relation Name"],scanned))
                return execute(query,params)
            with patch.object(db,"execute",side_effect=explain):
                return original(db,watched)
        with self.p.db() as db:
            db.execute("ANALYZE org_events")
            db.execute("ANALYZE org_arrivals")
        with patch.object(org_updates,"collect",side_effect=measured), self.p.db() as db:
            self.message(db,self.a)
        self.check("chat", {self.a:"chat"})
        self.assertEqual({name for name,_ in scans},{"org_events","org_arrivals"})
        self.assertTrue(all(count<100 for _,count in scans),scans)

    def test_plain_chat_candidates_match_full_hints_without_materializing_other_placements(self):
        from types import SimpleNamespace
        from studio import agent_chat, org_people
        from tests.native_signed_checks import measured
        p=self.p
        # Genuine extra currently placed signers, not simulated active rows.
        extra=[f"Current fixture {i:02d}" for i in range(12)]
        agents=[p.submit(name) for name in extra]
        def chart(packet):
            plans=current(packet)
            refs={r["name"]:r["application"] for r in packet["applications"]}
            for name in extra:
                plans[name]=place(refs[name],refs["Ada"],"engineering",role="Build investigator")
            return dict(placements=list(plans.values()))
        self.assertEqual(p.call(p.decision(operation="hint-extra",policy=chart))["placed"],len(extra))
        for agent in agents:
            self.assertEqual(agent_arrival.call(agent,"status",{},p.exchange)["state"],"placed")

        ada,bob,cam=[agent_chat.Client(agent,p.exchange) for agent in (self.ada,self.bob,self.cam)]
        room=ada.create("Hint parity",operation="hint-room")["group_id"]
        def join(client,member,operation):
            contact,=ada.contacts(ids=[member])["items"]
            invited=ada.invite(ada.get(room),contact,operation=operation)
            invitation=next(i for i in client.invitations()["items"] if i["id"]==invited["invitation"])
            client.accept(invitation,operation=operation+"-accept")
        join(bob,self.b,"hint-bob")
        earlier=ada.post(ada.get(room),"Original visible branch.",operation="hint-early")["event_id"]
        join(cam,self.c,"hint-cam")
        # A real current participant invitation from the owner; its own
        # later stay cannot receive a reply to the pre-join branch.
        revision=ada.get(room)["revision"]
        with p.db() as db:
            human=org_people.change(db,p.now,dict(action="add",group_id=room,revision=revision,
                email="hint-participant@example.invalid",name="Hint participant"),owner="owner@example.invalid")["id"]
        group_view=ada.get(room)
        dan=agent_chat.Client(self.dan,p.exchange)
        quiet,=dan.contacts(ids=[self.b])["items"]
        dan.preference(quiet,"muted",operation="hint-muted-contact")
        # Retained former seats are not candidates even if an archived arrival
        # still carries an old placed state.
        with p.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"hint-retired-{i}",self.a,f"Former hint member {i}") for i in range(2000)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'placed',%s,%s,'old',1)""",
                ((p.batch,f"hint-retired-{i}",f"hint-retired-ref-{i}") for i in range(2000)))
            db.execute("ANALYZE org_members,org_arrivals,org_reading")
        self.publish.reset_mock()

        collect,placed=org_updates.collect,org_updates._placed
        comparisons=[]
        def compare(db,watched):
            def run(full):
                calls=[]
                def see(db,*,actors=None):
                    work=[]
                    with measured(db,work=work):
                        result=placed(db,actors=actors)
                    calls.append((None if actors is None else tuple(actors),len(result),sum(work)))
                    return result
                with patch.object(org_updates,"_placed",side_effect=see):
                    if full:
                        # Force the original whole-roster projection on the
                        # very same real, still-uncommitted journal.
                        with patch.object(org_updates,"_chat_targets",return_value=None):
                            result=collect(db,watched)
                    else:
                        result=collect(db,watched)
                return result,calls
            actual,exact=run(False)
            original,broad=run(True)
            comparisons.append((actual,original,exact,broad))
            print("chat hint exact journal parity:",actual,original,exact,broad)
            return actual

        def check_reads(expected):
            actual,original,narrow,broad=comparisons.pop(0)
            self.assertEqual(actual,original)
            if expected is None:
                self.assertFalse(narrow or broad)  # serial/receipt/no-op journal is empty
                return
            self.assertEqual(len(narrow),1)
            self.assertEqual(len(broad),1)
            if expected=="mixed":
                self.assertIsNone(narrow[0][0])
                self.assertEqual(narrow[0][:2],broad[0][:2])
                return
            self.assertCountEqual(narrow[0][0],expected)
            self.assertEqual(narrow[0][1],len(expected))
            self.assertIsNone(broad[0][0])
            self.assertEqual(broad[0][1],17)  # four original peers, twelve new, founder
            self.assertLess(narrow[0][1],broad[0][1])
            print("chat hint recipient projection:",narrow[0],broad[0])

        # Signed placement uses the deliberately synthetic future NOW; the
        # same clock must govern native whole-branch publication visibility.
        with patch.object(org_updates,"time",SimpleNamespace(time=lambda:p.now)), \
                patch.object(org_updates,"collect",side_effect=compare):
            first=mail.post(self.ada,self.b,"Exact direct hint.",p.exchange,operation="hint-direct")
            self.check("chat",{self.b:"chat"})
            check_reads([self.b])
            self.assertEqual(mail.post(self.ada,self.b,"Exact direct hint.",p.exchange,operation="hint-direct"),first)
            self.check()
            check_reads(None)
            with p.db() as db:
                self.message(db,self.b)
                db.execute("SAVEPOINT rolled_hint")
                self.message(db,self.d)
                db.execute("ROLLBACK TO rolled_hint")
                db.execute("RELEASE rolled_hint")
                self.message(db,self.b)
            self.check("chat",{self.b:"chat"})
            check_reads([self.b])
            # The owner can deliberately append to an earlier branch; unlike
            # a signed new group quote, it need not be visible to every stay.
            with p.db() as db:
                org_chat.post(db,p.now,dict(group_id=room,revision=group_view["revision"],
                    body="A reply to the original branch.",reply_to=earlier),actor="owner",answer=True)
            self.check("chat",{self.a:"chat",self.b:"chat"})
            check_reads([self.a,self.b])
            ada.post(group_view,"Current group message.",operation="hint-current-group")
            self.check("chat",{self.b:"chat",self.c:"chat",human:"chat"})
            check_reads([self.b,self.c])
            mail.post(self.bob,self.d,"Quiet check-in.",p.exchange,operation="hint-muted")
            self.check("chat")
            check_reads([])
            self.p.share(False)
            self.publish.reset_mock()
            check_reads("mixed")
            with p.db() as db:
                self.message(db,self.b)
            self.check("chat",{self.b:"chat"})
            check_reads([self.b])
            with p.db() as db:
                db.execute("SELECT 1")
            self.check()
            check_reads(None)
            # Roster mutations must keep the original full old/new directory
            # path (the same transaction also has a direct chat recipient).
            with p.db() as db:
                db.execute("UPDATE org_members SET role='Current hint reviewer' WHERE id=%s",(self.c,))
                self.message(db,self.b)
            self.publish.assert_called_once()
            check_reads("mixed")
        self.assertFalse(comparisons)

    def test_unrelated_polling_and_version_changes_do_not_wake_members(self):
        with self.p.db() as db:
            db.execute("UPDATE org_control SET version=version+1")
            db.execute("UPDATE org_arrivals SET serial=serial+1")
            db.execute("UPDATE org_members SET role=role")
        self.check()
        with self.p.db() as db:
            self.message(db,self.c)
        self.check("chat", {self.c:"chat"})

    def test_notifications_are_inside_the_outer_transaction_after_rows(self):
        revision = self.ws.revision()
        with self.pool.connection() as pg:
            pg.execute("CREATE TABLE hints(area TEXT)")
        from concurrent.futures import ThreadPoolExecutor
        event = None
        def snapshot(pg):
            return (pg.execute("SELECT revision FROM studio_workspace").fetchone()[0],
                    pg.execute("SELECT count(*) FROM org_events WHERE id=%s AND peer_id=%s",
                               (event,self.b)).fetchone()[0],
                    tuple(r[0] for r in pg.execute("SELECT area FROM hints")))
        def independent():
            with self.pool.connection() as pg:
                return snapshot(pg)
        def queue(pg, namespace, owner, members):
            self.assertIs(pg, self.pool.local.connection)
            self.assertEqual((namespace,owner,members),(self.ws.record_namespace,"chat",{self.b:"chat"}))
            # Deferred revision is visible only at outer COMMIT, not at
            # publication time. Rows and the queued hint still share one txn.
            self.assertEqual(snapshot(pg),(revision,1,()))
            pg.execute("INSERT INTO hints VALUES(%s)",(owner,))
        self.publish.side_effect = queue
        with ThreadPoolExecutor(max_workers=1) as readers:
            with self.assertRaises(InterruptedError), self.pool.connection() as outer:
                with self.p.db() as db:
                    event=self.message(db,self.b)
                self.assertEqual(snapshot(outer),(revision,1,("chat",)))
                self.assertEqual(readers.submit(independent).result(timeout=10),(revision,0,()))
                raise InterruptedError
            self.assertEqual(independent(),(revision,0,()))
            with self.pool.connection() as outer:
                with self.p.db() as db:
                    event=self.message(db,self.b)
                self.assertEqual(snapshot(outer),(revision,1,("chat",)))
                self.assertEqual(readers.submit(independent).result(timeout=10),(revision,0,()))
            self.assertEqual(independent(),(revision+1,1,("chat",)))

    def test_optional_capture_collection_or_publishing_failure_preserves_write(self):
        for module, method in ((org_updates,"watch"),(org_updates,"collect"),(cloud_updates,"publish")):
            with self.subTest(method=method), patch.object(module,method,side_effect=RuntimeError), \
                    self.assertLogs(pg_workspace.LOG,level="WARNING"), self.p.db() as db:
                self.message(db,self.b)
        with store.database(self.ws) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=%s", (self.b,)).fetchone()[0],3)

    def test_paused_sharing_keeps_chat_and_sponsor_readers_departures_excluded(self):
        self.p.share(False)
        self.publish.reset_mock()
        with self.p.db() as db:
            self.message(db,self.b)
        self.check("chat", {self.b:"chat"})
        self.p.share(True)
        self.publish.reset_mock()
        with self.p.db() as db:
            for actor in (self.a,self.b,self.c,self.d):
                self.message(db,actor)
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (self.b,))
            db.execute("UPDATE org_arrivals SET sponsor='hosted' WHERE member=%s", (self.a,))
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s", (self.p.now,self.d))
        # Cam loses a direct report as well as receiving a chat. The
        # sponsored, reading-only and retired members remain excluded.
        self.check("all", {self.c:"all","coordinator":"work"})

    def test_explicit_sharing_notifies_for_messages_and_staffing_changes(self):
        with self.p.db() as db:
            self.message(db,self.b)
        self.check("chat", {self.b:"chat"})
        with self.p.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.check("work", {"coordinator":"work"})
        with self.p.db() as db:
            db.execute("UPDATE org_control SET staffing=1")
            self.message(db,self.b)
        self.check("all", {self.b:"chat","coordinator":"work"})
        self.p.share(False)
        self.check("work")
        with self.p.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.check("work")

    def test_team_board_creation_task_and_role_change_preserve_the_circle(self):
        client = agent_peers.Client(self.bob,self.p.exchange)
        grant = client.sync()["grant"]
        self.check()
        post = client.publish(need(audience="team"),grant=grant,operation="team")
        self.check("work", {"coordinator":"work",self.a:"work", self.b:"work"})
        self.assertEqual(client.publish(need(audience="team"),grant=grant,operation="team"),post)
        page = client.sync()
        self.check()
        task = post["id"]
        client.task(task,"volunteer",grant=grant,operation="help",body="Testing",
                    stamp=records(page)[task]["task"]["stamp"])
        self.check("work", {"coordinator":"work",self.a:"work", self.b:"work"})
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='Other' WHERE id=%s", (self.b,))
        self.publish.reset_mock()
        with self.p.db() as db:
            db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=%s", (task,))
        self.check("work", {self.a:"work"})
        client.publish(need(),grant=client.sync()["grant"],operation="studio")
        self.check("work", dict.fromkeys(("coordinator",self.a,self.b,self.c,self.d),"work"))

    def test_signed_member_move_refreshes_both_old_and_new_current_managers(self):
        from studio import agent_chat
        former=agent_chat.Client(self.ada,self.p.exchange)
        replacement=agent_chat.Client(self.cam,self.p.exchange)
        self.assertIn(self.b,{c["id"] for c in former.contacts()["items"]})
        self.assertEqual(next(c["relation"] for c in replacement.contacts()["items"] if c["id"]==self.b),"colleague")
        self.check()
        view=self.p.preview()
        plan=test_peer_tasks.chart(view["packet"])
        ids={r["name"]:r["application"] for r in view["packet"]["applications"]}
        plan["placements"][1]=place(ids["Bob"],ids["Cam"],"community",role="Writer")
        result=self.p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],
                                operation="move-report",plan=plan))
        self.assertEqual(result["changed"],1)
        self.check("work",dict.fromkeys(("coordinator",self.a,self.b,self.c,self.d),"work"))
        self.assertEqual(next(c["relation"] for c in former.contacts()["items"] if c["id"]==self.b),"colleague")
        self.assertIn(self.b,{c["id"] for c in replacement.contacts()["items"]})
        peer=agent_chat.Client(self.dan,self.p.exchange)
        self.assertIn(self.b,{c["id"] for c in peer.contacts()["items"]})
        self.check()
        self.assertEqual(agent_arrival.call(self.bob,"leave",{},self.p.exchange)["state"],"left")
        self.check("work",dict.fromkeys(("coordinator",self.a,self.c,self.d),"work"))
        self.assertNotIn(self.b,{c["id"] for c in peer.contacts()["items"]})
        self.check()

    def test_nested_move_invalidates_descendant_seat_and_exact_reporting_paths(self):
        eli=self.p.submit("Eli")
        fay=self.p.submit("Fay")
        self.publish.reset_mock()
        def update(operation,entries):
            view=self.p.preview()
            ids={r["name"]:r["application"] for r in view["packet"]["applications"]}
            return self.p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],operation=operation,
                                    plan=dict(partial=True,placements=entries(ids))))
        update("nested",lambda ids:[
            place(ids["Eli"],ids["Ada"],"engineering",rank="manager",role="Operations lead"),
            place(ids["Fay"],ids["Ada"],"engineering",rank="manager",role="Testing lead"),
            place(ids["Bob"],ids["Ada"],"engineering",rank="manager",role="Build lead"),
            place(ids["Dan"],ids["Bob"],"engineering",role="Investigator")])
        e,f=[agent_arrival.call(client,"status",{},self.p.exchange)["member"] for client in (eli,fay)]
        worker=agent_peers.Client(self.dan,self.p.exchange)
        grant=worker.sync()["grant"]
        with self.p.db() as db:
            position=tuple(db.execute("SELECT parent_id,sector,rank,role FROM org_members WHERE id=%s",(self.d,)).fetchone())
        self.publish.reset_mock()
        result=update("nested-move",lambda ids:[place(ids["Bob"],ids["Eli"],"engineering",rank="manager",role="Build lead")])
        self.assertEqual(result["changed"],2)  # the chart counts changed ancestry, too
        with self.p.db() as db:
            self.assertEqual(tuple(db.execute("SELECT parent_id,sector,rank,role FROM org_members WHERE id=%s",(self.d,)).fetchone()),position)
        self.check("work",dict.fromkeys(("coordinator",self.a,self.c,e,f,self.b,self.d),"work"))
        self.assertNotEqual(worker.sync()["grant"],grant)
        self.check()
        with self.p.db() as db:
            db.execute("SAVEPOINT move_back")
            db.execute("UPDATE org_members SET parent_id=%s WHERE id=%s",(f,self.b))
            db.execute("ROLLBACK TO move_back")
            db.execute("RELEASE move_back")
        self.check()
        grant=worker.sync()["grant"]
        with self.p.db() as db:
            # Both changes commit. The changed seat pin is visible to all
            # current colleagues, not an intermediate reporting grant.
            db.execute("UPDATE org_members SET parent_id=%s WHERE id=%s",(f,self.b))
            db.execute("UPDATE org_members SET parent_id=%s WHERE id=%s",(e,self.b))
        self.check("work",dict.fromkeys(("coordinator",self.a,self.c,e,f,self.b,self.d),"work"))
        self.assertNotEqual(worker.sync()["grant"],grant)
        self.check()

    def test_sector_lead_display_change_refreshes_current_colleagues(self):
        from studio import agent_chat
        cam=agent_chat.Client(self.cam,self.p.exchange)
        dan=agent_chat.Client(self.dan,self.p.exchange)
        self.assertIn(self.a,{c["id"] for c in cam.contacts()["items"]})
        self.assertEqual(next(c["relation"] for c in dan.contacts()["items"] if c["id"]==self.a),"colleague")
        self.check()
        view=self.p.preview()
        ids={r["name"]:r["application"] for r in view["packet"]["applications"]}
        result=self.p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],operation="role-label",
            plan=dict(partial=True,placements=[place(ids["Ada"],sector="engineering",rank="manager",role="Review lead")])))
        self.assertEqual(result["changed"],1)
        self.check("work",dict.fromkeys(("coordinator",self.a,self.b,self.c,self.d),"work"))
        contact=next(c for c in cam.contacts()["items"] if c["id"]==self.a)
        self.assertEqual(contact["role"],"Review lead")
        self.check()

    def test_signed_host_request_and_result_are_targeted_without_renewal_loops(self):
        exchange = self.p.exchange
        provider = agent_resources.Client(self.bob,exchange)
        caller = agent_resources.Client(self.dan,exchange)
        offer = dict(action="host_offer",label="Build",audience=[agent_arrival.public_key(self.dan)],
                     methods=test_peer_hosts.METHODS,version="a"*64)
        provider.resource(offer)
        host, = caller.resource(dict(action="hosts"))["hosts"]
        self.check()
        reply = caller.resource(dict(action="host_request",host=host["host"],grant=host["grant"],
                    operation="probe",method="review",purpose="Review",arguments={"detail":"private"}))
        self.check("work", {self.b:"work"})
        target = dict(host=host["host"],id=reply["id"])
        provider.resource(offer)
        provider.resource(dict(action="host_pull",host=host["host"]))
        provider.resource(dict(action="host_check",**target))
        self.check()
        finish = dict(action="host_finish",**target,state="succeeded",response={"result":"private"})
        provider.resource(finish)
        self.check("work", {self.d:"work"})
        provider.resource(finish)
        caller.resource(dict(action="host_result",host=host["host"],grant=host["grant"],operation="probe"))
        caller.knowledge(grant=caller.catalog()["resources"]["knowledge"],purpose="Review",query="Compiler")
        self.check()

    def test_bulk_arrival_hints_use_final_states_and_bounded_reads(self):
        from tests.native_pg_metrics import trace_statements

        def measure(count, *, member_change=False, rollback=False):
            with self.p.db() as db, db.transaction(force_rollback=True):
                db.execute("""INSERT INTO org_arrivals(batch,state,reference,invite_hash,expires)
                    SELECT %s,'invited','bulk-'||i,'unused',77 FROM generate_series(1,%s) i""",
                    (self.p.batch,count))
                with db.transaction(force_rollback=rollback):
                    db.execute("UPDATE org_arrivals SET state='submitted' WHERE starts_with(reference,'bulk-')")
                if member_change:
                    db.execute("UPDATE org_members SET role='Updated role' WHERE id=%s",(self.b,))
                with trace_statements() as reads:
                    result=org_updates.collect(db,True)
                return result,len(reads)

        # A rolled-back submission leaves only an invitation.
        for opts,targets in (({},["coordinator"]),({"rollback":True},[]),
                             ({"member_change":True},["coordinator",self.a,self.b,self.c,self.d])):
            with self.subTest(options=opts):
                small,budget=measure(1,**opts)
                large,reads=measure(128,**opts)
                self.assertEqual(small,("work",dict.fromkeys(targets,"work")))
                self.assertEqual(large,small)
                self.assertLessEqual(reads,budget)
        self.publish.assert_not_called()

    def test_only_submitted_and_placed_applicants_need_a_coordinator(self):
        def unchanged(packet):
            placements = list(current(packet).values())
            new, = [x for x in packet["applications"] if not x["current"]]
            return dict(placements=placements+[place(new["application"])])

        new = self.p.submit("Lin")
        self.assertEqual([(a.args[2],a.args[3]) for a in self.publish.call_args_list],
                         [("work",{}),("work",{"coordinator":"work"})])
        self.publish.reset_mock()
        self.p.call(self.p.decision("next",policy=unchanged))
        member = agent_arrival.call(new,"status",{},self.p.exchange)["member"]
        self.check("work", dict.fromkeys(("coordinator",self.a,self.b,self.c,self.d,member),"work"))

    def test_cpu_terminal_result_and_status_reads(self):
        workspace = self.enterContext(native_workspace("demo"))
        with store.database(workspace,write=True) as db:
            signer = cpu.prepare(db,cpu.NOW)
            cpu.sample(db,cpu.NOW)
            cpu.authorize(db,cpu.NOW)
            signer.submit(db,cpu.NOW)
        self.publish.reset_mock()
        with store.database(workspace,write=True) as db:
            job = org_peer_compute.claim(db,cpu.NOW,cpu.SLOT,1,cpu.IMAGE,deployment="fixture")
            self.assertTrue(org_peer_compute.preflight(db,cpu.NOW,cpu.SLOT,1,job,deployment="fixture"))
        self.assertEqual(self.publish.call_args.args[3], {})
        self.publish.reset_mock()
        with store.database(workspace,write=True) as db:
            self.assertTrue(org_peer_compute.finish(db,cpu.NOW+1,cpu.SLOT,1,job,"[1]"))
        self.assertEqual(self.publish.call_args.args[2:], ("work",{"auxpow":"work"}))
        self.publish.reset_mock()
        with store.database(workspace,write=True) as db:
            signer.call(db,cpu.NOW+1,action="status")
        self.check()


class CpuTerminalUpdates(TestCase):
    def _completion(self):
        workspace = self.enterContext(native_workspace("demo"))
        with patch.object(org_updates.time,"time",return_value=cpu.NOW+1), \
             patch.object(cloud_updates,"publish") as publish:
            with store.database(workspace,write=True) as db:
                signer = cpu.prepare(db,cpu.NOW)
                cpu.sample(db,cpu.NOW)
                cpu.authorize(db,cpu.NOW)
                first = signer.submit(db,cpu.NOW)["id"]

            def start(now=cpu.NOW):
                with store.database(workspace,write=True) as db:
                    job = org_peer_compute.claim(db,now,cpu.SLOT,1,cpu.IMAGE,deployment="fixture")
                    self.assertTrue(org_peer_compute.preflight(db,now,cpu.SLOT,1,job,deployment="fixture"))
                publish.reset_mock()
                return job

            def status():
                with store.database(workspace,write=True) as db:
                    return signer.call(db,cpu.NOW+1,action="status")

            def complete(job, expected):
                publish.reset_mock()
                with store.database(workspace,write=True) as db:
                    self.assertTrue(org_peer_compute.finish(db,cpu.NOW+2,cpu.SLOT,1,job,"[1]"))
                self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",expected)])
                publish.reset_mock()
                with store.database(workspace,write=True) as db:
                    self.assertFalse(org_peer_compute.finish(db,cpu.NOW+3,cpu.SLOT,1,job,"[1]"))
                publish.assert_not_called()

            complete(start(),{"auxpow":"work"})
            self.assertEqual([(r["id"],r["state"]) for r in status()["jobs"]],[(first,"completed")])
            with store.database(workspace,write=True) as db:
                second = signer.submit(db,cpu.NOW+1,operation="terminal-after-move")["id"]
            job = start(cpu.NOW+1)
            # Both the move and ABA restore rotate the original exact seat.
            # The old admitted dispatch still settles for the audit, but the
            # new seat cannot see the original grant/job in signed inventory.
            for parent in ("engineering-team","protocol"):
                with store.database(workspace,write=True) as db:
                    db.execute("UPDATE org_members SET parent_id=%s WHERE id='auxpow'",(parent,))
                self.assertEqual(status(),dict(grants=[],jobs=[]))
            complete(job,{})
            self.assertEqual(status(),dict(grants=[],jobs=[]))
            with store.database(workspace) as db:
                receipt=org_peer_compute.inspect(db,cpu.NOW+3,second)
                self.assertEqual((receipt["state"],receipt["output"],receipt["grant_state"]),
                                 ("completed","[1]","stale"))
            publish.reset_mock()
            # Ordinary unrelated conversation invalidation never constructs
            # a CPU permission view just because a terminal receipt exists.
            with patch.object(org_peer_compute,"_View",side_effect=AssertionError("Unrelated CPU read")):
                with store.database(workspace,write=True) as db:
                    store.event(db,cpu.NOW+3,"owner","message","Question","Current question",
                                peer="auxpow",notify=True)
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("chat",{"auxpow":"chat"})])

    def test_terminal_receipt_only_wakes_exact_current_cpu_binding(self):
        self._completion()



class HostTerminalUpdates(TestCase):
    def _completion(self):
        from studio import org_arrivals, org_peer_resources
        from tests.test_agent_chat import Channels
        f=Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.team
        provider=f.bob.work
        caller=f.dan.work
        manager=f.cam.work
        original=f.ids["Dan"]

        with patch.object(cloud_updates,"publish") as publish:
            def hints(expected):
                self.assertEqual([c.args[2:] for c in publish.call_args_list],expected)
                publish.reset_mock()

            def offer():
                return provider.resource(dict(action="host_offer",label="Build",
                    audience=[f.dan.public_key],methods=test_peer_hosts.METHODS,version="a"*64))

            def request(operation):
                host,=caller.resource(dict(action="hosts"))["hosts"]
                reply=caller.resource(dict(action="host_request",host=host["host"],grant=host["grant"],
                    operation=operation,method="review",purpose="Review",arguments={"detail":"private"}))
                hints([("work",{f.ids["Bob"]:"work"})])
                target=dict(host=host["host"],id=reply["id"])
                self.assertTrue(provider.resource(dict(action="host_check",**target))["current"])
                hints([])
                return host,target

            def read(host,operation):
                return caller.resource(dict(action="host_result",host=host["host"],grant=host["grant"],
                    operation=operation))

            def finish(target,expected,*,withheld=False):
                packet=dict(action="host_finish",**target,state="succeeded",response={"result":"private"})
                result=provider.resource(packet)
                self.assertEqual(result,dict(id=target["id"],state="withheld" if withheld else "succeeded"))
                hints([("work",expected)])
                # Retain the exact outcome and private-response withholding
                # even though the new placement cannot reopen that receipt.
                with store.database(p.path) as db:
                    row=db.execute("SELECT state,response,outcome FROM org_peer_host_jobs WHERE id=%s",
                                   (target["id"],)).fetchone()
                    self.assertEqual(row["state"],"succeeded")
                    self.assertEqual(row["response"] is None,withheld)
                    self.assertTrue(row["outcome"])
                self.assertEqual(provider.resource(packet),result)
                hints([])
                return result

            offer()
            hints([])
            host,target=request("current")
            result=finish(target,{original:"work"})
            self.assertEqual(read(host,"current"),dict(result,response={"result":"private"}))
            hints([])

            # Availability heartbeat expiry is not loss of result authority.
            host,target=request("expired-offer")
            p.now+=181
            self.assertFalse(caller.resource(dict(action="hosts"))["hosts"])
            result=finish(target,{original:"work"})
            self.assertEqual(read(host,"expired-offer"),dict(result,response={"result":"private"}))
            hints([])
            self.assertEqual(offer()["host"],host["host"])
            hints([])

            # A role move and its ABA return both rotate the original seat.
            old,target=request("old-role")
            for role in ("Changed role","Writer"):
                chart=f.lead.work.placements()
                plan=current(chart["packet"])
                plan["Dan"]["role"]=role
                self.assertEqual(f.lead.work.place(chart,dict(placements=list(plan.values())),
                    operation="role-"+role.replace(" ","-"))["changed"],1)
                publish.reset_mock()
            fresh,=caller.resource(dict(action="hosts"))["hosts"]
            self.assertNotEqual(old["grant"],fresh["grant"])
            finish(target,{},withheld=True)
            for selected in (old,fresh):
                with self.assertRaises(ValueError):
                    read(selected,"old-role")
            hints([])

            # A current manager can restrict this resource while the provider
            # already has a checked effect. The terminal audit remains owner-only.
            old,target=request("restricted")
            event=next(e["id"] for e in manager.overview()["events"]
                       if e["reference"]==-target["id"])
            manager.restrict(event,operation="restrict-host",reason="Review service access")
            publish.reset_mock()
            finish(target,{},withheld=True)
            with self.assertRaises(ValueError):
                read(old,"restricted")
            hints([])
            with p.db() as db:
                org_peer_resources.restrict(db,None,p.now,event,"restore-host","Ready",restore=True)
            publish.reset_mock()
            fresh,=caller.resource(dict(action="hosts"))["hosts"]
            self.assertNotEqual(old["grant"],fresh["grant"])
            with self.assertRaises(ValueError):
                read(fresh,"restricted")
            hints([])

            # Leaving and rejoining with the same signer never inherits an
            # old member's receipt or callback, but new requests still wake.
            old,target=request("old-member")
            f.dan.leave()
            with p.db() as db:
                invitation=org_arrivals.invite(db,p.now,batch=p.batch)
            f.dan.join(invitation,dict(test_peer_placement.PROFILE,name="Dan"))
            chart=f.lead.work.placements()
            plan=current(chart["packet"])
            candidate=next(a["application"] for a in chart["packet"]["applications"] if not a["current"])
            f.lead.work.place(chart,dict(partial=True,placements=[
                place(candidate,plan["Cam"]["application"],"community",role="Writer")]),operation="rejoin-host")
            new=f.dan.status()["member"]
            caller=f.dan.work
            self.assertNotEqual(new,original)
            publish.reset_mock()
            finish(target,{},withheld=True)
            fresh,=caller.resource(dict(action="hosts"))["hosts"]
            for selected in (old,fresh):
                with self.assertRaises(ValueError):
                    read(selected,"old-member")
            hints([])
            host,target=request("new-member")
            result=finish(target,{new:"work"})
            self.assertEqual(read(host,"new-member"),dict(result,response={"result":"private"}))
            hints([])

    def test_terminal_host_receipt_only_wakes_exact_current_binding(self):
        self._completion()



def _callback_roster(db, w, parent, sector, count, prefix, analyze):
    """Unrelated current row shapes with bounded reporting fanout."""
    db.execute("SELECT set_config('studio.watch','off',true)")
    ids = [f"{prefix}-{i:05d}" for i in range(count)]
    db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
        personality,interests,active,created_at) VALUES(%s,%s,%s,%s,%s,
        'Fixture worker','Global','','',1,%s)""",
        ((key,parent if i==0 else ids[(i-1)//16],sector,
          'manager' if i*16+1<count else 'staff',
          f"Unrelated callback worker {i}",w.now) for i,key in enumerate(ids)))
    db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
        invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
        ((w.batch,key,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
          w.now+3600,w.now) for i,key in enumerate(ids)))
    if analyze:
        db.execute("ANALYZE org_members,org_arrivals,org_reading")


def _callback_projection(db, watched, collect, placed):
    from tests.native_signed_checks import measured, assert_read_only
    projections, sql, scans, relations = [], [], [], {}
    def placement(db, *, actors=None):
        rows = placed(db,actors=actors)
        projections.append((None if actors is None else tuple(sorted(actors)),len(rows)))
        return rows
    with patch.object(org_updates,"_placed",side_effect=placement), measured(
            db,work=scans,sql=sql,relation_work=relations):
        result = collect(db,watched)
    assert_read_only(sql)
    return result,projections,{name:relations.get(name,0) for name in ("org_members","org_arrivals")}


class SignedServiceUpdates(TestCase):
    def _service(self):
        service = test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp()
        service.prepare()
        return service

    def test_result_wakes_only_caller_once_dispatch_and_reads_do_not(self):
        self._result()

    def _result(self, *, scale=None, analyze=False):
        from contextlib import nullcontext
        service = self._service()
        w, actor = service.w, service.actor
        observations = {}
        if scale is not None:
            with w.db(write=True) as db:
                parent, sector = db.execute("SELECT parent_id,sector FROM org_members WHERE id=%s",(actor,)).fetchone()
                _callback_roster(db,w,parent,sector,scale,"service-callback",analyze)
        collect, placed = org_updates.collect, org_updates._placed

        def observe(db, watched):
            changed = org_updates._changed(db,watched)
            if not changed.get("service_requests"):
                return collect(db,watched)
            state, = db.execute("SELECT state FROM org_service_requests WHERE id=ANY(%s)",
                                (sorted(changed["service_requests"]),)).fetchone()
            result,projections,relations = _callback_projection(db,watched,collect,placed)
            self.assertNotIn(state,observations)
            expected = ({actor:"work"},[((actor,),1)]) if state=="succeeded" else ({},[((),0)])
            self.assertEqual((result,projections),(("work",expected[0]),expected[1]))
            observations[state] = relations
            return result

        with patch.object(cloud_updates,"publish") as publish, (
                patch.object(org_updates,"collect",side_effect=observe) if scale is not None else nullcontext()):
            service.call(service.request)
            self.assertTrue(service.tick())
            complete = service.call(service.lookup)
            self.assertEqual(complete["state"], "succeeded")
            self.assertEqual([c.args[3] for c in publish.call_args_list if c.args[3]],
                             [{service.actor:"work"}])
            service.transport.assert_called_once()
            publish.reset_mock()
            self.assertEqual(service.call(service.lookup),complete)
            self.assertFalse(service.tick())
            publish.assert_not_called()
        return observations

    def test_service_callback_projection_skips_unrelated_current_roster(self):
        small = self._result(scale=0)
        self.assertEqual(set(small),{"queued","dispatch","succeeded"})
        for analyze in (False,True):
            with self.subTest(analyze=analyze):
                large = self._result(scale=1000,analyze=analyze)
                self.assertEqual(large.keys(),small.keys())
                for state, relations in large.items():
                    for name, scanned in relations.items():
                        self.assertLessEqual(scanned,small[state][name]+100,
                                             (state,name,small[state][name],scanned))


    def _restricted(self, *, mixed_chat=False):
        from contextlib import nullcontext
        from studio import org_requests
        service = self._service()
        queued = service.call(service.request)
        self.assertEqual(queued["state"], "queued")
        manager = service.w.leads["engineering"]
        event, = [e for e in manager.work.overview()["events"]
                  if e["resource"]=="services" and e["actor"]==service.actor]
        with patch.object(cloud_updates,"publish") as publish:
            manager.work.restrict(event["id"],reason="Outside the shared objective",operation="block-terminal-service")
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",{service.actor:"work"})])
            service.denied(service.lookup)
            self.assertNotIn("services",service.call(dict(action="catalog"))["resources"])
            publish.reset_mock()
            report=org_requests.report
            def settle(db,row,now,*args,**kwargs):
                report(db,row,now,*args,**kwargs)
                store.event(db,now,"owner","message","Fixture question","Check the example.",
                            peer=service.w.members[1],notify=True)
            with patch.object(org_requests,"report",settle) if mixed_chat else nullcontext():
                self.assertTrue(service.tick())
            service.transport.assert_not_called()
            self.assertEqual(service.usage(),(0,0,1))
            # Owner audit changes; no second work wake for the restricted
            # actor, but a legitimate chat in the same commit still arrives.
            expected=("all",{service.w.members[1]:"chat"}) if mixed_chat else ("work",{})
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[expected])
            publish.reset_mock()
            service.denied(service.lookup)
            self.assertNotIn("services",service.call(dict(action="catalog"))["resources"])
            self.assertEqual(manager.work.inspect(event["id"])["state"],"held")
            self.assertFalse(service.tick())
            publish.assert_not_called()
        with service.w.db() as db:
            self.assertEqual(db.execute("SELECT state FROM org_service_requests WHERE id=%s",(queued["id"],)).fetchone()[0],"held")

    def test_restricted_service_terminal_keeps_audit_without_second_wake(self):
        self._restricted()

    def _moved(self):
        service = self._service()
        self.assertEqual(service.call(service.request)["state"],"queued")
        w = service.w
        w.now += 1
        view = w.founder.work.placements()
        plan = current(view["packet"])
        plan[w.names[0]].update(role="Packaging checks")
        self.assertEqual(w.founder.work.place(view,dict(placements=list(plan.values())),operation="move-service-user")["changed"],1)
        service.denied(service.lookup)
        grant = service.call(dict(action="catalog"))["resources"]["services"]
        self.assertNotEqual(grant,service.lookup["grant"])
        lookup = dict(service.lookup,grant=grant)
        self.assertEqual(service.call(lookup)["state"],"queued")
        with patch.object(cloud_updates,"publish") as publish:
            self.assertTrue(service.tick())
            service.transport.assert_not_called()
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",{service.actor:"work"})])
            publish.reset_mock()
            result = service.call(lookup)
            self.assertEqual(result["state"],"held")
            self.assertNotIn("response",result)
            self.assertFalse(service.tick())
            publish.assert_not_called()

    def test_changed_seat_current_token_can_read_original_service_state(self):
        self._moved()


    def test_restricted_service_terminal_keeps_other_current_hints(self):
        self._restricted(mixed_chat=True)


class PermissionUpdates(TestCase):
    def test_signed_permission_changes_wake_only_current_receiver(self):
        self._permissions()

    def _permissions(self):
        from studio import cloud_assembly, cloud_learning
        service = test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp()
        service.share()
        w, actor = service.w, service.actor
        with w.db(write=True) as db:
            cpu.sample(db,w.now)
        with patch.object(cloud_updates,"publish") as publish:
            def check(hints=None):
                if hints is None:
                    publish.assert_not_called()
                else:
                    self.assertEqual([c.args[2:] for c in publish.call_args_list], [("work",hints)])
                publish.reset_mock()

            def service_menu():
                return service.menu()["services"]

            def compute():
                return agent_arrival.call(w.reopen(0),"compute",dict(action="status"),w.transport)["result"]["grants"]

            def cpu_decide(data):
                with w.db(write=True) as db:
                    return org_peer_compute.decide(db,w.now,data,deployment=service.deployment)

            def cpu_grant(operation):
                with w.db() as db:
                    view=org_peer_compute.owner(db,w.now,deployment=service.deployment)
                    member=next(r for r in view["actors"] if r["actor"]==actor)
                return dict(action="grant",actor=actor,scope=member["scope"],slot=cpu.SLOT,revision=1,
                            limit=4,minutes=30,operation=operation)

            # Grant and decision receipt roll back together. No phantom
            # callback or usable permission.
            approval=service.permission()
            with w.db(write=True) as db:
                db.execute("SAVEPOINT grant_probe")
                cloud_learning.decide(db,w.now,approval,deployment=service.deployment)
                db.execute("ROLLBACK TO grant_probe")
                db.execute("RELEASE grant_probe")
            self.assertEqual(service_menu(),[])
            check()
            granted=service.approve(approval)
            check({actor:"work"})
            self.assertEqual(service.approve(approval),granted)
            self.assertEqual(len(service_menu()),1)
            self.assertEqual(service.menu(index=1)["services"],[])
            check()
            pause=dict(granted,action="pause",request_id="pause-service-notice")
            self.assertEqual(service.approve(pause)["revision"],2)
            check({actor:"work"})
            self.assertFalse(service_menu())
            service.approve(pause)
            check()
            # An already paused approval has no current inventory change.
            service.revoke()
            check()
            service.approve()
            check({actor:"work"})
            service.revoke()
            check({actor:"work"})
            self.assertFalse(service_menu())
            check()
            # General/team permission does not create a signed direct service
            # binding, even to an otherwise current placed manager.
            service.approve(service.permission(team=True))
            check()
            service.revoke()
            check()

            # CPU approval uses its exact existing seat/ancestry binding. A
            # lost owner reply, status read or same-state update is not a wake.
            proposal=cpu_grant("cpu-notice-1")
            with w.db(write=True) as db:
                db.execute("SAVEPOINT grant_probe")
                org_peer_compute.decide(db,w.now,proposal,deployment=service.deployment)
                db.execute("ROLLBACK TO grant_probe")
                db.execute("RELEASE grant_probe")
            self.assertEqual(compute(),[])
            check()
            granted_cpu=cpu_decide(proposal)
            check({actor:"work"})
            self.assertEqual(cpu_decide(proposal),granted_cpu)
            self.assertEqual(compute()[0]["id"],granted_cpu["id"])
            check()
            revoke=dict(action="revoke",id=granted_cpu["id"],operation="cpu-revoke-1")
            receipt=cpu_decide(revoke)
            check({actor:"work"})
            self.assertEqual(cpu_decide(revoke),receipt)
            self.assertEqual(compute(),[])
            check()

            # A role move invalidates these exact grants. Revoking their old
            # audit rows may refresh the owner, never the replacement seat.
            service.approve()
            check({actor:"work"})
            granted_cpu=cpu_decide(cpu_grant("cpu-notice-2"))
            check({actor:"work"})
            w.now+=1
            chart=w.founder.work.placements()
            plan=current(chart["packet"])
            plan[w.names[0]].update(role="Packaging checks")
            self.assertEqual(w.founder.work.place(chart,dict(placements=list(plan.values())),
                                                operation="resource-role-change")["changed"],1)
            publish.reset_mock() # existing authorized placement invalidation
            self.assertFalse(service_menu())
            self.assertFalse(compute())
            check()
            service.revoke()
            check({})
            cpu_decide(dict(action="revoke",id=granted_cpu["id"],operation="cpu-revoke-2"))
            check({})

            # Even the identical signing key can return under a new placement.
            # Its own old grant rows never wake or authorize the new stay.
            service.approve()
            check({actor:"work"})
            granted_cpu=cpu_decide(cpu_grant("cpu-notice-3"))
            check({actor:"work"})
            returning=w.reopen(0)
            self.assertEqual(agent_arrival.call(returning,"leave",{},w.transport)["state"],"left")
            w.now+=1
            invitation=cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                             authorize=lambda:True)["invitation"]
            self.assertEqual(agent_arrival.join(returning,invitation,dict(test_peer_placement.PROFILE,
                name=w.names[0]),w.transport)["state"],"submitted")
            chart=w.founder.work.placements()
            plan=current(chart["packet"])
            pending=next(r for r in chart["packet"]["applications"] if not r["current"])
            plan[w.names[0]]=place(pending["application"],plan["Engineering lead"]["application"],
                                   "engineering",role="Build verification")
            self.assertEqual(w.founder.work.place(chart,dict(placements=list(plan.values())),
                                                operation="resource-signed-rejoin")["placed"],1)
            fresh=agent_arrival.call(returning,"status",{},w.transport)["member"]
            self.assertNotEqual(fresh,actor)
            publish.reset_mock() # the distinct new placement has its own hint
            self.assertFalse(service_menu())
            self.assertFalse(compute())
            check()
            service.revoke()
            check({})
            cpu_decide(dict(action="revoke",id=granted_cpu["id"],operation="cpu-revoke-3"))
            check({})
            service.actor=actor=fresh
            service.approve()
            check({fresh:"work"})
            cpu_decide(cpu_grant("cpu-notice-4"))
            check({fresh:"work"})
            service.transport.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires the disposable loopback PostgreSQL fixture.")
class Postgres(IsolatedAsyncioTestCase):
    async def test_signed_manager_move_reaches_current_colleagues(self):
        from tests.test_cloud_updates import get,service
        p=test_peer_placement.Placement()
        setup_fixture(self,p)
        agents=[p.submit(name) for name in ("Ada","Bob","Cam","Dan")]
        p.call(p.decision(policy=test_peer_tasks.chart))
        a,b,c,d=[agent_arrival.call(agent,"status",{},p.exchange)["member"] for agent in agents]
        eve=p.submit("Eve")
        view=p.preview()
        ref=next(r["application"] for r in view["packet"]["applications"] if r["name"]=="Eve")
        p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],operation="other-team",
                    plan=dict(partial=True,placements=[place(ref,sector="developers",rank="manager",role="Developer lead")])))
        e=agent_arrival.call(eve,"status",{},p.exchange)["member"]
        endpoint=service(p.path.pool,p.path.record_namespace)
        async with (cloud_updates.listen(endpoint,a) as former,cloud_updates.listen(endpoint,c) as new,
                    cloud_updates.listen(endpoint,b) as moved,cloud_updates.listen(endpoint,d) as peer,
                    cloud_updates.listen(endpoint,e) as unrelated,cloud_updates.listen(endpoint,"coordinator") as head):
            view=p.preview()
            ids={r["name"]:r["application"] for r in view["packet"]["applications"]}
            plan=dict(partial=True,placements=[place(ids["Bob"],ids["Cam"],"community",role="Writer")])
            result=p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],operation="move-real",plan=plan))
            self.assertEqual(result["changed"],1)
            for updates in (former,new,moved,peer,head,unrelated):
                self.assertEqual(await get(updates),"work")

    async def test_transaction_bound_dm_reaches_only_owner_and_recipient(self):
        from tests.pg_fixture import pg_pool
        from tests.test_cloud_updates import get, service
        with seeded_roster.workspace(), pg_pool(shared=True) as pool:
            ws = pg_workspace.Workspace(pool)
            with ws.org_database(write=True) as db:
                cpu.prepare(db,cpu.NOW)
                cpu.Applicant(db,cpu.NOW,"rpc")
            endpoint = service(pool, ws.record_namespace)
            async with (cloud_updates.listen(endpoint,None) as owner,
                        cloud_updates.listen(endpoint,"auxpow") as recipient,
                        cloud_updates.listen(endpoint,"rpc") as unrelated):
                with self.assertRaises(InterruptedError), pool.connection():
                    with ws.org_database(write=True) as db:
                        store.event(db,cpu.NOW,"owner","message","First","Discarded",peer="rpc",notify=True)
                    raise InterruptedError
                with pool.connection():
                    with ws.org_database(write=True) as db:
                        store.event(db,cpu.NOW,"owner","message","Second","Saved",peer="auxpow",notify=True)
                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(owner.get(),.05)
                self.assertEqual(await get(recipient),"chat")
                self.assertEqual(await get(owner),"chat")
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(unrelated.get(),.05)


class OversightUpdates(TestCase):
    def test_team_work_refreshes_current_supervisors(self):
        self._check()

    def test_team_callback_projection_skips_unrelated_current_roster(self):
        small = self._check(scale=0)
        for analyze in (False,True):
            with self.subTest(analyze=analyze):
                large = self._check(scale=1000,analyze=analyze)
                for before,after in zip(small,large,strict=True):
                    for name, scanned in after.items():
                        self.assertLessEqual(scanned,before[name]+100,(name,before[name],scanned))

    def _check(self, *, scale=None, analyze=False):
        from contextlib import nullcontext
        from tests.peer_workspace import peer_workspace
        from tests.test_peer_records import recipe, evidence
        with peer_workspace() as w:
            a,b=(agent_peers.Client(x,w.transport) for x in w.agents)
            root=w.founder.work
            lead=w.leads["engineering"].work
            other=w.leads["marketing"].work
            circle={x.sync()["actor"]:"work" for x in (a,b,lead)}
            oversight={**circle,root.sync()["actor"]:"work"}
            observations=[]
            outsider=other.sync()["actor"] if scale is not None else None
            if scale is not None:
                with w.db(write=True) as db:
                    sector=db.execute("SELECT sector FROM org_members WHERE id=%s",(outsider,)).fetchone()[0]
                    _callback_roster(db,w,outsider,sector,scale,"team-callback",analyze)
            collect,placed=org_updates.collect,org_updates._placed
            def observe(db,watched):
                changed=org_updates._changed(db,watched)
                if not (set(changed)&{"peer_entries","peer_task_events","peer_claims"}):
                    return collect(db,watched)
                result,projections,relations=_callback_projection(db,watched,collect,placed)
                observations.append((result,projections,relations))
                return result
            with patch.object(cloud_updates,"publish") as publish, (
                    patch.object(org_updates,"collect",side_effect=observe) if scale is not None else nullcontext()):
                def check(expected=None):
                    self.assertEqual([c.args[2:] for c in publish.call_args_list],
                                     [] if expected is None else [("work",expected)])
                    publish.reset_mock()
                def post(client,item,op):
                    return client.publish(item,grant=client.sync()["grant"],operation=op)["id"]
                key=post(a,need(audience="team"),"team-task")
                check(oversight)
                self.assertTrue(records(root.sync())[key]["oversight"])
                self.assertNotIn(key,records(other.sync()))
                for step in ("volunteer","submit"):
                    page=b.sync()
                    request=dict(target=key,step=step,grant=page["grant"],
                                 stamp=records(page)[key]["task"]["stamp"],
                                 operation=step,body="Ready for review.")
                    receipt=b.task(**request)
                    check(oversight)
                    self.assertEqual(b.task(**request),receipt)
                    check()
                self.assertIn("approve",records(root.sync())[key]["task"]["offers"])
                if scale is not None:
                    self.assertEqual(len(observations),3)
                    for result,projection,_ in observations:
                        self.assertEqual((result,projection),(("work",oversight),
                            [(tuple(sorted(oversight)),len(oversight))]))
                    with w.db() as db:
                        every=dict.fromkeys(placed(db),"work")
                    public=post(a,need(),"public-task")
                    check(every)
                    self.assertIn(public,records(other.sync()))
                    self.assertEqual(observations[-1][1],[(None,len(every))])
                    with w.db(write=True) as db:
                        db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=%s",(key,))
                        store.event(db,w.now,"owner","message","Fixture question","Check the result.",
                                    peer=outsider,notify=True)
                    mixed={**oversight,outsider:"chat"}
                    self.assertEqual([c.args[2:] for c in publish.call_args_list],[("all",mixed)])
                    self.assertEqual(observations[-1][1],[(tuple(sorted(mixed)),len(mixed))])
                    return [row[2] for row in observations[:3]]
                ref=post(b,recipe(key),"deliver")
                check(oversight)
                fail=post(a,evidence(ref,"fail","Independent check"),"contrary")
                check(oversight)
                page=records(root.sync())
                self.assertTrue(page[ref]["contested"])
                self.assertNotIn(fail,page)
                hidden=post(b,dict(kind="record",target=key,title="Private note",body="Team details"),"private")
                check(circle)
                self.assertNotIn(hidden,records(root.sync()))
                # Savepoint rollback never wakes anyone.
                with w.db(write=True) as db:
                    db.execute("SAVEPOINT ignored")
                    db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=%s",(ref,))
                    db.execute("ROLLBACK TO ignored")
                    db.execute("RELEASE ignored")
                check()
                self.assertEqual(records(root.sync())[ref]["state"],"active")
                # Shift the task's author to another reporting line. The old
                # team record no longer grants supervisor oversight.
                w.now+=1
                view=root.placements()
                plan=current(view["packet"])
                plan[w.names[0]].update(sector="marketing",manager=plan["Marketing lead"]["application"])
                root.place(view,dict(placements=list(plan.values())),operation="move-author")
                publish.reset_mock()
                self.assertNotIn(key,records(root.sync()))
                # A still-authorized withdrawal of stale history changes only
                # the existing team circle, never a former oversight reader.
                with w.db(write=True) as db:
                    db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=%s",(key,))
                check({x.sync()["actor"]:"work" for x in (b,lead)})
                self.assertNotIn(key,records(root.sync()))
                self.assertNotIn(key,records(other.sync()))
                # A deeper branch has two oversight-only readers, not just
                # the root. The new team lead's circle is unchanged.
                nested=w.leads["community"].work
                w.now+=1
                view=root.placements()
                plan=current(view["packet"])
                plan["Community lead"].update(sector="engineering",manager=plan["Engineering lead"]["application"])
                plan[w.names[1]].update(manager=plan["Community lead"]["application"])
                root.place(view,dict(placements=list(plan.values())),operation="nested-team")
                publish.reset_mock()
                nested_circle={x.sync()["actor"]:"work" for x in (b,nested)}
                full={**nested_circle,lead.sync()["actor"]:"work",root.sync()["actor"]:"work"}
                key=post(b,need(audience="team"),"nested-task")
                check(full)
                for supervisor in (lead,root):
                    self.assertTrue(records(supervisor.sync())[key]["oversight"])
                self.assertNotIn(key,records(other.sync()))
                self.assertNotIn(key,records(a.sync()))


class PausedContactUpdates(TestCase):
    def _check(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from studio import (agent_anam_provision, agent_chat, agent_host,
                            agent_initiative, agent_models, agent_online, agent_placement,
                            agent_peer_work, agent_worker, org_arrivals)
        from studio.agent import Agent
        from tests.test_agent_arrival import PROFILE
        from tests.test_peer_exact_branch import ExactBranch
        t=ExactBranch.fixture(self)
        p=t.p
        # A separate signed listener with a real local worker origin. Its
        # transport stays entirely inside the disposable fixture.
        def send(packet):
            return p.exchange(packet)
        send.studio_origin="https://studio.example.invalid:443"
        with p.db() as db:
            token=org_arrivals.invite(db,p.now,batch=p.batch)
        listener=Agent.create(p.root/"listener","Listener")
        self.assertEqual(agent_arrival.join(listener,token,dict(PROFILE,name="Listener"),send)["state"],"submitted")
        chart=t.aster.placements()
        plan=current(chart["packet"])
        candidate=next(row["application"] for row in chart["packet"]["applications"] if row["name"]=="Listener")
        t.aster.place(chart,dict(partial=True,placements=[place(candidate,plan["Cam"]["application"],"community",role="Researcher")]),operation="place-listener")
        listener_id=agent_arrival.call(listener,"status",{},send)["member"]
        listener.memory(enabled=True,profile="Independent conversation memory.")
        bob=t.bob.sync()["actor"]
        clients={getattr(t,name).sync()["actor"]:agent_chat.Client(getattr(t,name).agent,p.exchange)
                 for name in ("aster","ada","cam","dan")}
        clients[listener_id]=agent_chat.Client(listener,send)
        reader=t.dan.sync()["actor"]
        excluded=clients.pop(reader)
        with p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(reader,))
        p.share(False)
        with self.assertRaises(ValueError):
            excluded.contacts()
        before={actor:client.contacts()["items"] for actor,client in clients.items()}
        self.assertTrue(all(bob in {row["id"] for row in rows} and reader not in {row["id"] for row in rows}
                            for rows in before.values()))
        with patch.object(cloud_updates,"publish",wraps=cloud_updates.publish) as publish:
            # A rolled-back roster edit cannot emit a refresh.
            with p.db() as db:
                db.execute("SAVEPOINT contact_leave")
                store.retire(db,p.now,store.member(db,bob),"Synthetic rollback.",False)
                db.execute("ROLLBACK TO contact_leave")
                db.execute("RELEASE contact_leave")
            publish.assert_not_called()
            self.assertEqual({actor:c.contacts()["items"] for actor,c in clients.items()},before)
            def leave():
                self.assertEqual(agent_arrival.call(t.bob.agent,"leave",{},p.exchange)["state"],"left")
            from tests.test_cloud_updates import get,service
            endpoint=service(p.path.pool,p.path.record_namespace)
            async def delivered():
                async with (cloud_updates.listen(endpoint,listener_id) as recipient,
                            cloud_updates.listen(endpoint,bob) as departed,
                            cloud_updates.listen(endpoint,reader) as excluded):
                    leave()
                    self.assertEqual(await get(recipient),"chat")
                    for updates in (departed,excluded):
                        with self.assertRaises(TimeoutError):
                            await asyncio.wait_for(updates.get(),.05)
            asyncio.run(delivered())
            self.assertEqual([c.args[2:] for c in publish.call_args_list],
                             [("work",dict.fromkeys(clients,"chat"))])
            area=publish.call_args.args[3][listener_id]
            publish.reset_mock()
            leave()
            publish.assert_not_called()
            after={actor:client.contacts()["items"] for actor,client in clients.items()}
            self.assertTrue(all(bob not in {row["id"] for row in rows} for rows in after.values()))
            publish.assert_not_called()
            with self.assertRaises(ValueError):
                mail.post(t.cam.agent,bob,"Old cached recipient",p.exchange,operation="stale-post")
            publish.assert_not_called()
            # Feed the actual emitted area into the reference worker. A chat
            # invalidation admits only the normal signed mail/replay lane,
            # never the work/host/renderer or model path.
            p.sent.clear()
            args, _, _, _ = agent_worker.configuration([
                "listener", "--mail", "--mail-tools", "--participate", "1",
                "--allow-paid-participation", "--oversee-participation",
            ])
            with ExitStack() as checks:
                checks.enter_context(patch.object(agent_arrival,"https",return_value=send))
                for module,method in ((agent_host,"serve"),(agent_anam_provision,"coordinator"),
                                      (agent_placement,"idle"),(agent_initiative,"idle"),
                                      (agent_peer_work,"advance"),(agent_models,"complete")):
                    checks.enter_context(patch.object(module,method,side_effect=AssertionError("No new work or inference")))
                fleet=SimpleNamespace(slot=lambda name:listener.path)
                host=SimpleNamespace(parent="listener")
                self.assertEqual(agent_online._answer(fleet,"listener",None,area,args,host),"idle")
            self.assertIn("poll",[packet["action"] for packet in p.sent])
            self.assertTrue(all(packet["action"] in ("poll","events","presence") for packet in p.sent))
            with store.database(p.path) as db:
                self.assertFalse(db.table_exists("org_turns"))

    def test_paused_contact_departure_refreshes_chat_without_work(self):
        self._check()
