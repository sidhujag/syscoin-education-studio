"""Signed exchanges in temporary blocks, plus an opt-in isolated PG integration."""
from tests import seeded_roster
import asyncio
import os
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_peers, agent_resources
from studio import cloud_updates, org_chat, org_peer_compute, org_store as store, org_updates, pg_workspace
from tests import test_peer_compute as cpu, test_peer_hosts, test_peer_placement, test_peer_tasks
from tests import test_peer_services
from tests.independent_fixtures import _Pool, _Workspace
from tests.independent_fixtures import current, place
from tests.test_peer_records import need, records


class ChannelStateUpdates(TestCase):
    def test_group_state_changes_refresh_only_current_members(self):
        self._state(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_group_state_changes_refresh_only_current_members_postgres(self):
        self._state(postgres=True)

    def _state(self, *, postgres):
        from studio import org_groups, organization
        from tests.test_agent_chat import Channels, PostgresChannels
        f=(PostgresChannels if postgres else Channels)()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.team
        if not postgres:
            pool=_Pool(workspace_image=p.path.read_bytes())
            self.addCleanup(pool.db.close)
            p.path=p.service.swarm.db_path=_Workspace(pool)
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
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())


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
        self.pool = _Pool(workspace_image=p.path.read_bytes())
        self.addCleanup(self.pool.db.close)
        self.ws = p.path = p.service.swarm.db_path = _Workspace(self.pool)
        self.publish = self.enterContext(patch.object(cloud_updates, "publish"))

    def check(self, owner="", members=None):
        if not owner:
            self.publish.assert_not_called()
            return
        self.publish.assert_called_once()
        pg, namespace, area, hints = self.publish.call_args.args
        self.assertIs(pg.db, self.pool.db)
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

    def test_savepoint_rollback_coalescing_and_no_persistent_triggers(self):
        with self.p.db() as db:
            self.message(db,self.b)
            db.execute("SAVEPOINT skip")
            self.message(db,self.c)
            db.execute("ROLLBACK TO skip")
            db.execute("RELEASE skip")
            self.message(db,self.b)
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,1,2,'offline','working')""",(self.b,))
        self.check("all", {self.b:"all"})
        with store.database(_Workspace(self.pool)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_temp_master").fetchall())
            self.assertFalse(db.execute("""SELECT 1 FROM sqlite_master
                WHERE name='studio_changes' OR name LIKE 'notify_%'""").fetchall())
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=?", (self.c,)).fetchone()[0],0)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        with self.p.db() as db:
            db.execute("UPDATE org_turns SET deadline=99")
        self.check()
        with self.p.db() as db:
            db.execute("UPDATE org_turns SET status='completed'")
        self.check("work", {self.b:"work"})

    def test_no_hints_when_a_write_or_persist_fails_or_nothing_changed(self):
        revision = self.ws.revision()
        with self.assertRaises(InterruptedError), self.p.db() as db:
            self.message(db,self.b)
            raise InterruptedError
        with patch.object(pg_workspace,"_persist",side_effect=InterruptedError), \
                self.assertRaises(InterruptedError), self.p.db() as db:
            self.message(db,self.a)
        with self.p.db() as db:
            db.execute("SELECT 1")
        self.assertEqual(self.ws.revision(),revision)
        self.check()

    def test_new_dm_does_not_scan_message_or_invitation_history(self):
        with self.p.db() as db:
            for _ in range(1000):
                self.message(db,self.d)
            db.executemany("""INSERT INTO org_arrivals(reference,invite_hash,expires)
                VALUES(?,'',0)""", ((str(i),) for i in range(2000)))
        self.publish.reset_mock()
        original = org_updates.collect
        ticks = []
        def measured(db, watched):
            db.set_progress_handler(lambda:ticks.append(1),100)
            try:
                return original(db,watched)
            finally:
                db.set_progress_handler(None,0)
        with patch.object(org_updates,"collect",side_effect=measured), self.p.db() as db:
            self.message(db,self.a)
        self.check("chat", {self.a:"chat"})
        self.assertLess(len(ticks),50)

    def test_private_proposal_creation_decision_and_unrelated_polling(self):
        with self.p.db() as db:
            db.execute("""CREATE TABLE org_patch_proposals(id INTEGER PRIMARY KEY,
                actor TEXT, reviewer TEXT, decision TEXT, reason TEXT)""")
            db.execute("INSERT INTO org_patch_proposals VALUES(1,?,?,'','Private')",(self.b,self.a))
        self.check("work", {self.a:"work",self.b:"work"})
        with self.p.db() as db:
            db.execute("UPDATE org_patch_proposals SET decision=decision")
            db.execute("UPDATE org_control SET version=version+1")
            db.execute("UPDATE org_arrivals SET serial=serial+1")
            db.execute("UPDATE org_minds SET next_at=next_at+100")
        self.check()
        with self.p.db() as db:
            db.execute("UPDATE org_patch_proposals SET decision='decline'")
            self.message(db,self.c)
        self.check("all", {self.a:"work",self.b:"work",self.c:"chat"})

    def test_notifications_are_inside_the_outer_transaction_after_blocks(self):
        revision = self.ws.revision()
        self.pool.db.execute("CREATE TABLE hints(area)")
        def queue(pg, namespace, owner, members):
            self.assertIs(pg, self.pool.local.connection)
            self.assertEqual(pg.db.execute("SELECT revision FROM studio_workspace").fetchone()[0],revision+1)
            pg.db.execute("INSERT INTO hints VALUES(?)",(owner,))
        self.publish.side_effect = queue
        with self.assertRaises(InterruptedError), self.pool.connection():
            with self.p.db() as db:
                self.message(db,self.b)
            self.assertEqual(self.pool.db.execute("SELECT area FROM hints").fetchone()[0],"chat")
            raise InterruptedError
        self.assertEqual(self.ws.revision(),revision)
        self.assertFalse(self.pool.db.execute("SELECT * FROM hints").fetchall())

    def test_optional_capture_collection_or_publishing_failure_preserves_write(self):
        for module, method in ((org_updates,"watch"),(org_updates,"collect"),(cloud_updates,"publish")):
            with self.subTest(method=method), patch.object(module,method,side_effect=RuntimeError), \
                    self.assertLogs(pg_workspace.LOG,level="WARNING"), self.p.db() as db:
                self.message(db,self.b)
        with store.database(self.ws) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE peer_id=?", (self.b,)).fetchone()[0],3)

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
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)", (self.b,))
            db.execute("UPDATE org_arrivals SET sponsor='hosted' WHERE member=?", (self.a,))
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?", (self.p.now,self.d))
        # Cam loses a direct report as well as receiving a chat. The
        # sponsored, reading-only and retired members remain excluded.
        self.check("all", {self.c:"all","coordinator":"work"})

    def test_explicit_sharing_is_independent_of_hosted_start_and_stop(self):
        with self.p.db() as db:
            db.execute("UPDATE org_control SET enabled=1")
        self.check("work")
        with self.p.db() as db:
            db.execute("UPDATE org_control SET enabled=0")
            self.message(db,self.b)
        self.check("all", {self.b:"chat"})
        with self.p.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.check("work", {"coordinator":"work"})
        with self.p.db() as db:
            db.execute("DELETE FROM org_shared_work")
            db.execute("UPDATE org_control SET enabled=1")
        self.check("work", dict.fromkeys(("coordinator",self.a,self.b,self.c,self.d),"all"))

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
            db.execute("UPDATE org_members SET role='Other' WHERE id=?", (self.b,))
        self.publish.reset_mock()
        with self.p.db() as db:
            db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=?", (task,))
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
            position=tuple(db.execute("SELECT parent_id,sector,rank,role FROM org_members WHERE id=?",(self.d,)).fetchone())
        self.publish.reset_mock()
        result=update("nested-move",lambda ids:[place(ids["Bob"],ids["Eli"],"engineering",rank="manager",role="Build lead")])
        self.assertEqual(result["changed"],2)  # the chart counts changed ancestry, too
        with self.p.db() as db:
            self.assertEqual(tuple(db.execute("SELECT parent_id,sector,rank,role FROM org_members WHERE id=?",(self.d,)).fetchone()),position)
        self.check("work",dict.fromkeys(("coordinator",self.a,self.c,e,f,self.b,self.d),"work"))
        self.assertNotEqual(worker.sync()["grant"],grant)
        self.check()
        with self.p.db() as db:
            db.execute("SAVEPOINT move_back")
            db.execute("UPDATE org_members SET parent_id=? WHERE id=?",(f,self.b))
            db.execute("ROLLBACK TO move_back")
            db.execute("RELEASE move_back")
        self.check()
        grant=worker.sync()["grant"]
        with self.p.db() as db:
            # Both changes commit. The changed seat pin is visible to all
            # current colleagues, not an intermediate reporting grant.
            db.execute("UPDATE org_members SET parent_id=? WHERE id=?",(f,self.b))
            db.execute("UPDATE org_members SET parent_id=? WHERE id=?",(e,self.b))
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
        pool = _Pool()
        self.addCleanup(pool.db.close)
        workspace = _Workspace(pool)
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
    def _completion(self, *, postgres):
        if postgres:
            from tests.pg_fixture import pg_pool
            self.enterContext(seeded_roster.workspace())
            workspace = pg_workspace.Workspace(self.enterContext(pg_pool()),None)
        else:
            pool = _Pool()
            self.addCleanup(pool.db.close)
            workspace = _Workspace(pool)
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
                    db.execute("UPDATE org_members SET parent_id=? WHERE id='auxpow'",(parent,))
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
        self._completion(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_terminal_receipt_only_wakes_exact_current_cpu_binding_postgres(self):
        self._completion(postgres=True)


class HostTerminalUpdates(TestCase):
    def _completion(self, *, postgres):
        from studio import org_arrivals, org_peer_resources
        from tests.test_agent_chat import Channels, PostgresChannels
        f=(PostgresChannels if postgres else Channels)()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=f.team
        if not postgres:
            pool=_Pool(workspace_image=p.path.read_bytes())
            self.addCleanup(pool.db.close)
            p.path=p.service.swarm.db_path=_Workspace(pool)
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
                    row=db.execute("SELECT state,response,outcome FROM org_peer_host_jobs WHERE id=?",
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
        self._completion(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_terminal_host_receipt_only_wakes_exact_current_binding_postgres(self):
        self._completion(postgres=True)


class SignedServiceUpdates(TestCase):
    def _service(self, postgres=False):
        service = test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp(postgres=postgres)
        service.prepare()
        return service

    def test_result_wakes_only_caller_once_dispatch_and_reads_do_not(self):
        self._result()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_result_wakes_only_caller_once_postgres(self):
        self._result(postgres=True)

    def _result(self, postgres=False):
        service = self._service(postgres)
        with patch.object(cloud_updates,"publish") as publish:
            service.call(service.request)
            self.assertTrue(service.tick())
            complete = service.call(service.lookup)
            self.assertEqual(complete["state"], "succeeded")
            self.assertEqual([c.args[3] for c in publish.call_args_list if c.args[3]],
                             [{service.actor:"work"}])
            publish.reset_mock()
            self.assertEqual(service.call(service.lookup),complete)
            self.assertFalse(service.tick())
            publish.assert_not_called()

    def _restricted(self, postgres=False):
        service = self._service(postgres)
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
            self.assertTrue(service.tick())
            service.transport.assert_not_called()
            # Owner audit changes; no second wake for the worker, which
            # cannot read its service state while the category is restricted.
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",{})])
            publish.reset_mock()
            service.denied(service.lookup)
            self.assertNotIn("services",service.call(dict(action="catalog"))["resources"])
            self.assertEqual(manager.work.inspect(event["id"])["state"],"held")
            self.assertFalse(service.tick())
            publish.assert_not_called()
        with service.w.db() as db:
            self.assertEqual(db.execute("SELECT state FROM org_service_requests WHERE id=?",(queued["id"],)).fetchone()[0],"held")

    def test_restricted_service_terminal_keeps_audit_without_second_wake(self):
        self._restricted()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_restricted_service_terminal_keeps_audit_without_second_wake_postgres(self):
        self._restricted(postgres=True)

    def _moved(self, postgres=False):
        service = self._service(postgres)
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

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_changed_seat_current_token_can_read_original_service_state_postgres(self):
        self._moved(postgres=True)


    def _historical(self, postgres=False):
        from studio import cloud_services, org_grants, org_requests
        service = test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp(postgres=postgres)
        w, actor = service.w, service.actor
        # Valid older independent workspace with retained general service
        # accounting. Only the historical fixture enables the old route to
        # seed exact reservation receipts; no hosted work or network runs.
        with w.db(write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            targets = cloud_services.targets(db,w.now)
            target, = [t for t in targets if t["action"]=="service_read"]
            grant = org_grants.manage(db,w.now,dict(action="grant",operation="service_read",target=target["target"],
                actor=actor,team=False,day_limit=3,expires_at=w.now+3600,max_micros=80,limit_micros=240,
                evidence="Historical receipt",remedy="Inspect the old attempt",confirm=True),targets)
            org_requests._install(db)
            selected, = org_requests.discover(db,actor,w.now,target["target"])
            for number in range(3):
                plan,encoded=org_requests.prepare(selected,"check",dict(id=f"fixture-{number}"))
                self.assertTrue(org_requests.enqueue(db,w.now,store.member(db,actor),selected,plan,encoded,
                    f"historical:fixture-{number}"))
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")

        def missing(db, table):
            return not org_peer_access.installed(db,table)

        from studio import org_peer_access
        with w.db() as db:
            self.assertTrue(missing(db,"org_peer_service_jobs"))
            self.assertTrue(missing(db,"org_peer_service_grants"))
        with patch.object(cloud_updates,"publish") as publish:
            self.assertTrue(service.tick())
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",{})])
            publish.reset_mock()
            # Empty optional child schema is valid even if an older restored
            # image has no direct signed grant table. A reader may not install it.
            with w.db(write=True) as db:
                db.execute("""CREATE TABLE org_peer_service_jobs(
                    id INTEGER PRIMARY KEY REFERENCES org_service_requests(id),
                    grant_id INTEGER NOT NULL REFERENCES org_peer_service_grants(grant_id),
                    packet TEXT NOT NULL, payload TEXT NOT NULL, plan TEXT NOT NULL)""")
            publish.assert_not_called()
            self.assertTrue(service.tick())
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("work",{})])
            publish.reset_mock()
            # Another legitimate event in the same write must survive even
            # though the historical service has no independent recipient.
            report=org_requests.report
            def settle(db,row,now,*args,**kwargs):
                report(db,row,now,*args,**kwargs)
                store.event(db,now,"owner","message","Fixture question","Check the example.",peer=w.members[1],notify=True)
            with patch.object(org_requests,"report",settle):
                self.assertTrue(service.tick())
            self.assertEqual([c.args[2:] for c in publish.call_args_list],[("all",{w.members[1]:"chat"})])
            publish.reset_mock()
            self.assertFalse(service.tick())
            publish.assert_not_called()
        service.transport.assert_not_called()
        with w.db() as db:
            self.assertTrue(missing(db,"org_peer_service_grants"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_service_jobs").fetchone()[0],0)
            self.assertEqual([tuple(r) for r in db.execute("SELECT state,response FROM org_service_requests ORDER BY id")],
                             [("held",None)]*3)
            self.assertEqual(tuple(org_grants._usage(db,w.now,grant["id"])),(0,0,3))

    def test_legacy_service_terminal_without_direct_grant_table_keeps_other_hints(self):
        self._historical()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_legacy_service_terminal_without_direct_grant_table_keeps_other_hints_postgres(self):
        self._historical(postgres=True)


class PermissionUpdates(TestCase):
    def test_signed_permission_changes_wake_only_current_receiver(self):
        self._permissions(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_signed_permission_changes_wake_only_current_receiver_postgres(self):
        self._permissions(postgres=True)

    def _permissions(self, *, postgres):
        from studio import cloud_assembly, cloud_learning
        service = test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp(postgres=postgres)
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

            # A newly created optional schema, grant and decision receipt all
            # roll back together. No phantom callback or usable permission.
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
            # Retained legacy general/team permission is not a signed direct
            # service binding, even to an otherwise current placed manager.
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
        p.setUp()
        self.addCleanup(p.doCleanups)
        agents=[p.submit(name) for name in ("Ada","Bob","Cam","Dan")]
        p.call(p.decision(policy=test_peer_tasks.chart))
        a,b,c,d=[agent_arrival.call(agent,"status",{},p.exchange)["member"] for agent in agents]
        eve=p.submit("Eve")
        view=p.preview()
        ref=next(r["application"] for r in view["packet"]["applications"] if r["name"]=="Eve")
        p.call(dict(action="apply",stamp=view["stamp"],grant=view["grant"],operation="other-team",
                    plan=dict(partial=True,placements=[place(ref,sector="developers",rank="manager",role="Developer lead")])))
        e=agent_arrival.call(eve,"status",{},p.exchange)["member"]
        p._large_chart_backend()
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

    @seeded_roster.workspace()
    async def test_transaction_bound_dm_reaches_only_owner_and_recipient(self):
        from tests.pg_fixture import pg_pool
        from tests.test_cloud_updates import get, service
        with pg_pool() as pool:
            ws = pg_workspace.Workspace(pool,None)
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
        self._check(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_team_work_refreshes_current_supervisors_postgres(self):
        self._check(postgres=True)

    def _check(self, *, postgres):
        from tests.peer_workspace import peer_workspace
        from tests.test_peer_records import recipe, evidence
        with peer_workspace(postgres=postgres) as w:
            a,b=(agent_peers.Client(x,w.transport) for x in w.agents)
            root=w.founder.work
            lead=w.leads["engineering"].work
            other=w.leads["marketing"].work
            circle={x.sync()["actor"]:"work" for x in (a,b,lead)}
            oversight={**circle,root.sync()["actor"]:"work"}
            with patch.object(cloud_updates,"publish") as publish:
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
                    db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=?",(ref,))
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
                    db.execute("UPDATE org_peer_entries SET state='withdrawn' WHERE id=?",(key,))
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
    def _check(self, postgres=False):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from studio import (agent_anam_provision, agent_chat, agent_host,
                            agent_initiative, agent_models, agent_online, agent_placement,
                            agent_peer_work, org_arrivals)
        from studio.agent import Agent
        from tests.test_agent_arrival import PROFILE
        from tests.test_peer_exact_branch import ExactBranch
        t=ExactBranch.fixture(self,postgres)
        p=t.p
        if not postgres:
            pool=_Pool(workspace_image=p.path.read_bytes())
            self.addCleanup(pool.db.close)
            p.path=p.service.swarm.db_path=_Workspace(pool)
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
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(reader,))
        p.share(False)
        with self.assertRaises(ValueError):
            excluded.contacts()
        before={actor:client.contacts()["items"] for actor,client in clients.items()}
        self.assertTrue(all(bob in {row["id"] for row in rows} and reader not in {row["id"] for row in rows}
                            for rows in before.values()))
        with patch.object(cloud_updates,"publish",wraps=cloud_updates.publish if postgres else None) as publish:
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
            if postgres:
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
            else:
                leave()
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
            args=SimpleNamespace(mail=True,mail_tools=True,resources="",participate=1,
                                 allow_paid_participation=True,oversee_participation=True)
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
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_paused_contact_departure_refreshes_chat_without_work(self):
        self._check()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_paused_contact_departure_refreshes_chat_without_work_postgres(self):
        self._check(postgres=True)
