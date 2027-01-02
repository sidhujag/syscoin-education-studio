"""Native coordinator succession preserves current signed authority, custody and chronology."""
from unittest import TestCase
from tests import historical_work_receipts
from studio import org_roster,org_store
from tests.native_pg_fixture import native_workspace,reopen_workspace


class FreshRoot(TestCase):
    def test_first_seat_lookup_in_a_writer_uses_the_current_root(self):
        from studio import org_peer_access
        workspace=self.enterContext(native_workspace(now=1000))
        with org_store.database(workspace,write=True) as db:
            root=org_roster.coordinator(db)
            # An owner may inspect seats in a transaction that also changes the team.
            scope=org_peer_access.Scope(db,1001,"owner",owner=True,read_only=True)
            with db.transaction(force_rollback=True):
                db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(1001,root))
                with self.assertRaisesRegex(ValueError,"reporting root"):
                    scope.seat(root)
        with org_store.database(workspace) as db:
            current=org_peer_access.Scope(db,1002,"owner",owner=True,read_only=True)
            self.assertEqual(current.seat(root).rank,"coordinator")

    def test_native_root_identity_and_history_survive_cold_reopen(self):
        workspace=self.enterContext(native_workspace())
        with org_store.database(workspace,write=True) as db:
            event=org_store.event(db,1001,"coordinator","note","Original author","Shared contribution.")
        cold=reopen_workspace(self,workspace)
        with org_store.database(cold) as db:
            self.assertEqual(org_roster.coordinator(db),"coordinator")
            self.assertEqual(db.execute("SELECT member_id FROM org_events WHERE id=%s",(event,)).fetchone()[0],"coordinator")


class SignedHistory(TestCase):
    def test_root_succession_holds_authority_without_losing_audience_bound_records(self):
        self.journey()

    def test_missing_collaboration_state_cannot_reset_through_succession(self):
        self.missing_collaboration()

    def missing_collaboration(self):
        from tests.peer_workspace import peer_workspace
        from studio import cloud_assembly, org_shared_work, sdk
        from tests.test_peer_records import HTTPStatusError
        for pending in (False,True):
            with self.subTest(pending=pending),peer_workspace() as team:
                status=cloud_assembly.status(team.service)
                request=dict(action="succession_invite",batch=status["batch"],
                             founder_revision=status["founder_revision"])
                if pending:
                    token=cloud_assembly.change(team.service,request,authorize=lambda:True)["invitation"]
                    successor=sdk.Client.create(team.root/"successor",team.transport)
                with team.db(True) as db:
                    revision=org_shared_work.access(db)["revision"]
                    self.assertGreater(revision,0)
                    db.execute("DELETE FROM org_shared_work")
                def evidence():
                    with team.db() as db:
                        names=("org_shared_work","org_founder","org_arrivals","org_members","org_events","org_control")
                        if pending:
                            names+=("org_founder_successions",)
                        return tuple(tuple(map(tuple,db.execute("SELECT * FROM "+name+" ORDER BY 1"))) for name in names)
                before=evidence()
                if pending:
                    with self.assertRaises(HTTPStatusError) as error:
                        successor.join(token,dict(name="Successor",role="Coordinator",region="Global",
                            qualifications="Release checks",introduction="Coordinate release checks."))
                    self.assertEqual(error.exception.response.status_code,409)
                else:
                    with self.assertRaises(org_store.Conflict):
                        cloud_assembly.change(team.service,request,authorize=lambda:True)
                self.assertEqual(evidence(),before)
                self.assertFalse(cloud_assembly.status(team.service)["access"]["can_change"])

    def journey(self):
        from tests.peer_workspace import peer_workspace
        from tests.test_peer_records import need, recipe, HTTPStatusError
        from studio import cloud_assembly, org_chat, org_peer_access, org_peers, org_worklog, sdk
        from studio.agent_resources import Client
        with peer_workspace() as team:
            writer=Client(team.agents[1],team.transport)
            other=Client(team.agents[0],team.transport)
            before=writer.sync()
            grant=before["grant"]
            with team.db() as db:
                root=org_peer_access.Scope(db,team.now,"coordinator")
                scope=org_peer_access.Scope(db,team.now,team.members[1])
                old_name=root.organization_context()["organization"]["coordinator"]
                self.assertEqual(scope.organization_context()["organization"]["coordinator"],old_name)
                self.assertEqual(scope.grant,grant)
            public=writer.publish(need(audience="studio"),grant=grant,operation="pub")["id"]
            private=writer.publish(need(audience="team"),grant=grant,operation="team")["id"]
            contribution=other.publish(recipe(private),grant=other.sync()["grant"],operation="recipe")["id"]
            # Original authorized participants may remove their own explicit
            # links after root succession, but cannot create new links.
            task_key=f"peer:{private}"
            with team.db(True) as db:
                a,b=team.members
                thread=org_chat.pair(a,b)
                event=org_store.event(db,team.now,b,"handoff","Result","The test passed.",peer=a)
                other_event=org_store.event(db,team.now,a,"handoff","Result","The next test passed.",peer=b)
                owner_event=org_store.event(db,team.now,a,"handoff","Result","The last test passed.",peer=b)
                owner_view=org_worklog.View(db,team.now,"owner")
                owner_card=owner_view.card(task_key)
                owner_view.change(dict(key=task_key,thread=thread,event=owner_event,link=True,
                     stamp=owner_card["stamp"],operation="owner-link"))
            old_card=writer.worklog(item=task_key)["card"]
            writer.link_message(old_card,thread=thread,event=event,operation="original-link")
            other_grant=other.sync()["grant"]
            predecessor=team.founder.work
            # Root-authored public record keeps the predecessor's exact identity.
            root_public=predecessor.publish(need(audience="studio"),grant=predecessor.sync()["grant"],
                                           operation="root-public")["id"]
            team.now+=1
            status=cloud_assembly.status(team.service)
            token=cloud_assembly.change(team.service,dict(action="succession_invite",batch=status["batch"],
                founder_revision=status["founder_revision"]),authorize=lambda:True)["invitation"]
            successor=sdk.Client.create(team.root/"successor",team.transport)
            successor.join(token,dict(name="Successor",role="Coordinator",region="Global",
                       qualifications="Release checks",introduction="Coordinate release checks."))
            team.share(True)
            after=writer.sync()
            self.assertNotEqual(grant,after["grant"])
            board={entry["id"]:entry for entry in after["records"]}
            for key in (public,private,contribution,root_public):
                self.assertTrue(board[key]["historical"])
                self.assertEqual(board[key]["state"],"held")
            self.assertFalse(board[private]["task"]["offers"])
            self.assertFalse(board[private]["task"]["stamp"])
            self.assertFalse(board[public]["task"]["offers"])
            newroot=successor.status()["member"]
            self.assertNotEqual(newroot,"coordinator")
            new_board={entry["id"]:entry for entry in successor.work.sync()["records"]}
            self.assertIn(public,new_board)
            self.assertIn(root_public,new_board)
            self.assertNotIn(private,new_board)
            self.assertNotIn(contribution,new_board)
            self.assertEqual(new_board[root_public]["actor"],"coordinator")
            with team.db() as db:
                owner_scope=org_peer_access.Scope(db,team.now,"owner",owner=True)
                self.assertIsNone(owner_scope.seat("coordinator"))
                self.assertEqual(owner_scope.seat(newroot).name,"Successor")
                owner=org_peers.Board(owner_scope)
                self.assertTrue(set((public,private,contribution,root_public))<=owner.records.keys())
                details=org_worklog.View(db,team.now,team.members[1]).detail(f"peer:{private}")
                self.assertEqual(details["card"]["state"],"held")
                self.assertEqual(details["outputs"][0]["id"],contribution)
                old_key=db.execute("SELECT seat FROM org_peer_entries WHERE id=%s",(private,)).fetchone()[0]
                scope=org_peer_access.Scope(db,team.now,team.members[1])
                self.assertFalse(scope.current(team.members[1],old_key))
                self.assertTrue(scope.historical(team.members[1],old_key))
                self.assertEqual(scope.grant,after["grant"])
                self.assertEqual(scope.organization_context()["organization"]["coordinator"],"Successor")
                root=org_peer_access.Scope(db,team.now,newroot)
                self.assertEqual(root.organization_context()["organization"]["coordinator"],"Successor")
                self.assertNotEqual(old_name,"Successor")
            card=writer.worklog(item=task_key)["card"]
            self.assertNotEqual(card["stamp"],old_card["stamp"])
            with self.assertRaises(HTTPStatusError):
                writer.link_message(old_card,thread=thread,event=event,operation="stale-unlink",link=False)
            with self.assertRaises(HTTPStatusError):
                other.link_message(other.worklog(item=task_key)["card"],thread=thread,event=event,
                                   operation="not-my-link",link=False)
            with self.assertRaises(HTTPStatusError):
                writer.link_message(card,thread=thread,event=other_event,operation="new-link")
            result=writer.link_message(card,thread=thread,event=event,operation="my-unlink",link=False)
            self.assertFalse(result["linked"])
            self.assertEqual(writer.link_message(card,thread=thread,event=event,
                                                 operation="my-unlink",link=False)["linked"],False)
            with team.db(True) as db:
                owner_view=org_worklog.View(db,team.now,"owner")
                owner_card=owner_view.card(task_key)
                self.assertFalse(owner_view.change(dict(key=task_key,thread=thread,event=owner_event,
                    stamp=owner_card["stamp"],link=False,operation="owner-unlink"))["linked"])
                self.assertFalse(db.execute("SELECT 1 FROM org_task_threads WHERE task=%s",(task_key,)).fetchone())
                self.assertEqual(db.execute("SELECT count(*) FROM org_task_link_ops").fetchone()[0],4)
            with self.assertRaises(HTTPStatusError):
                writer.withdraw(contribution,grant=after["grant"],operation="not-mine")
            with self.assertRaises(HTTPStatusError):
                other.withdraw(contribution,grant=other_grant,operation="stale-authority")
            with self.assertRaises(HTTPStatusError):
                successor.work.withdraw(root_public,grant=successor.work.sync()["grant"],operation="old-author")
            current_grant=other.sync()["grant"]
            withdrawn=other.withdraw(contribution,grant=current_grant,operation="author-withdraw",
                                     reason="Superseded by a new check")
            self.assertEqual(withdrawn["state"],"withdrawn")
            self.assertEqual(other.withdraw(contribution,grant=current_grant,operation="author-withdraw",
                                            reason="Superseded by a new check"),withdrawn)
            self.assertFalse(writer.worklog(item=task_key)["outputs"])
            with team.db() as db:
                row=db.execute("SELECT actor,details,state FROM org_peer_entries WHERE id=%s",(contribution,)).fetchone()
                self.assertEqual((row["actor"],row["state"]),(team.members[0],"withdrawn"))
                self.assertIn("Find first error",row["details"])
            with self.assertRaises(Exception):
                writer.claim(public,grant=after["grant"],operation="try-claim")
            with self.assertRaises(Exception):
                writer.publish(recipe(private),grant=after["grant"],operation="no-stale-append")
            # A new publication under the current grant can proceed.
            fresh=writer.publish(need(audience="team"),grant=after["grant"],operation="fresh")
            self.assertEqual(fresh["state"],"open")
            # A second root succession preserves the same surviving audience,
            # but still requires yet another entirely fresh execution grant.
            status=cloud_assembly.status(team.service)
            token=cloud_assembly.change(team.service,dict(action="succession_invite",batch=status["batch"],
                founder_revision=status["founder_revision"]),authorize=lambda:True)["invitation"]
            second=sdk.Client.create(team.root/"successor-2",team.transport)
            second.join(token,dict(name="Second Successor",role="Coordinator",region="Global",
                       qualifications="Release checks",introduction="Coordinate release checks."))
            team.share(True)
            again=writer.sync()
            self.assertNotEqual(after["grant"],again["grant"])
            records={entry["id"]:entry for entry in again["records"]}
            self.assertTrue(records[private]["historical"] and records[fresh["id"]]["historical"])
            self.assertEqual(records[root_public]["actor"],"coordinator")
            self.assertNotIn(private,{entry["id"]:entry for entry in second.work.sync()["records"]})
            self.assertEqual(writer.withdraw(public,grant=again["grant"],operation="withdraw-after-two")["state"],
                             "withdrawn")
            self.assertEqual({entry["id"]:entry for entry in writer.sync()["records"]}[public]["state"],
                             "withdrawn")
            with team.db() as db:
                scope=org_peer_access.Scope(db,team.now,team.members[1])
                self.assertTrue(scope.historical(team.members[1],old_key))
                self.assertFalse(scope.current(team.members[1],old_key))


class SuccessionAuthority(TestCase):
    def test_task_link_does_not_reopen_prior_private_oversight(self):
        self.journey()

    def journey(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from tests.test_peer_records import HTTPStatusError
        from studio import agent_arrival, cloud_assembly, org_chat, org_projects, org_store, org_task_threads, sdk
        from tests.peer_workspace import peer_workspace
        with peer_workspace() as team:
            def admin(**data):
                return cloud_assembly.change(team.service,data,authorize=lambda:True)
            # Actual signed roster fixture; project and explicit task link created in a local owner-approved transaction.
            a,b=team.members
            with team.db(True) as db:
                manager=org_store.member(db,org_store.member(db,a)['parent_id'])
                task=historical_work_receipts.seed_project_update(db,manager,team.now,dict(action='create',id=0,title='Review existing project',body='Inspect results.',status='active',lead_id=a))
                key=f'project:{task}'
                thread=org_chat.pair(a,b)
                event=org_store.event(db,team.now,a,'handoff','Release report','The old sample passed.',peer=b)
                org_task_threads.bind(db,team.now,'owner',key,thread,event)
            def read(client, thread):
                return agent_arrival.call(client,'resource',dict(action='conversations',thread=thread),team.transport)['result']
            before=read(team.founder,'task:'+key)
            self.assertIn(event,[i['id'] for i in before['items']])
            status=cloud_assembly.status(team.service)
            invite=admin(action='succession_invite',batch=status['batch'],founder_revision=status['founder_revision'])['invitation']
            clients=[sdk.Client.create(team.root/f'candidate-{i}',team.transport) for i in range(2)]
            start=Barrier(2)
            def contender(index):
                c=clients[index]
                profile=dict(name=f'Candidate {index}',role='Coordinator',region='Global',qualifications='Release checks',introduction='Organize the team.')
                start.wait(20)
                try:
                    r=c.join(invite,profile)
                except HTTPStatusError as error:
                    self.assertIn(error.response.status_code,(403,409))
                    return None
                return (c,r) if r['state']=='placed' else None
            with ThreadPoolExecutor(2) as pool: accepted=list(pool.map(contender,range(2)))
            winner,=[entry for entry in accepted if entry]
            new,receipt=winner
            actor=receipt['member']
            self.assertNotEqual(actor,'coordinator')
            # Preserve exact same timestamp across cutoff; new record ID alone controls chronology.
            status=cloud_assembly.status(team.service)
            admin(action='access',preview=status['access']['preview'],enabled=True,goal=team.goal)
            with self.assertRaises(HTTPStatusError): team.founder.work.placements()
            self.assertFalse(read(new,thread)['items'])
            from studio import org_peer_access
            from tests.native_pg_metrics import trace_statements
            with team.db() as db:
                retired=tuple(db.execute("""SELECT a.member,s.previous_key FROM org_founder_successions s
                    JOIN org_arrivals a ON a.id=s.previous WHERE s.state='placed'""").fetchone())
                with trace_statements() as current_reads:
                    scope=org_peer_access.Scope(db,team.now,'owner',owner=True,read_only=True)
                    self.assertEqual(scope.seat(actor).rank,'coordinator')
                self.assertFalse(any('FROM org_founder_successions' in q for q in current_reads))
                with trace_statements() as historic_reads:
                    self.assertTrue(scope.retired_root_history(*retired))
                    self.assertFalse(scope.retired_root_history(actor,retired[1]))
                self.assertEqual(sum('FROM org_founder_successions' in q for q in historic_reads),1)
            with team.db(True) as db:
                self.assertEqual(org_roster.coordinator(db),actor)
                self.assertEqual(db.execute("SELECT count(*) FROM org_founder_successions WHERE state='placed'").fetchone()[0],1)
                frozen=org_peer_access.Scope(db,team.now,'owner',owner=True,read_only=True)
                with db.transaction(force_rollback=True):
                    db.execute("ALTER TABLE org_founder_successions RENAME TO old_successions")
                    self.assertTrue(frozen.retired_root_history(*retired))
                    fresh=org_peer_access.Scope(db,team.now,'owner',owner=True,read_only=True)
                    self.assertFalse(fresh.retired_root_history(*retired))
                self.assertIn(event,[i['id'] for i in org_task_threads.linked(db,team.now,a,key)['items']])
                self.assertIn(event,[i['id'] for i in org_task_threads.linked(db,team.now,'owner',key)['items']])
                later=org_store.event(db,team.now,a,'handoff','New report','The new sample passed.',peer=b)
                org_task_threads.bind(db,team.now,'owner',key,thread,later)
            self.assertEqual([i['id'] for i in read(new,'task:'+key)['items']],[later])
