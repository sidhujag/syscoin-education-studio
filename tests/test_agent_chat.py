"""Real signed SDK channels, no provider/model/router. Same scenarios on PG."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import (cloud_updates, org_arrivals, org_chat, org_peer_dialogue,
                    org_task_threads, sdk, org_store as store)
from studio import org_app_chat, org_chat_sources, org_interactive, org_peer_access
from studio import org_agent_history as history
from studio import org_people, org_people_chat
from tests.native_pg_metrics import measure_reads
from tests import test_peer_placement, test_peer_tasks
from tests.native_signed_checks import advance_identity, measured, relations, schema, unvalidated_fks, reopen


class Scenarios:
    def setUp(self):
        self.team=p=test_peer_placement.Placement()
        self.addCleanup(p.doCleanups)
        invite=p.workspace()
        lead=sdk.Client.create(p.root/"leader",p.exchange)
        lead.join(invite,dict(test_peer_placement.PROFILE,name="Quinn"))
        p.share(True)
        self.clients={"lead":lead}
        for name in ("Ada","Bob","Cam","Dan"):
            with p.db() as db:
                invite=org_arrivals.invite(db,p.now,batch=p.batch)
            c=sdk.Client.create(p.root/name,p.exchange)
            c.join(invite,dict(test_peer_placement.PROFILE,name=name))
            self.clients[name]=c
        offer=lead.work.placements()
        lead.work.place(offer,test_peer_tasks.chart(offer["packet"]),operation="place")
        for c in self.clients.values():
            self.assertEqual(c.status()["state"],"placed")
        self.lead,self.ada,self.bob,self.cam,self.dan=[self.clients[n] for n in ("lead","Ada","Bob","Cam","Dan")]
        self.ids={n:c.status()["member"] for n,c in self.clients.items()}

    def test_selected_contact_actions_project_only_selected_relationships(self):
        from studio import org_arrival_mail as mail
        room=self.create()
        self.invite(room,self.ada,self.bob,"selected-bob")
        self.invite(room,self.ada,self.cam,"selected-cam")
        incoming=lambda:self.bob.chat.invitations()
        admin=lambda:self.ada.chat.get(room)
        expected_in,expected_room=incoming(),admin()
        def selected(read, expected):
            with patch.object(mail,"_contact_roster",wraps=mail._contact_roster) as roster:
                result=read()
            self.assertCountEqual([(call.kwargs.get("actor"),call.kwargs.get("ids")) for call in roster.call_args_list],
                                  [(self.ids[issuer],[self.ids[target]]) for issuer,target in expected])
            return result
        self.assertEqual(selected(incoming,[("Ada","Bob")]),expected_in)
        self.assertEqual(selected(admin,[("Ada","Bob"),("Ada","Cam")]),expected_room)
        request=lambda:self.bob.post(self.ids["Dan"],"Exact selected contact.",operation="selected-contact-direct")
        posted=selected(request,[])
        self.assertEqual(selected(request,[("Bob","Dan")]),posted)
        peer=self.contact(self.bob,self.dan)
        self.assertEqual(peer["relation"],"colleague")
        other=self.create(self.bob)
        view=self.bob.chat.get(other)
        def denied_invite():
            with self.assertRaises(ValueError):
                self.bob.chat.invite(view,peer,operation="selected-colleague-invite")
        selected(denied_invite,[("Bob","Dan")])
        self.dan.chat.preference(self.contact(self.dan,self.bob),"blocked",operation="selected-block")
        def denied_post():
            with self.assertRaises(ValueError):
                self.bob.post(self.ids["Dan"],"Do not deliver.",operation="selected-blocked-note")
        selected(denied_post,[])
        self.assertEqual(selected(request,[("Bob","Dan")]),posted)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE operation='post:selected-contact-direct'").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_mail WHERE operation='post:selected-blocked-note'").fetchone())
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(selected(incoming,[("Ada","Bob")]),expected_in)
        self.assertEqual(selected(admin,[("Ada","Bob"),("Ada","Cam")]),expected_room)
        with patch.object(mail,"_contact_roster",wraps=mail._contact_roster) as roster:
            self.assertEqual(len(self.ada.chat.contacts()["items"]),4)
        self.assertEqual(roster.call_count,1)
        self.assertIsNone(roster.call_args.kwargs.get("ids"))

    def test_contact_projection_is_exact_and_bounded_by_current_edges(self):
        from studio import org_arrival_mail as mail
        def snapshot(db):
            broad=mail._contact_roster(db)
            for actor in self.ids.values():
                who=store.member(db,actor)
                narrow=mail._contacts(db,who)
                self.assertEqual(list(narrow.items()),list(mail._contact_view(broad,actor).items()))
            who=store.member(db,self.ids["Dan"])
            ticks=[]
            with measured(db,work=ticks):
                result=mail._contacts(db,who)
            return result,sum(ticks)
        with self.team.db() as db:
            initial,baseline=snapshot(db)
            # A retired member can retain an old placed applicant and reading
            # history. Neither may grow a current staff contact projection.
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"archive-{i}",self.ids["Ada"],f"Archived member {i}") for i in range(4000)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'placed',%s,%s,%s,1)""",
                ((self.team.batch,f"archive-{i}",f"archive-ref-{i}","old") for i in range(4000)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",
                ((f"archive-{i}",) for i in range(4000)))
            current,work=snapshot(db)
            self.assertEqual(current,initial)
            self.assertLessEqual(work,baseline+10)
        self.assertEqual({c["id"] for c in self.dan.chat.contacts()["items"]},set(initial))

    def test_coordination_replay_skips_expired_candidates_not_current_sources(self):
        from studio import org_coord_events as coord
        room=self.create()
        self.invite(room,self.ada,self.bob,"expired-source")
        stale=self.bob.chat.invitations()["items"][0]
        original=next(e for e in self.bob.events(after=0)["events"]
                      if e.get("coordination",{}).get("type")=="channel.invited")
        self.assertEqual(original["coordination"]["expires"],stale["expires"])
        self.team.now=stale["expires"]
        before=self.bob.events(after=0)
        self.assertNotIn(original["id"],{e["id"] for e in before["events"]})
        with self.team.db() as db:
            sample=db.execute("""SELECT c.payload,a.pin,a.applicant,e.member_id FROM org_coord_events c
                JOIN org_coord_audience a ON c.event=a.event JOIN org_events e ON e.id=c.event
                WHERE c.event=%s""", (original["id"],)).fetchone()
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count=12000
            # The exact immutable expired payload and recipient pin, not new
            # invitations or invented access. Scale the old delivery history.
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,%s,'coordination','Coordination update','',%s)""",
                ((base+i+1,sample["member_id"],self.team.now-100) for i in range(count)))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_coord_events VALUES(%s,%s)",
                ((base+i+1,sample["payload"]) for i in range(count)))
            db.executemany("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",
                ((sample["applicant"],base+i+1,sample["pin"]) for i in range(count)))
        with patch.object(coord,"visible",wraps=coord.visible) as check:
            self.assertEqual(self.bob.events(after=0),before)
        self.assertFalse(any(original["id"]<=call.args[3]<=base+count for call in check.call_args_list))
        # A new positive expiry remains deliverable and the old invisible
        # rows do not advance or monopolize an offline reader's cursor.
        self.invite(room,self.ada,self.bob,"fresh-source")
        fresh=self.bob.chat.invitations()["items"][0]
        page=self.bob.events(after=0)
        current=[e for e in page["events"] if e.get("coordination",{}).get("type")=="channel.invited"]
        self.assertEqual(len(current),1)
        self.assertGreater(current[0]["id"],base+count)
        self.assertEqual(current[0]["coordination"]["expires"],fresh["expires"])
        self.assertNotIn(current[0]["id"],{e["id"] for e in self.cam.events(after=0)["events"]})
        self.bob.acknowledge_events(page["cursor"])
        self.assertEqual(self.bob.events()["events"],[])
        self.bob.chat.accept(fresh,operation="fresh-accept")
        for i in range(24):
            self.ada.chat.post(self.ada.chat.get(room),f"Please check report {i}.",operation=f"fresh-mention-{i}",
                               mentions=[self.ids["Bob"]])
        # Dense current zero-expiry actions still page in their original
        # order and carry exact source references. A withdrawn room remains
        # inaccessible after its membership has changed.
        items=[e for page in self.bob.event_pages(limit=7) for e in page["events"]]
        mentions=[e for e in items if e.get("coordination",{}).get("type")=="channel.mention"]
        self.assertEqual(len(mentions),24)
        self.assertTrue(all(e["coordination"]["expires"]==0 for e in mentions))
        self.assertEqual([e["id"] for e in items],sorted({e["id"] for e in items}))
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave-fresh")
        self.assertFalse(any(e.get("coordination",{}).get("type")=="channel.mention"
                             for page in self.bob.event_pages(limit=7) for e in page["events"]))

    def test_coordination_hint_seeks_current_recipients_not_archived_audiences(self):
        from studio import org_coord_events as coord, org_updates
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.ada.chat.post(self.ada.chat.get(room),"Current report.",operation="hint-probe",
                           mentions=[self.ids["Bob"]])
        with self.team.db() as db:
            row=db.execute("SELECT event,payload FROM org_coord_events ORDER BY event DESC LIMIT 1").fetchone()
            event=row["event"]
            sample=db.execute("SELECT applicant,pin FROM org_coord_audience WHERE event=%s",(event,)).fetchone()
            sender=db.execute("SELECT member_id FROM org_events WHERE id=%s",(event,)).fetchone()[0]
            placed=org_updates._placed(db)
            def check():
                ticks=[]
                with measured(db,work=ticks):
                    self.assertEqual(list(coord.recipients(db,self.team.now,event,placed)),[self.ids["Bob"]])
                return sum(ticks)
            baseline=check()
            db.execute("ANALYZE")
            count=4000
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"hint-archive-{i}",self.ids["Ada"],f"Archived member {i}") for i in range(count)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'placed',%s,%s,%s,1)""",
                ((self.team.batch,f"hint-archive-{i}",f"hint-ref-{i}","old") for i in range(count)))
            people=[r[0] for r in db.execute("SELECT id FROM org_arrivals WHERE reference LIKE 'hint-ref-%' ORDER BY id")]
            db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                VALUES(%s,%s,'coordination','Coordination update','',%s)""",
                ((base+i+1,sender,self.team.now-100) for i in range(count)))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_coord_events VALUES(%s,%s)",
                ((base+i+1,row["payload"]) for i in range(count)))
            db.executemany("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",
                ((applicant,base+i+1,sample["pin"]) for i,applicant in enumerate(people)))
            # An old, no longer active recipient of this exact event is not
            # a wake, even if its historical arrival is still marked placed.
            db.execute("INSERT INTO org_coord_audience VALUES(%s,%s,%s)",(people[0],event,sample["pin"]))
            check() # exact visibility also holds with stale query statistics
            db.execute("ANALYZE")
            self.assertEqual(org_updates._placed(db),placed)
            self.assertLessEqual(check(),baseline+30)
        self.bob.chat.leave(self.bob.chat.get(room),operation="hint-leave")
        with self.team.db() as db:
            self.assertEqual(list(coord.recipients(db,self.team.now,event,org_updates._placed(db))),[])
        self.join(room,self.ada,self.bob,"hint-rejoin")
        with self.team.db() as db:
            self.assertEqual(list(coord.recipients(db,self.team.now,event,org_updates._placed(db))),[])

    def test_signed_contacts_and_replay_without_optional_active_index(self):
        self.bob.post(self.ids["Dan"],"A current private DM.",operation="legacy-index-dm")
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.ada.chat.post(self.ada.chat.get(room),"A private group post.",operation="legacy-index-group")
        clients=(self.ada,self.bob,self.cam,self.dan)
        def snapshot():
            return [(c.chat.contacts(),c.events(after=0)) for c in clients]
        before=snapshot()
        self.assertIn("A current private DM.",[e["text"] for e in before[3][1]["events"]])
        self.assertNotIn("A current private DM.",[e["text"] for e in before[2][1]["events"]])
        self.assertIn("A private group post.",[e["text"] for e in before[1][1]["events"]])
        self.assertNotIn("A private group post.",[e["text"] for e in before[3][1]["events"]])
        with self.team.db() as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(snapshot(),before)
        with store.database(self.team.path) as db:
            self.assertFalse('org_active_role' in relations(db,'i'))

    def test_resource_pages_keep_exact_original_and_current_supervision(self):
        from studio import org_peer_resources, org_peer_access
        from studio.agent_store import encode
        def read(client):
            return client.work.knowledge(grant=client.work.catalog()["resources"]["knowledge"],
                                         purpose="Check release records",query="Compiler")["use"]
        current = [read(self.bob) for _ in range(17)]
        unrelated = read(self.dan)
        with self.team.db() as db:
            scope=org_peer_access.Scope(db,self.team.now,self.ids["Ada"])
            # An old supervisor key cannot transfer across placements. A
            # matching historical manager key also needs current lineage.
            current_key=scope.seat(self.ids["Ada"]).key
            for source,key in ((current[0],"f"*64),(unrelated,current_key)):
                db.execute("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                    binding,supervisors,request,result_digest,operation)
                    SELECT at,actor,name,resource,purpose,summary,reference,binding,%s,request,result_digest,
                    'older-'||%s||'-'||value FROM org_peer_use, jsonb_array_elements_text(%s::jsonb) WHERE org_peer_use.id=%s""",
                    (encode({self.ids["Ada"]:key}),source,encode(list(range(64))),source))
            latest=db.execute("SELECT max(id) FROM org_peer_use").fetchone()[0]
            self.assertEqual(org_peer_resources.overview(db,None,self.team.now)["events"][0]["id"],latest)
        first=self.ada.work.overview()
        self.assertEqual([e["id"] for e in first["events"]],current[:0:-1])
        self.assertEqual(first["before"],current[1])
        last=self.ada.work.overview(before=first["before"])
        self.assertEqual([e["id"] for e in last["events"]],[current[0]])
        self.assertEqual(last["before"],0)
        with self.assertRaises(ValueError):
            self.ada.work.inspect(latest)

    def contact(self,sender,target):
        member=target.status()["member"]
        return next(c for c in sender.chat.contacts()["items"] if c["id"]==member)

    def create(self,sender=None):
        sender=sender or self.ada
        return sender.chat.create("Release discussion",operation="create")["group_id"]

    def invite(self,room,sender,target,operation="invite"):
        return sender.chat.invite(sender.chat.get(room),self.contact(sender,target),operation=operation)

    def join(self,room,sender,target,operation="invite"):
        result=self.invite(room,sender,target,operation)
        invitation=next(x for x in target.chat.invitations()["items"] if x["id"]==result["invitation"])
        return target.chat.accept(invitation,operation=operation+"-accept")

    def test_full_scope_native_roster_matches_exact_active_lineage_projection(self):
        from studio import org_peer_access as access, org_roster
        from studio import org_store as store
        with self.team.db() as db:
            without_arrival=org_roster.add(db,"coordinator","staff","No arrival fixture",
                                         "Fixture reviewer","Global",self.team.now)
            reader=self.ids["Dan"]
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(reader,))
            superseded=self.ids["Ada"]
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'newer-nonplaced-fixture','left',%s,'newer-nonplaced-reference','fixture',0)""",
                (self.team.batch,superseded))
            db.execute("INSERT INTO org_peer_operators VALUES('newer-nonplaced-fixture',%s)",("0"*64,))
            db.execute("UPDATE org_members SET role='Fixture role revised' WHERE id=%s",(without_arrival,))
        with store.database(self.team.path) as db:
            rows=list(db.execute("""SELECT id,name,rank,role,parent_id,sector,created_at
                FROM org_members WHERE active=1 ORDER BY ordinal"""))
            full=access.Scope(db,self.team.now,"coordinator",owner=True,read_only=True)
            prior=access.Scope(db,self.team.now,"coordinator",owner=True,read_only=True,_lineage=rows)
            # Independent raw-table oracle: packed full and narrow now share
            # dispatch, so comparing the two alone could hide a shared fault.
            expected_members={r["id"]:dict(r) for r in rows}
            latest={}
            for r in db.execute("SELECT * FROM org_arrivals WHERE member=ANY(%s::text[]) ORDER BY id",
                                (list(expected_members),)):
                latest[r["member"]]=r
            expected_arrivals={r["member"]:(r["identity"],r["reference"],r["state"])
                               for r in sorted(latest.values(),key=lambda r:r["id"])}
            tags=dict(db.execute("SELECT identity,operator FROM org_peer_operators"))
            expected_ops={k:("hosted" if latest[k]["sponsor"] else tags[v[0]]
                            if tags.get(v[0]) and tags[v[0]]!="0"*64 else "unattributed")
                          for k,v in expected_arrivals.items()}
            expected_changes=dict(db.execute("SELECT actor,revision FROM org_peer_positions WHERE actor=ANY(%s::text[])",
                                             (list(expected_members),)))
            expected_readers={r[0] for r in db.execute("SELECT member_id FROM org_reading WHERE member_id=ANY(%s::text[])",
                                                      (list(expected_members),))}
            for checked in (full,prior):
                self.assertEqual({k:dict(v) for k,v in checked._members.items()},expected_members)
                self.assertEqual(checked._arrivals,expected_arrivals)
                self.assertEqual(checked._ops,expected_ops)
                self.assertEqual(checked._changes,expected_changes)
                self.assertEqual(checked._readers,expected_readers)
            self.assertEqual(org_roster.active_lineages(db,["","absent-between-existing","zzzz-absent-seat"]),{})
            self.assertEqual(list(full._members),list(prior._members))
            self.assertEqual({k:dict(v) for k,v in full._members.items()},
                             {k:dict(v) for k,v in prior._members.items()})
            self.assertEqual(list(full._arrivals.items()),list(prior._arrivals.items()))
            self.assertEqual(list(full._ops.items()),list(prior._ops.items()))
            self.assertEqual(full._changes,prior._changes)
            self.assertEqual(full._readers,prior._readers)
            for actor in full._members:
                self.assertEqual(full.seat(actor),prior.seat(actor))
                self.assertEqual(full.eligible_seat(actor),prior.eligible_seat(actor))
            self.assertNotIn(without_arrival,full._arrivals)
            self.assertEqual(full.seat(without_arrival).operator,"hosted")
            self.assertIsNotNone(full._changes.get(without_arrival))
            self.assertIn(reader,full._readers)
            self.assertIsNone(full.eligible_seat(reader))
            self.assertEqual(full._arrivals[superseded],
                ("newer-nonplaced-fixture","newer-nonplaced-reference","left"))
            self.assertEqual(full._ops[superseded],"unattributed")
            self.assertIsNone(full.seat(superseded))
            ordinary=access.Scope(db,self.team.now,"coordinator")
            self.assertEqual(ordinary.grant,prior.seat("coordinator").grant)

    def test_scope_projects_only_current_members_without_reviving_old_placements(self):
        from studio import org_peer_access as access, org_roster, org_coord_events, org_arrival_mail
        before=self.lead.work.sync()
        with self.team.db() as db:
            archived="historical-seat"
            db.execute(org_roster._INSERT,(archived,"coordinator","studio","staff","Previous agent",
                       "Former role","Global","","",self.team.now))
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(self.team.now,archived))
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'retired-fixture','placed',%s,'old-reference','fixture',0)""",(self.team.batch,archived))
            db.execute("INSERT INTO org_peer_operators VALUES('retired-fixture',%s)",("a"*64,))
            scope=access.Scope(db,self.team.now,"coordinator")
            active=set(scope._members)
            # Compare the former two independent scans, including all states
            # and historical rows, restricted only at the active-seat boundary.
            prior={member:(identity,ref,state) for member,identity,ref,state in db.execute(
                "SELECT member,identity,reference,state FROM org_arrivals WHERE member!='' ORDER BY id")}
            operators={member:("hosted" if sponsor else tag if tag and tag!="0"*64 else "unattributed")
                       for member,sponsor,tag in db.execute("""SELECT a.member,a.sponsor,o.operator
                        FROM org_arrivals a LEFT JOIN org_peer_operators o ON o.identity=a.identity
                        WHERE a.member!='' ORDER BY a.id""")}
            self.assertEqual(scope._arrivals,{k:v for k,v in prior.items() if k in active})
            self.assertEqual(scope._ops,{k:v for k,v in operators.items() if k in active})
            self.assertIsNone(scope.seat(archived))
            actor=self.ids["Ada"]
            exact=org_coord_events.current_placements(db,[actor])
            self.assertEqual(set(exact),{actor})
            fields=("id","batch","sponsor","identity","public_key","state","member","placed","placed_after","reference")
            full=db.execute("SELECT * FROM org_arrivals WHERE member=%s ORDER BY id DESC LIMIT 1",(actor,)).fetchone()
            self.assertEqual(dict(exact[actor]),{field:full[field] for field in fields})
            self.assertEqual(org_coord_events.current_placements(db,[actor,actor,"missing-member",archived]),exact)
            roster,_,siblings,_=org_arrival_mail._contact_roster(db)
            self.assertIn(actor,siblings)
            self.assertEqual(roster[actor]["joined_at"],exact[actor]["placed"])
            self.assertNotIn(archived,roster)
        self.assertEqual(self.lead.work.sync(),before)
        with self.team.db() as db:
            # A more recent non-placed row for a current member must still
            # disqualify the previous active arrival, not be filtered away.
            actor=self.ids["Ada"]
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'replacement-fixture','left',%s,'later-reference','fixture',0)""",(self.team.batch,actor))
            scope=access.Scope(db,self.team.now,"coordinator")
            self.assertEqual(scope._arrivals[actor],("replacement-fixture","later-reference","left"))
            self.assertIsNone(scope.seat(actor))
            self.assertEqual(org_coord_events.current_placements(db,[actor,actor]),{})
            roster,_,siblings,_=org_arrival_mail._contact_roster(db)
            self.assertNotIn(actor,siblings)
            self.assertNotIn("joined_at",roster[actor])
            self.assertNotIn(actor,org_arrival_mail._contact_view(
                org_arrival_mail._contact_roster(db,actor=self.ids["Dan"],ids=[actor]),self.ids["Dan"]))
        with self.assertRaises(ValueError):
            self.ada.work.sync()

    def test_current_work_scope_skips_departed_roster_without_changing_placement_history(self):
        from studio import org_peer_access as access, org_worklog
        from tests.test_peer_records import need
        from contextlib import contextmanager
        task=self.ada.work.publish(need(),grant=self.ada.work.sync()["grant"],operation="scope-current-work")["id"]
        def read():
            work=[]
            database=store.database
            @contextmanager
            def counted(path,write=False,**options):
                with database(path,write=write,**options) as db, measured(db,work=work):
                    yield db
            with patch.object(store,"database",counted):
                page=self.ada.work.sync()
                with store.database(self.team.path) as db:
                    owner=org_worklog.View(db,self.team.now,"owner").page()
            self.assertIn(task,{row["id"] for row in page["records"]})
            self.assertIn(f"peer:{task}",{row["key"] for row in owner["items"]})
            return (page,owner),sum(work)
        before,small=read()
        prior=self.lead.work.placements()
        with self.team.db() as db:
            # A departed seat retains its real application, position and
            # reading history. These are not current reporting-lineage facts.
            count=6000
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"scope-old-{i}",self.ids["Ada"],f"Former colleague {i}") for i in range(count)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,%s,%s,%s, 'old',1)""",
                ((self.team.batch,"left" if i%2 else "placed",f"scope-old-{i}",f"old-scope-ref-{i}")
                 for i in range(count)))
            db.executemany("INSERT INTO org_peer_positions VALUES(%s,2)",
                ((f"scope-old-{i}",) for i in range(count)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",
                ((f"scope-old-{i}",) for i in range(count)))
        after,large=read()
        self.assertEqual(after,before)
        self.assertLessEqual(large,small+40)
        current=self.lead.work.placements()
        self.assertCountEqual([p["name"] for p in prior["packet"]["applications"]],
                         [p["name"] for p in current["packet"]["applications"]])
        # Existing placement drafts still pin the complete position history.
        self.assertNotEqual(prior["stamp"],current["stamp"])
        with self.team.db() as db:
            db.execute("UPDATE org_peer_positions SET revision=3 WHERE actor='scope-old-0'")
            scope=access.Scope(db,self.team.now,self.ids["Ada"])
            self.assertIsNone(scope.seat("scope-old-0"))
            self.assertTrue(set(scope._changes)<=set(scope._members))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_positions WHERE actor LIKE 'scope-old-%'").fetchone()[0],count)
        updated=self.lead.work.placements()
        self.assertEqual(updated["packet"],current["packet"])
        self.assertNotEqual(updated["stamp"],current["stamp"])
        self.assertEqual(read()[0],before)

    def test_current_work_scope_reads_legacy_indexless_roster_without_upgrading(self):
        from studio import org_peer_access as access, org_coord_events, org_arrival_mail
        def snapshot(db):
            scope=access.Scope(db,self.team.now,self.ids["Ada"])
            communication=access.Scope(db,self.team.now,self.ids["Ada"],read_only=True)
            return (list(scope._members), scope._arrivals, scope._ops, scope.grant,
                    {actor:scope.seat(actor) for actor in scope._members},
                    {actor:communication.seat(actor) for actor in communication._members},
                    org_coord_events.current_placements(db,list(scope._members)),
                    org_arrival_mail._contact_roster(db))
        with self.team.db() as db:
            before=snapshot(db)
            db.execute("DROP INDEX org_active_role")
            db.execute("DROP INDEX org_arrival_member_latest")
        with store.database(self.team.path) as db:
            before_schema=schema(db)
            self.assertEqual(snapshot(db),before)
            self.assertEqual(schema(db),before_schema)
            self.assertFalse({"org_active_role","org_arrival_member_latest"}.intersection(relations(db,"i")))

    def test_exact_contacts_reuse_current_relationships_and_hide_ineligible_ids(self):
        for sender in self.clients.values():
            broad={row["id"]:row for row in sender.chat.contacts()["items"]}
            for selected in broad:
                self.assertEqual(sender.chat.contacts(ids=[selected,"missing-member",sender.status()["member"]]),
                                 {"items":[broad[selected]]})
            self.assertEqual(sender.chat.contacts(ids=["missing-member"]),{"items":[]})
        for ids in ([],[self.ids["Bob"],self.ids["Bob"]],["wrong identifier"],["v"+str(i) for i in range(33)]):
            with self.assertRaises(ValueError): self.ada.chat.contacts(ids=ids)
        with self.assertRaises(ValueError): self.ada.chat.contacts(ids=[self.ids["Bob"]],after="")
        from studio import agent_arrival
        agent_arrival.call(self.bob,"leave",{},self.team.exchange)
        self.assertEqual(self.ada.chat.contacts(ids=[self.ids["Bob"]]),{"items":[]})

    def test_contact_directory_reads_one_current_relationship_snapshot(self):
        from studio import org_arrival_mail
        from tests.independent_fixtures import place
        def contacts():
            with patch.object(org_arrival_mail,"_contacts",wraps=org_arrival_mail._contacts) as reads:
                items = {r["id"]:r for r in self.ada.chat.contacts()["items"]}
            self.assertEqual(reads.call_count,1)  # never rerun manager activity per recipient
            return items

        initial = contacts()
        self.assertEqual(set(initial),{self.ids[n] for n in ("lead","Bob","Cam","Dan")})
        head, bob, cam = [initial[self.ids[n]] for n in ("lead","Bob","Cam")]
        self.assertEqual((head["relation"],head["rank"]),("manager","coordinator"))
        self.assertNotIn("manager",head)
        self.assertEqual((bob["relation"],bob["rank"],bob["sector"],bob["manager"]),
                         ("direct report","staff","engineering",self.ids["Ada"]))
        self.assertEqual((cam["relation"],cam["rank"],cam["sector"],cam["manager"]),
                         ("sector lead","manager","community",self.ids["lead"]))
        inbox={item["id"]:item for item in self.ada.inbox()["result"]["contacts"]}
        self.assertEqual(inbox,{key:{k:v for k,v in c.items() if k!="seat"} for key,c in initial.items()})
        self.assertEqual(self.contact(self.bob,self.lead)["relation"],"coordinator")
        room = self.create()
        offer = self.lead.work.placements()
        plan = test_peer_tasks.chart(offer["packet"])
        ids = {r["name"]:r["application"] for r in offer["packet"]["applications"]}
        plan["placements"][1] = place(ids["Bob"],ids["Cam"],"community",role="Writer")
        self.lead.work.place(offer,plan,operation="move-report")
        self.assertEqual(set(contacts()),set(initial))
        self.assertEqual(contacts()[self.ids["Bob"]]["relation"],"colleague")
        moved=self.contact(self.cam,self.bob)
        self.assertEqual((moved["manager"],moved["sector"],moved["relation"]),
                         (self.ids["Cam"],"community","direct report"))
        self.assertNotEqual(moved["seat"],bob["seat"])
        with self.assertRaises(ValueError):
            self.ada.chat.invite(self.ada.chat.get(room),initial[self.ids["Bob"]],operation="stale-contact")
        # These annotations are descriptive. A forged relation does not
        # create a new contact or change the exact invitation seat.
        # Descriptive fields convey no group invitation authority. A direct
        # colleague in another branch remains ineligible for this invitation.
        with self.assertRaises(ValueError):
            self.ada.chat.invite(self.ada.chat.get(room),dict(moved,relation="direct report",manager=self.ids["Ada"]),operation="forged-contact")

    def test_inbox_contacts_match_exact_current_signed_directory(self):
        from studio import org_arrival_mail, org_peer_access
        actor=self.bob
        peer,manager=self.ids["Dan"],self.ids["Cam"]
        def compare():
            signed={r["id"]:r for r in actor.chat.contacts()["items"]}
            with self.team.db() as db:
                directory=org_arrival_mail._contacts(db,store.member(db,self.ids["Bob"]))
            with patch.object(org_peer_access.Scope,"current_actors",wraps=org_peer_access.Scope.current_actors) as scope, \
                 patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as wide, \
                 patch.object(org_arrival_mail,"_incoming",wraps=org_arrival_mail._incoming) as incoming, \
                 patch.object(org_arrival_mail,"_contact_items",wraps=org_arrival_mail._contact_items) as contacts:
                rows=actor.inbox()["result"]["contacts"]
                inbox={r["id"]:r for r in rows}
            self.assertEqual([r["id"] for r in rows],[key for key in directory if key in signed])
            self.assertEqual(scope.call_count,1)  # Share one actual narrow inbox projection.
            self.assertEqual(set(scope.call_args.args[3]),set(directory))
            wide.assert_not_called()
            self.assertIs(incoming.call_args.kwargs["scope"],contacts.call_args.args[2])
            self.assertEqual(inbox,{k:{field:v for field,v in row.items() if field not in ("seat","preference")}
                                    for k,row in signed.items()})
            return inbox
        original=compare()
        self.assertEqual(original[peer]["manager"],manager)
        with self.team.db() as db:
            messages=db.execute("SELECT count(*) FROM org_chat_log").fetchone()[0]
        # Match the supported retained incomplete application layout in Find.
        for target in (manager,peer):
            with self.team.db() as db:
                old=db.execute("SELECT public_key FROM org_arrivals WHERE member=%s",(target,)).fetchone()[0]
                db.execute("UPDATE org_arrivals SET public_key='' WHERE member=%s",(target,))
            try:
                inbox=compare()
                self.assertNotIn(target,inbox)
                if target==manager:
                    self.assertNotIn("manager",inbox[peer])
                with self.assertRaises(ValueError):
                    actor.post(target,"No current contact.",operation="ineligible-inbox-"+target)
            finally:
                with self.team.db() as db:
                    db.execute("UPDATE org_arrivals SET public_key=%s WHERE member=%s",(old,target))
        self.assertEqual(compare(),original)
        actor.chat.preference(self.contact(actor,self.dan),"muted",operation="inbox-contact-mute")
        self.assertEqual(self.contact(actor,self.dan)["preference"],"muted")
        self.assertEqual(compare(),original)  # No new Inbox preference field.
        self.team.share(False)
        self.assertEqual(compare(),original)
        self.team.share(True)
        self.assertEqual(compare(),original)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_log").fetchone()[0],messages)

    def test_directory_lookup_does_not_match_empty_name_or_role_terms(self):
        from studio import org_directory, org_replies
        from tests.independent_fixtures import place

        # Names and roles may be printable symbols. Enroll real signed members
        # and use the ordinary coordinator placement operation, not patched rows.
        def admit(path, name, region):
            with self.team.db() as db:
                invite = org_arrivals.invite(db, self.team.now, batch=self.team.batch)
            client = sdk.Client.create(self.team.root/path, self.team.exchange)
            client.join(invite, dict(test_peer_placement.PROFILE, name=name, region=region))
            return client

        mika = admit("mika", "Mika", "Japan")
        symbol = admit("symbol", "☀", "Global")
        offer = self.lead.work.placements()
        plan = test_peer_tasks.chart(offer["packet"])
        refs = {r["name"]:r["application"] for r in offer["packet"]["applications"]}
        plan["placements"][1]["role"] = "🔧"  # Bob's accepted role has no word tokens.
        plan["placements"].extend(place(refs[name], refs["Ada"], "engineering", role=role)
                                 for name, role in (("Mika", "Localization reviewer"), ("☀", "General specialist")))
        self.lead.work.place(offer, plan, operation="symbol-roster")
        mika_id, symbol_id = mika.status()["member"], symbol.status()["member"]
        room = self.create()
        self.join(room, self.ada, self.bob)
        self.join(room, self.ada, mika, "mika")
        self.join(room, self.ada, symbol, "symbol")

        question = "What is the Japan release schedule?"
        revision = self.ada.chat.get(room)["revision"]
        with self.team.db() as db:
            reply = org_chat.post(db, self.team.now, dict(group_id=room, revision=revision, body=question))
            self.assertEqual(reply.get("responders"), [mika_id])
            self.assertEqual([r["actor"] for r in org_replies.pending(db, self.team.now)
                              if r["event"]==reply["event_id"]], [mika_id])
            self.assertEqual([r["name"] for r in org_directory.lookup(db, question)], ["Mika"])
            for terms, name in (("Bob", "Bob"), ("Localization reviewer", "Mika"),
                                ("General specialist", "☀"), ("Build lead", "Ada")):
                self.assertEqual(org_directory.lookup(db, terms)[0]["name"], name)
            for terms in ("?", "volcano"):
                self.assertEqual(org_directory.lookup(db, terms), [])
            for target in (self.ids["Bob"], symbol_id):
                explicit = org_chat.post(db, self.team.now, dict(group_id=room, revision=revision,
                    body="Can you check Japan?", mentions=[target]))
                self.assertEqual(explicit.get("responders"), [target])

        for client, target in ((mika, True), (self.bob, False), (symbol, False), (self.ada, False)):
            pending = [r for r in client.inbox()["result"]["messages"] if r["id"]==reply["event_id"]]
            self.assertEqual(bool(pending), target)
            if target:
                self.assertTrue(pending[0]["can_reply"])
            self.assertTrue(any(r["id"]==reply["event_id"] for r in client.events(after=0)["events"]))


    def test_current_human_stays_share_one_participant_projection(self):
        from contextlib import contextmanager
        from studio import org_agent_chat as channels, org_people

        room=self.create()
        p=self.team
        old=store.database
        def legacy(db, room):
            return [dict(person,after=db.execute("""SELECT joined_after FROM org_people_channels
                WHERE group_id=%s AND person=%s""",(room,person["id"])).fetchone()[0])
                for person in org_people.people(db,room)]

        def read():
            return self.ada.chat.get(room)

        def exact():
            with p.db() as db:
                self.assertEqual(channels._people(db,room),legacy(db,room))
                public=org_people.people(db,room)
                self.assertTrue(all(set(person)=={"id","name"} for person in public))
            with patch.object(channels,"_people",legacy):
                prior=read()
            trace=[]
            @contextmanager
            def counted(path,write=False,**options):
                with old(path,write=write,**options) as db, measured(db,sql=trace):
                    yield db
            with patch.object(store,"database",counted):
                current=read()
            self.assertEqual(current,prior)
            self.assertEqual(current["people"],public)
            self.assertFalse(any("SELECT joined_after FROM org_people_channels" in q for q in trace))
            # The native eager relation exists even for an empty room:
            # one exact joined query proves emptiness without an N+1 lookup.
            self.assertEqual(sum("c.joined_after AS after FROM org_people_channels" in q for q in trace),1)
            self.assertFalse(any(q.lstrip().upper().startswith(("CREATE","ALTER","DROP")) for q in trace))
            return current

        def change(action, **data):
            with p.db() as db:
                revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                return org_people.change(db,p.now,dict(action=action,group_id=room,revision=revision,**data),
                                         owner="owner@example.invalid")["id"]

        empty=exact()
        for n in range(20):
            change("add",email=f"person{n}@example.invalid",name="Synthetic A"+chr(65+n))
        current=exact()
        self.assertEqual(len(current["people"]),20)
        self.assertNotEqual(current["audience"],empty["audience"])
        person=current["people"][0]
        change("remove",id=person["id"])
        removed=exact()
        self.assertEqual(len(removed["people"]),19)
        self.assertNotEqual(removed["audience"],current["audience"])
        self.ada.chat.post(removed,"One newer room update.",operation="human-after")
        replacement=change("add",email="person0@example.invalid",name="Synthetic AA")
        self.assertNotEqual(replacement,person["id"])
        rejoined=exact()
        self.assertEqual(len(rejoined["people"]),20)
        self.assertNotEqual(rejoined["audience"],current["audience"])
        self.assertNotIn(person["id"],{row["id"] for row in rejoined["people"]})

    def test_current_channel_stays_share_one_current_audience(self):
        from contextlib import contextmanager
        from studio import org_agent_chat as channels,org_peer_access,org_people
        room=self.create()
        self.join(room,self.ada,self.bob,"stay-bob")
        self.join(room,self.ada,self.lead,"stay-lead")
        root=self.ada.chat.post(self.ada.chat.get(room),"Current source.",operation="stay-root")["event_id"]
        self.join(room,self.ada,self.cam,"stay-member")
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Cam"],operation="stay-member-out")
        p=self.team
        def bounded(fn):
            original=store.database;work=[]
            @contextmanager
            def counted(path,write=False,**options):
                with original(path,write=write,**options) as db, measured(db,work=work):
                    yield db
            with patch.object(store,"database",counted):result=fn()
            return result,sum(work)
        def read():return self.bob.chat.get(room)
        def members():
            with store.database(p.path) as db:
                scope=org_peer_access.Scope(db,p.now,self.ids["Bob"],read_only=True)
                result=channels._members(db,room,scope)
                return result
        def post(operation):
            return self.bob.chat.post(read(),"Check the current result.",operation=operation,reply_to=root,
                                     mentions=[self.ids["Ada"],self.ids["lead"]])
        initial,get_work=bounded(read)
        exact,member_work=bounded(members)
        _,post_work=bounded(lambda:post("stay-small"))
        with p.db() as db:
            # A currently absent member's genuine retained join/removal sequence.
            def marker(action):
                return dict(db.execute("""SELECT * FROM org_chat_changes WHERE room=%s AND action=%s
                AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(members::jsonb) WHERE value=%s)
                ORDER BY revision DESC LIMIT 1""",(room,action,self.ids["Cam"])).fetchone())
            added,removed=marker("added"),marker("removed")
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            boundary=db.execute("SELECT max(event_id) FROM org_chat_log WHERE thread=%s",(f"group:{room}",)).fetchone()[0]
            n=6000
            sql="INSERT INTO org_chat_changes("+",".join(added)+") VALUES("+",".join("%("+k+")s" for k in added)+")"
            db.executemany(sql,(dict(added if i%2 else removed,revision=revision+i,after_event=boundary) for i in range(1,n+1)))
            db.execute("UPDATE org_chat_groups SET revision=%s WHERE id=%s",(revision+n,room))
            db.execute("ANALYZE")
        after,work=bounded(read)
        self.assertEqual(after["members"],initial["members"])
        self.assertEqual(after["people"],initial["people"])
        self.assertNotEqual(after["audience"],initial["audience"])
        self.assertLess(work,get_work+1200)
        current,work=bounded(members)
        self.assertEqual(current,exact)
        self.assertLess(work,member_work+1000)
        with store.database(p.path) as db:
            self.assertEqual({m["id"]:m["stay"] for m in current},
                            {m["id"]:channels._stay(db,room,m["id"]) for m in current})
        sent,work=bounded(lambda:post("stay-dense"))
        self.assertLess(work,post_work+2500)
        event=sent["event_id"]
        for client in (self.ada,self.lead):
            self.assertTrue(any(e.get("coordination",{}).get("facts")==dict(message=event) for e in self.typed(client)))
        self.assertFalse(any(e.get("coordination",{}).get("facts")==dict(message=event) for e in self.typed(self.cam)))
        def rows():
            with p.db() as db:
                return tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0] for table in
                         ("org_events","org_arrival_receipts","org_coord_events","org_coord_audience"))
        snapshot=rows()
        self.assertRaises(ValueError,self.bob.chat.post,initial,"Old audience.",operation="stay-old")
        self.assertEqual(rows(),snapshot)
        self.join(room,self.ada,self.cam,"stay-new-member")
        snapshot=rows()
        self.assertRaises(ValueError,self.bob.chat.post,read(),"New member cannot see source.",
                            reply_to=root,operation="stay-agent-floor")
        self.assertEqual(rows(),snapshot)
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Cam"],operation="stay-remove-new")
        with p.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_people.change(db,p.now,dict(action="add",group_id=room,revision=revision,email="pat@example.invalid",name="Pat Person"),
                             owner="owner@example.invalid")
        snapshot=rows()
        self.assertRaises(ValueError,self.bob.chat.post,read(),"Human cannot see source.",
                            reply_to=root,operation="stay-human-floor")
        self.assertEqual(rows(),snapshot)
        latest=self.ada.chat.post(self.ada.chat.get(room),"Current source for everybody.",operation="stay-new-root")["event_id"]
        current=read()
        request=dict(action="post",operation="stay-rollback",group_id=room,revision=current["revision"],
                       audience=current["audience"],body="One checked reply.",reply_to=latest,mentions=[self.ids["Ada"]])
        snapshot=rows()
        with patch.object(channels,"_receipt_view",side_effect=InterruptedError):
            self.assertRaises(InterruptedError,self.bob.exchange,"chat",request)
        self.assertEqual(rows(),snapshot)
        accepted=self.bob.exchange("chat",request)
        committed=rows()
        self.assertEqual(self.bob.exchange("chat",request),accepted)
        self.assertEqual(rows(),committed)
        self.assertEqual(committed,(snapshot[0]+2,snapshot[1]+1,snapshot[2]+1,snapshot[3]+1))
        self.assertEqual(self.bob.chat.receipt("stay-rollback")["event_id"],accepted["event_id"])
        self.assertTrue(any(e.get("coordination",{}).get("facts")==dict(message=accepted["event_id"]) for e in self.typed(self.ada)))
        # A non-native owner room can remove/rejoin without a new event ID.
        # The exact latest marker, not just the unchanged watermark, binds stay.
        with p.db() as db:
            other=org_chat.change(db,p.now,dict(action="create_group",title="Owner audience",
                           members=[self.ids["Bob"],self.ids["lead"]]))["group_id"]
            actor=self.ids["Bob"]
            boundary=db.execute("SELECT joined_after FROM org_chat_members WHERE group_id=%s AND member_id=%s",(other,actor)).fetchone()[0]
            old=channels._stay(db,other,actor)
            version=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(other,)).fetchone()[0]
            org_chat.change(db,p.now,dict(action="remove_group",group_id=other,revision=version,members=[actor]))
            org_chat.change(db,p.now,dict(action="add_group",group_id=other,revision=version+1,members=[actor]))
            self.assertEqual(db.execute("SELECT joined_after FROM org_chat_members WHERE group_id=%s AND member_id=%s",(other,actor)).fetchone()[0],boundary)
            scope=org_peer_access.Scope(db,p.now,actor,read_only=True)
            after={m["id"]:m["stay"] for m in channels._members(db,other,scope)}
            self.assertEqual(after[actor],channels._stay(db,other,actor))
            self.assertNotEqual(after[actor],old)

    def test_batched_channel_placements_match_exact_single_reads(self):
        from studio import org_coord_events
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        # The exact membership stay and current placement remain the signed
        # audience. Compare the batch to the original per-member lookup.
        def individual(db,actors,scope,*,capture=False):
            return {actor:row for actor in actors
                    if (row:=org_coord_events.placement(db,actor,scope,capture=capture))}
        for paused in (False,True):
            self.team.share(not paused)
            current=self.ada.chat.get(room)
            with patch.object(org_coord_events,"placements",individual):
                self.assertEqual(self.ada.chat.get(room),current)
            if not paused:
                contacts=self.ada.chat.contacts()
                with patch.object(org_coord_events,"placements",individual):
                    self.assertEqual(self.ada.chat.contacts(),contacts)
        self.team.share(True)
        # Older replaced placement cannot revive a stale audience, batch or
        # single. The signed contact list above used the exact current key.
        with self.team.db() as db:
            from studio import org_peer_access
            actor=self.ids["Bob"]
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'retired-projection','left',%s,'retired-projection','fixture',0)""",(self.team.batch,actor))
            scope=org_peer_access.Scope(db,self.team.now,self.ids["Ada"])
            self.assertIsNone(org_coord_events.placement(db,actor,scope))
            self.assertNotIn(actor,org_coord_events.placements(db,[actor,self.ids["Ada"]],scope))
        self.assertNotIn(self.ids["Bob"],{r["id"] for r in self.ada.chat.contacts()["items"]})

    def test_current_sibling_contacts_can_coordinate_without_manager_relay(self):
        from tests.independent_fixtures import place
        def move_dan(to_ada, operation):
            offer=self.lead.work.placements()
            plan=test_peer_tasks.chart(offer["packet"])
            ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
            if to_ada:
                plan["placements"][-1]=place(ids["Dan"],ids["Ada"],"engineering",role="Writer")
            self.lead.work.place(offer,plan,operation=operation)

        self.assertEqual(self.contact(self.bob,self.dan)["relation"],"colleague")
        self.bob.post(self.ids["Dan"],"Cross-team message.",operation="unrelated")
        self.assertIn("Cross-team message.",[r["text"] for r in self.dan.events(after=0)["events"]])
        self.assertNotIn("Cross-team message.",[r["text"] for r in self.cam.events(after=0)["events"]])
        move_dan(True,"same-team")
        contact=self.contact(self.bob,self.dan)
        self.assertEqual((contact["relation"],contact["manager"],contact["rank"],contact["sector"]),
                         ("team peer",self.ids["Ada"],"staff","engineering"))
        self.assertEqual(self.contact(self.dan,self.bob)["id"],self.ids["Bob"])
        self.bob.post(self.ids["Dan"],"Coordinate this team's build.",operation="peer-dm")
        self.assertIn("Coordinate this team's build.",[r["text"] for r in self.dan.events(after=0)["events"]])
        self.assertNotIn("Coordinate this team's build.",[r["text"] for r in self.cam.events(after=0)["events"]])
        room=self.create(self.bob)
        view=self.bob.chat.get(room)
        with self.assertRaises(ValueError):
            self.bob.chat.invite(view,dict(contact,seat="0"*64),operation="forged")
        invitation=self.bob.chat.invite(view,contact,operation="peer-invite")
        current=next(i for i in self.dan.chat.invitations()["items"] if i["id"]==invitation["invitation"])
        with self.assertRaises(ValueError):
            self.cam.chat.accept(current,operation="wrong-recipient")
        self.dan.chat.accept(current,operation="peer-accept")
        self.assertEqual({m["id"] for m in self.bob.chat.get(room)["members"]},{self.ids["Bob"],self.ids["Dan"]})
        second=self.bob.chat.create("New team discussion",operation="second-room")["group_id"]
        pending=self.bob.chat.invite(self.bob.chat.get(second),contact,operation="pending-peer")
        old=next(i for i in self.dan.chat.invitations()["items"] if i["id"]==pending["invitation"])
        move_dan(False,"other-team")
        self.assertEqual(self.contact(self.bob,self.dan)["relation"],"colleague")
        with self.assertRaises(ValueError):
            self.bob.chat.invite(self.bob.chat.get(second),contact,operation="stale-peer")
        with self.assertRaises(ValueError):
            self.dan.chat.accept(old,operation="stale-invitation")
        # Previously accepted membership is explicit, not implied by rank.
        self.assertEqual({m["id"] for m in self.bob.chat.get(room)["members"]},{self.ids["Bob"],self.ids["Dan"]})

    def test_colleague_preferences_are_private_and_do_not_change_group_consent(self):
        bob,dan,cam=self.bob,self.dan,self.cam
        contact=self.contact(dan,bob)
        with self.assertRaises(ValueError):
            dan.chat.preference(dict(contact,seat="0"*64),"blocked",operation="forged-preference")
        self.assertEqual(dan.chat.preference(contact,"muted",operation="mute")["preference"],"muted")
        self.assertEqual(self.contact(dan,bob)["preference"],"muted")
        self.assertNotIn("preference",self.contact(bob,dan))
        self.assertNotIn("preference",self.contact(cam,bob))
        msg=bob.post(self.ids["Dan"],"Muted cross-team note.",operation="muted-note")
        self.assertIn("Muted cross-team note.",[e["text"] for e in dan.events(after=0)["events"]])
        muted=next(e for e in dan.inbox()["result"]["messages"] if e["body"]=="Muted cross-team note.")
        self.assertFalse(muted["can_reply"])
        dan.acknowledge(muted["id"],source=muted["source"])
        bob.post(self.ids["Dan"],"Quiet question.",operation="quiet-question",needs_reply=True)
        quiet=next(e for e in dan.inbox()["result"]["messages"] if e["body"]=="Quiet question.")
        self.assertTrue(quiet["can_reply"] and quiet["manual_only"])
        dan.reply(quiet["id"],"Deliberate quiet reply.",source=quiet["source"])
        self.assertIn("Deliberate quiet reply.",[e["text"] for e in bob.events(after=0)["events"]])
        self.assertNotIn("Muted cross-team note.",[e["text"] for e in cam.events(after=0)["events"]])
        room=self.create(bob)
        with self.assertRaises(ValueError):
            self.invite(room,bob,dan,"cross-team-invite")
        from tests.independent_fixtures import place
        offer=self.lead.work.placements()
        ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        self.lead.work.place(offer,dict(partial=True,placements=[place(ids["Dan"],ids["Ada"],"engineering",role="Writer")]),operation="same-team-for-room")
        self.join(room,bob,dan)
        request=dan.post(self.ids["Bob"],"Can you confirm this?",operation="block-request",needs_reply=True)["result"]["event"]
        requested=next(m for m in bob.inbox()["result"]["messages"] if m["id"]==request)
        dan.chat.preference(self.contact(dan,bob),"blocked",operation="block")
        with self.assertRaises(ValueError):
            bob.reply(request,"Blocked requested reply.",source=requested["source"])
        self.assertEqual(bob.post(self.ids["Dan"],"Muted cross-team note.",operation="muted-note"),msg)
        with self.assertRaises(ValueError):
            bob.post(self.ids["Dan"],"Blocked direct note.",operation="blocked-note")
        bob.chat.post(bob.chat.get(room),"Group remains independent.",operation="group-after-block")
        self.assertIn("Group remains independent.",self.texts(dan))
        self.assertIn("Muted cross-team note.",[e["text"] for e in dan.events(after=0)["events"]])
        self.assertNotIn("Blocked direct note.",[e["text"] for e in dan.events(after=0)["events"]])
        self.team.share(False)
        current=self.contact(dan,bob)
        self.assertEqual(current["preference"],"blocked")
        dan.chat.preference(current,"normal",operation="unblock-paused")
        bob.post(self.ids["Dan"],"Allowed while paused.",operation="unblocked-note")
        self.assertIn("Allowed while paused.",[e["text"] for e in dan.events(after=0)["events"]])

    def test_muted_requests_do_not_fill_the_actionable_inbox(self):
        from tests.independent_fixtures import place
        peers=[self.ada,self.bob,self.cam]
        for name in ("Eve","Fay","Gus"):
            with self.team.db() as db:
                invitation=org_arrivals.invite(db,self.team.now,batch=self.team.batch)
            peer=sdk.Client.create(self.team.root/name,self.team.exchange)
            peer.join(invitation,dict(test_peer_placement.PROFILE,name=name))
            peers.append(peer)
        offer=self.lead.work.placements()
        manager=next(a["application"] for a in offer["packet"]["applications"] if a["name"]=="Ada" and a["current"])
        self.lead.work.place(offer,dict(partial=True,placements=[place(a["application"],manager,"engineering",role="Colleague")
            for a in offer["packet"]["applications"] if not a["current"]]),operation="more-colleagues")
        for i,peer in enumerate(peers):
            self.dan.chat.preference(self.contact(self.dan,peer),"muted",operation=f"mute-{i}")
            for j in range(2):
                peer.post(self.ids["Dan"],f"Quiet question {i}-{j}.",needs_reply=True,operation=f"quiet-{j}")
        self.lead.post(self.ids["Dan"],"Ordinary question after quiet mail.",needs_reply=True,operation="ordinary")
        inbox=self.dan.inbox()["result"]["messages"]
        self.assertEqual(len(inbox),12)
        self.assertEqual(inbox[0]["body"],"Ordinary question after quiet mail.")
        self.assertTrue(all(m.get("manual_only") for m in inbox[1:]))
        quiet=inbox[-1]
        self.dan.reply(quiet["id"],"Manual choice.",source=quiet["source"])

    def test_colleague_block_follows_signer_not_old_seat_or_display_name(self):
        from tests.independent_fixtures import place
        bob,dan=self.bob,self.dan
        old=self.ids["Bob"]
        dan.chat.preference(self.contact(dan,bob),"blocked",operation="block-original")
        dan.post(old,"A question from the recipient.",operation="question",needs_reply=True)
        question=next(m for m in bob.inbox()["result"]["messages"] if m["body"]=="A question from the recipient.")
        self.assertFalse(question["can_reply"])
        with self.assertRaises(ValueError):
            bob.reply(question["id"],"Blocked reply.",source=question["source"])
        bob.leave()
        self.assertEqual(bob.status()["state"],"left")
        self.assertNotIn(old,{c["id"] for c in dan.chat.contacts()["items"]})
        self.assertNotIn(old,{c["id"] for c in dan.inbox()["result"]["contacts"]})
        with self.team.db() as db:
            invitation=org_arrivals.invite(db,self.team.now,batch=self.team.batch)
        bob.join(invitation,dict(test_peer_placement.PROFILE,name="Bob"))
        offer=self.lead.work.placements()
        candidate=next(a["application"] for a in offer["packet"]["applications"] if not a["current"])
        manager=next(a["application"] for a in offer["packet"]["applications"] if a["name"]=="Ada" and a["current"])
        self.lead.work.place(offer,dict(partial=True,placements=[place(candidate,manager,"engineering",role="Return")]),operation="rejoin")
        new=bob.status()["member"]
        self.assertNotEqual(new,old)
        self.assertEqual(self.contact(dan,bob)["preference"],"blocked")
        inbox={c["id"]:c for c in dan.inbox()["result"]["contacts"]}
        self.assertIn(new,inbox)
        self.assertNotIn(old,inbox)
        self.assertNotIn("preference",inbox[new])
        with self.assertRaises(ValueError):
            bob.post(self.ids["Dan"],"Same signer still blocked.",operation="rejoined-message")
        self.assertNotIn("A question from the recipient.",[m["text"] for m in bob.events(after=0)["events"]])
        current=dan.post(new,"New question, same blocked identity.",operation="rejoined-question",needs_reply=True)["result"]["event"]
        question=next(m for m in bob.inbox()["result"]["messages"] if m["id"]==current)
        self.assertFalse(question["can_reply"])
        with self.team.db() as db:
            invitation=org_arrivals.invite(db,self.team.now,batch=self.team.batch)
        stranger=sdk.Client.create(self.team.root/"stranger",self.team.exchange)
        stranger.join(invitation,dict(test_peer_placement.PROFILE,name="Bob"))
        offer=self.lead.work.placements()
        candidate=next(a["application"] for a in offer["packet"]["applications"] if not a["current"])
        manager=next(a["application"] for a in offer["packet"]["applications"] if a["name"]=="Ada" and a["current"])
        self.lead.work.place(offer,dict(partial=True,placements=[place(candidate,manager,"engineering",role="Different signer")]),operation="new-signer")
        self.assertNotIn("preference",self.contact(dan,stranger))
        current=dan.post(stranger.status()["member"],"Question to a different identity.",operation="new-signer-question",needs_reply=True)["result"]["event"]
        question=next(m for m in stranger.inbox()["result"]["messages"] if m["id"]==current)
        self.assertTrue(question["can_reply"])
        stranger.post(self.ids["Dan"],"Different signer welcome.",operation="new-signer")
        self.assertIn("Different signer welcome.",[m["text"] for m in dan.events(after=0)["events"]])

    def test_colleague_cannot_send_to_archived_reader_or_nonplaced_identity(self):
        for kind,name in (("reader","Dan"),("nonplaced","Bob")):
            target=self.ids[name]
            with self.team.db() as db:
                if kind=="reader":
                    db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(target,))
                else:
                    db.execute("UPDATE org_arrivals SET state='left' WHERE member=%s",(target,))
            self.assertNotIn(target,{c["id"] for c in self.ada.chat.contacts()["items"]})
            with self.assertRaises(ValueError):
                self.ada.post(target,"No access.",operation="deny-"+kind)

    def texts(self,c):
        return [e["text"] for e in c.events(after=0)["events"] if e["kind"]=="group"]

    def typed(self,c):
        return [e for p in c.event_pages(limit=20) for e in p["events"] if e["kind"]=="coordination"]

    def restart_workspace(self):
        # File-backed SQLite already reopens for each operation.
        pass

    def owner_group(self,room,action):
        from studio import org_groups
        with self.team.db() as db:
            status=org_groups.groups(db,self.team.now,[room])[room]["status"]
            return org_groups.owner(db,self.team.now,dict(action=action,group_id=room,checkpoint=status["checkpoint"]))

    def attachment(self, actor="Ada"):
        return dict(title="Release checklist",text="Pick the next item.",data={"status":"ready","items":["Alpha","Beta"]},
                    receiver=self.ids[actor],expires=self.team.now+3600,
                    actions=[dict(id="choose",label="Choose next",inputSchema=dict(type="object",
                        properties={"note":dict(type="string",title="Note",maxLength=100),
                                    "count":dict(type="integer",enum=[0,1],title="Count")},
                        required=["note","count"],additionalProperties=False))])

    def callbacks(self,client):
        return [e for e in self.typed(client) if e["coordination"]["type"]=="card.response"]

    def test_exact_signed_group_history_seeks_current_stay(self):
        from contextlib import contextmanager
        from studio import org_agent_history as history
        room=self.create()
        self.join(room,self.ada,self.cam,"current-history-cam")
        root=self.ada.chat.post(self.ada.chat.get(room),"Before admission.",operation="history-root")["event_id"]
        self.join(room,self.ada,self.bob,"current-history-bob")
        initial=self.ada.chat.post(self.ada.chat.get(room),"Initial stay.",operation="history-initial")["event_id"]
        read=lambda **kw:self.bob.history(group=str(room),**kw)
        def measure(read):
            work=[]
            database=store.database
            @contextmanager
            def count(path,write=False,**options):
                with database(path,write=write,**options) as db, measured(db,work=work):
                    yield db
            with patch.object(store,"database",count):
                page=read()
            return page,sum(work)
        small,small_work=measure(lambda:read(query="No matching phrase."))
        self.assertEqual(small,dict(items=[],before=0))
        self.assertEqual([r["id"] for r in read()["items"]],[initial])
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="history-exit")
        with self.team.db() as db:
            sample=dict(db.execute("SELECT * FROM org_events WHERE id=%s",(root,)).fetchone())
            base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            db.executemany("INSERT INTO org_events("+",".join(sample)+") VALUES("+",".join("%("+k+")s" for k in sample)+")",
                           (dict(sample,id=base+i+1) for i in range(12000)))
            advance_identity(db,"org_events")
            db.executemany("INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(%s,%s,0)",
                           ((base+i+1,"group:"+str(room)) for i in range(12000)))
            # Use the populated archive's statistics regardless of autoanalyze timing.
            db.execute("ANALYZE org_chat_log, org_events, org_discussion_posts")
        self.join(room,self.ada,self.bob,"current-history-bob-again")
        view=self.ada.chat.get(room)
        with self.team.db() as db:
            self.assertGreaterEqual(db.execute("SELECT joined_after FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                (room,self.ids["Bob"])).fetchone()[0],base+12000)
            child=org_chat.post(db,self.team.now,dict(group_id=room,revision=view["revision"],
                body="New child of hidden branch.",reply_to=root),actor="owner",answer=True)["event_id"]
        current=[self.ada.chat.post(self.ada.chat.get(room),f"Current root {i}.",operation=f"history-current-{i}")["event_id"]
                 for i in range(7)]
        miss,large_work=measure(lambda:read(query="No matching phrase."))
        self.assertEqual(miss,small)
        self.assertLessEqual(large_work,small_work+500,f"exact current-stay history work: {small_work} -> {large_work}")
        full=read()
        self.assertEqual([r["id"] for r in full["items"]],current[::-1])
        self.assertEqual(self.bob.history(group="Release discussion"),full)
        first=read(limit=3);second=read(limit=3,before=first["before"]);third,last_work=measure(lambda:read(limit=3,before=second["before"]))
        self.assertEqual(first["items"]+second["items"]+third["items"],full["items"])
        self.assertEqual(third["before"],0)
        self.assertLessEqual(last_work,small_work+500)
        self.assertEqual([r["id"] for r in self.cam.history(group=str(room),query="New child")["items"]],[child])
        self.assertEqual(self.dan.history(group=str(room)),dict(items=[],before=0))
        with self.team.db() as db:
            db.execute("DROP INDEX org_active_role")
            before_schema=schema(db)
            self.assertEqual(history.page(db,self.team.now,self.ids["Bob"],"",group=str(room),wire=True),full)
            self.assertEqual(schema(db),before_schema)
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="history-exit-again")
        self.assertEqual(read(),dict(items=[],before=0))
        self.join(room,self.ada,self.bob,"current-history-bob-third")
        newest=self.ada.chat.post(self.ada.chat.get(room),"Third stay.",operation="history-third")["event_id"]
        self.assertEqual([r["id"] for r in read()["items"]],[newest])

    def test_amendment_cannot_reveal_prejoin_message_or_replace_another_author(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        view=self.ada.chat.get(room)
        first=self.ada.chat.post(view,"Prior conversation.",operation="first")["event_id"]
        self.assertRaises(ValueError,self.bob.chat.post,self.bob.chat.get(room),"Wrong author.",
                          operation="wrong",supersedes=first)
        second=self.ada.chat.post(view,"Revised conversation.",operation="second",supersedes=first)["event_id"]
        raw={e["id"]:e for e in self.bob.events(after=0)["events"]}
        self.assertEqual(raw[first]["superseded_by"],second)
        self.assertEqual(raw[second]["supersedes"],first)
        self.join(room,self.ada,self.cam,"cam")
        new=self.ada.chat.get(room)
        self.assertRaises(ValueError,self.ada.chat.post,new,"Wrong interval.",operation="invalid",supersedes=second)
        self.assertNotIn(first,{e["id"] for e in self.cam.events(after=0)["events"]})
        self.assertNotIn(second,{e["id"] for e in self.cam.events(after=0)["events"]})

    def test_signed_channel_post_scopes_current_room_not_roster(self):
        from studio import org_peer_access
        f=self
        room=f.create()
        # Dan starts as a cross-team colleague; use the same signed current
        # partial placement as the existing lawful multi-member history test.
        from tests.independent_fixtures import place
        offer=f.lead.work.placements()
        ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        f.lead.work.place(offer,dict(partial=True,placements=[place(ids["Dan"],ids["Ada"],"engineering",role="Writer")]),
                          operation="post-scope-same-team")
        f.join(room,f.ada,f.bob,"post-scope-bob")
        f.join(room,f.ada,f.cam,"post-scope-cam")
        f.join(room,f.ada,f.dan,"post-scope-dan")
        f.invite(room,f.ada,f.lead,"post-scope-pending-lead")
        view=f.ada.chat.get(room)
        self.assertEqual({r["id"] for r in view["members"]},{f.ids[k] for k in ("Ada","Bob","Cam","Dan")})
        self.assertTrue(view["admin"])
        root=f.ada.chat.post(view,"Current source for everyone.",operation="post-scope-root")["event_id"]
        original_projection=org_peer_access._roster_projection
        projected={}
        def measure(label,send):
            whole=[];selected=[]
            def projection(db,actors=None):
                result=original_projection(db,actors)
                (whole if actors is None else selected).append(len(result[0]))
                return result
            with patch.object(org_peer_access,"_roster_projection",side_effect=projection):
                result=send()
            # Card validation has its own existing read scope; the post must
            # not independently reload the directory in any of these paths.
            self.assertLessEqual(len(whole),1 if label.endswith("-card") else 0)
            projected[label]=sum(selected)
            return result
        def sample(label):
            current=f.ada.chat.get(room)
            self.assertEqual({k:current[k] for k in ('audience','revision','members','people','admin')},
                             {k:view[k] for k in ('audience','revision','members','people','admin')})
            with f.team.db() as db:
                floor=db.execute('SELECT coalesce(max(id),0) FROM org_events').fetchone()[0]
            normal=measure(label+"-ordinary",lambda:f.ada.chat.post(current,"Ordinary update "+label+".",operation="ordinary-"+label))
            mention=measure(label+"-mention",lambda:f.ada.chat.post(current,"Please check this "+label+".",operation="mention-"+label,
                           mentions=[f.ids["Bob"],f.ids["Cam"]],reply_to=root))
            corrected=measure(label+"-correction",lambda:f.ada.chat.post(current,"Corrected update "+label+".",
                               operation="correction-"+label,supersedes=normal["event_id"]))
            body=f.attachment()
            card=measure(label+"-card",lambda:f.ada.chat.interactive(current,body,operation="card-"+label))
            raw=b"Current synthetic document "+label.encode()
            key=f.ada.files.upload("Guide.txt","text/plain",raw)
            document=measure(label+"-file",lambda:f.ada.chat.post(current,"Shared guide "+label+".",
                              operation="file-"+label,files=[key]))
            sent=[normal,mention,corrected,card,document]
            for operation,result in zip(("ordinary","mention","correction","card","file"),sent):
                self.assertEqual(f.ada.chat.receipt(operation+"-"+label),result)
            self.assertEqual(f.ada.chat.post(current,"Ordinary update "+label+".",operation="ordinary-"+label),normal)
            self.assertEqual(f.ada.chat.interactive(current,body,operation="card-"+label),card)
            self.assertEqual(f.ada.chat.post(current,"Shared guide "+label+".",operation="file-"+label,files=[key]),document)
            for client in (f.bob,f.cam,f.dan):
                stream={e["id"]:e for e in client.events(after=floor)["events"]}
                self.assertEqual(stream[normal["event_id"]]["superseded_by"],corrected["event_id"])
                self.assertEqual(stream[corrected["event_id"]]["supersedes"],normal["event_id"])
                self.assertEqual(stream[mention["event_id"]]["reply_to"],root)
                self.assertEqual(client.chat.card(card["event_id"])["data"],body["data"])
                descriptor,=client.files.list(document["event_id"])
                self.assertEqual(client.files.download(document["event_id"],descriptor),raw)
            for client in (f.bob,f.cam):
                self.assertTrue(any(e.get("coordination",{}).get("facts")==dict(message=mention["event_id"]) for e in client.events(after=floor)["events"]))
            self.assertFalse(any(e.get("coordination",{}).get("facts")==dict(message=mention["event_id"]) for e in f.dan.events(after=floor)["events"]))
            self.assertRaises(ValueError,f.lead.chat.get,room)
            self.assertRaises(ValueError,f.lead.files.list,document["event_id"])
            self.assertRaises(ValueError,f.lead.chat.card,card["event_id"])
            return {"audience":current["audience"],"members":current["members"],"responders":mention.get("responders",[]),
                    "shapes":[set(r) for r in sent]},document,card
        sparse,_,_=sample("sparse")
        self._group_history_add_roster(1,1000)
        medium,_,_=sample("medium")
        self._group_history_add_roster(1001,4096)
        dense,latest,card=sample("dense")
        self.assertEqual(medium,sparse)
        self.assertEqual(dense,sparse)
        for mode in ('ordinary','mention','correction','card','file'):
            self.assertGreater(projected['sparse-'+mode],0)
            self.assertEqual(projected['medium-'+mode],projected['sparse-'+mode])
            self.assertEqual(projected['dense-'+mode],projected['sparse-'+mode])
        def counts():
            with f.team.db() as db:
                return tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0] for table in
                    ("org_events","org_arrival_receipts","org_coord_events","org_coord_audience"))
        before=counts()
        self.assertRaises(ValueError,f.ada.chat.post,view,"Invalid mention.",operation="invalid-mention",mentions=[f.ids["lead"]])
        self.assertEqual(counts(),before)
        with f.team.db() as db:
            db.execute("UPDATE org_members SET role='Changed current channel member' WHERE id=%s",(f.ids["Cam"],))
        self.assertRaises(ValueError,f.ada.chat.post,view,"Stale audience.",operation="stale-audience")
        current=f.ada.chat.get(room)
        self.assertNotEqual(current["audience"],view["audience"])
        f.ada.chat.remove(current,f.ids["Dan"],operation="post-scope-remove")
        self.assertRaises(ValueError,f.dan.files.list,latest["event_id"])
        self.assertRaises(ValueError,f.dan.chat.card,card["event_id"])
        self.assertRaises(ValueError,f.dan.chat.post,view,"Removed sender.",operation="removed-sender")
        f.team.share(False)
        paused=f.ada.chat.get(room)
        self.assertNotEqual(paused["audience"],current["audience"])
        self.assertRaises(ValueError,f.ada.chat.post,current,"Old grant.",operation="old-grant")
        post=f.ada.chat.post(paused,"Current colleague conversation while paused.",operation="paused-post")
        self.assertEqual(f.ada.chat.receipt("paused-post"),post)

    def test_signed_channel_get_ignores_unrelated_active_placements(self):
        from studio import org_agent_chat, org_peer_access
        from tests.native_pg_metrics import measure_reads
        room=self.create()
        self.join(room,self.ada,self.bob)
        current=self.invite(room,self.ada,self.lead,"get-scale-live")["invitation"]
        stale=self.invite(room,self.ada,self.cam,"get-scale-stale")["invitation"]
        hidden=self.create(self.cam)
        with self.team.db() as db:
            db.execute("UPDATE org_members SET role='Changed invitation role' WHERE id=%s",(self.ids["Cam"],))

        def read(who, invitations, *, admin):
            agent=self.clients[who]
            actor=self.ids[who]
            with store.database(self.team.path) as db:
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(actor,)).fetchone()
                data=dict(action="get",group_id=room)
                scope=org_peer_access.Scope(db,self.team.now,actor,read_only=True)
                expected=org_agent_chat._read(db,self.team.now,applicant,scope,data)
                with measure_reads() as work:
                    page=org_agent_chat.exchange(db,self.team.now,applicant,data)
                self.assertEqual(page,expected)
            self.assertEqual(agent.chat.get(room),page)
            self.assertEqual(page["admin"],admin)
            self.assertEqual([r["id"] for r in page.get("invitations",[])],invitations)
            self.assertNotIn(stale,{r["id"] for r in page.get("invitations",[])})
            self.assertEqual({r["id"] for r in page["members"]},{self.ids["Ada"],self.ids["Bob"]})
            self.assertRaises(ValueError,agent.chat.get,hidden)
            return page,work.blocks

        original,small=read("Ada",[current],admin=True)
        participant,small_member=read("Bob",[],admin=False)
        with self.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'get-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(1,4096) i""")
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,
                    identity,public_key)
                SELECT %s,'placed','get-scale-'||i,'get-scale-'||i,'old',1,
                    'get-scale-'||i,'key-'||i FROM generate_series(1,4096) i""",(self.team.batch,))
            db.execute("ANALYZE org_members,org_arrivals")
        large,blocks=read("Ada",[current],admin=True)
        self.assertEqual(large,original)
        self.assertLess(blocks,2*small)
        member,blocks=read("Bob",[],admin=False)
        self.assertEqual(member,participant)
        self.assertLess(blocks,2*small_member)
        self.team.share(False)
        paused,blocks=read("Ada",[],admin=False)
        self.assertNotEqual(paused["audience"],original["audience"])
        self.assertLess(blocks,2*small)
        self.team.share(True)
        resumed,blocks=read("Ada",[],admin=True)
        self.assertNotEqual(resumed["audience"],paused["audience"])
        self.assertLess(blocks,2*small)
        with self.team.db() as db:
            db.execute("UPDATE org_members SET role='Changed member role' WHERE id=%s",(self.ids["Bob"],))
        changed,blocks=read("Ada",[],admin=True)
        self.assertNotEqual(changed["audience"],resumed["audience"])
        self.assertLess(blocks,2*small)

    def test_signed_channel_list_ignores_unrelated_active_placements(self):
        from studio import org_agent_chat, org_peer_access
        from tests.native_pg_metrics import measure_reads
        own=self.create()
        self.join(own,self.ada,self.bob)
        foreign=self.create(self.lead)
        self.join(foreign,self.lead,self.ada,"list-active-foreign")
        hidden=self.create(self.cam)
        actor=self.ids["Ada"]

        def read(*, enabled, before=0):
            with store.database(self.team.path) as db:
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                     (actor,)).fetchone()
                data=dict(action="list",before=before)
                # The full-scope projection is the original authority and
                # response oracle, not the path whose scale is measured.
                scope=org_peer_access.Scope(db,self.team.now,actor,read_only=True)
                expected=org_agent_chat._read(db,self.team.now,applicant,scope,data)
                with measure_reads() as work:
                    page=org_agent_chat.exchange(db,self.team.now,applicant,data)
                self.assertEqual(page,expected)
            self.assertEqual(self.ada.chat.list(before=before),page)
            self.assertEqual([r["group_id"] for r in page["items"]],
                             [own] if before else [foreign,own])
            self.assertEqual({r["group_id"] for r in page["items"] if r["admin"]},
                             {own} if enabled else set())
            self.assertNotIn(hidden,{r["group_id"] for r in page["items"]})
            return work.blocks

        baseline=read(enabled=True)
        with self.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'list-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(1,4096) i""")
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,
                    identity,public_key)
                SELECT %s,'placed','list-scale-'||i,'list-scale-'||i,'old',1,
                       'list-scale-'||i,'key-'||i FROM generate_series(1,4096) i""",
                (self.team.batch,))
            db.execute("ANALYZE org_members,org_arrivals")
        # Current list work must remain proportional to the same two rooms
        # and caller lineage, not the number of unrelated placed members.
        self.assertLess(read(enabled=True),2*baseline)
        self.assertLess(read(enabled=True,before=foreign),2*baseline)
        self.team.share(False)
        self.assertLess(read(enabled=False),2*baseline)
        self.team.share(True)
        self.assertLess(read(enabled=True),2*baseline)

    def test_signed_channel_list_batches_only_current_creator_stays(self):
        from studio import org_agent_chat, org_peer_access
        rooms=[self.ada.chat.create(f"Current list room {i}",operation=f"list-admin-{i}")["group_id"]
               for i in range(22)]
        foreign=self.lead.chat.create("Other creator",operation="list-admin-other")["group_id"]
        self.join(foreign,self.lead,self.ada,"list-admin-member")
        actor=self.ids["Ada"]
        with self.team.db() as db:
            classic=org_chat.change(db,self.team.now,dict(action="create_group",title="Owner channel",
                                        members=[actor]))["group_id"]
        visible=sorted(rooms+[foreign,classic],reverse=True)
        def expected(before=0):
            ids=[r for r in visible if not before or r<before]
            return dict(items=[{k:v[k] for k in ("group_id","title","revision","owner_visible","admin")}
                        for v in (self.ada.chat.get(r) for r in ids[:20])],
                        before=ids[19] if len(ids)>20 else 0)
        def scoped(before=0):
            with store.database(self.team.path) as db:
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                                     (actor,)).fetchone()
                scope=org_peer_access.Scope(db,self.team.now,actor,read_only=True)
                sql=[]
                with measured(db,sql=sql):
                    result=org_agent_chat._read(db,self.team.now,applicant,scope,dict(action="list",before=before))
                native=[q for q in sql if "FROM org_agent_channels" in q]
                self.assertEqual(len(native),1)
                self.assertIn("room=ANY",native[0])
                markers=[q for q in sql if "FROM org_chat_changes c" in q]
                self.assertLessEqual(len(markers),1)
                return result
        for enabled in (True,False,True):
            self.team.share(enabled)
            first=expected()
            with patch.object(org_agent_chat,"_admin",wraps=org_agent_chat._admin) as scalar:
                self.assertEqual(self.ada.chat.list(),first)
                scalar.assert_not_called()
            self.assertEqual(scoped(),first)
            last=expected(first["before"])
            self.assertEqual(self.ada.chat.list(before=first["before"]),last)
            self.assertEqual(scoped(first["before"]),last)
            self.assertEqual([i["group_id"] for p in (first,last) for i in p["items"]],visible)
            self.assertEqual({i["group_id"] for p in (first,last) for i in p["items"] if i["admin"]},
                             set(rooms) if enabled else set())

    def test_current_channel_reads_do_not_load_unrelated_closed_archive(self):
        from studio import org_chat_cleanup
        room=self.create()
        self.join(room,self.ada,self.bob)
        view=self.ada.chat.get(room)
        for i in range(8):
            self.ada.chat.post(view,f"Please check item {i}.",operation=f"archive-scope-{i}",
                               mentions=[self.ids["Bob"]])
        # Capture actual signed replies before unrelated deletion history.
        expected=self.bob.chat.get(room)
        expected_list=self.bob.chat.list()
        expected_replay=self.bob.events(after=0,limit=20)
        old=self.ada.chat.create("Former empty channel",operation="archive-scope-old")["group_id"]
        with self.team.db() as db:
            org_chat_cleanup._trash(db,self.team.now,"history",[old],[])
            start=db.execute("SELECT max(id) FROM org_chat_groups").fetchone()[0]
            count=12000
            db.executemany("INSERT INTO org_chat_groups(id,title,creator,created_at,revision) VALUES(%s,'Old archive','owner',%s,2)",
                ((start+i+1,self.team.now-100) for i in range(count)))
            db.executemany("INSERT INTO org_closed_chats VALUES(%s,'history')",
                ((start+i+1,) for i in range(count)))
            # Even an inconsistent remaining membership cannot resurrect a
            # deleted room. The exact closed check must win over that edge.
            db.execute("INSERT INTO org_chat_members VALUES(%s,%s,0,0)",(old,self.ids["Bob"]))
        # Measure the actual signed reads, including retries through another
        # connection. A full scan of the unrelated archive is never necessary.
        from tests.native_pg_metrics import measure_reads
        with measure_reads() as reads:
            self.assertEqual(self.bob.chat.get(room),expected)
            self.assertEqual(self.bob.chat.list(),expected_list)
            self.assertEqual(self.bob.events(after=0,limit=20),expected_replay)
            with self.assertRaises((ValueError,PermissionError)):
                self.bob.chat.get(old)
        def archive_rows(plan):
            here=0
            if plan.get("Relation Name")=="org_closed_chats":
                here=plan["Actual Loops"]*(plan["Actual Rows"]+plan.get("Rows Removed by Filter",0))
            return here+sum(map(archive_rows,plan.get("Plans",[])))
        work=sum(map(archive_rows,reads.plans))
        self.assertGreater(work,0)
        self.assertLess(work,100)
        with self.team.db() as db:
            self.assertTrue(org_chat_cleanup.closed(db,old))
            self.assertFalse(org_chat_cleanup.closed(db,room))
            self.assertEqual(db.execute("SELECT count(*) FROM org_closed_chats").fetchone()[0],count+1)

    def test_explicit_attention_is_private_to_exact_recipient_stay_and_retry_safe(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        view=self.ada.chat.get(room)
        def mentions(client):
            return [e for e in self.typed(client) if e["coordination"]["type"]=="channel.mention"]
        # Plain words never dispatch an addressed request or hint.
        self.ada.chat.post(view,"@Bob Plain context",operation="plain")
        self.assertFalse(mentions(self.bob))
        for invalid in ([self.ids["Dan"]],[self.ids["Ada"]],
                        [self.ids["Bob"],self.ids["Bob"]],"Bob",[]):
            with self.assertRaises(ValueError):
                self.ada.chat.post(view,"Check",operation="invalid",mentions=invalid)
        def lost(packet):
            self.team.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(self.ada.path,lost).chat.post(view,"Check the current build.",
                         operation="mention",mentions=[self.ids["Bob"]])
        receipt=self.ada.chat.receipt("mention")
        self.assertEqual(self.ada.chat.post(view,"Check the current build.",operation="mention",
                         mentions=[self.ids["Bob"]]),receipt)
        self.assertRaises(ValueError,self.ada.chat.post,view,"Check the current build.",operation="mention",
                          mentions=[self.ids["Cam"]])
        hint,=mentions(self.bob)
        self.assertEqual(hint["coordination"]["facts"],dict(message=receipt["event_id"]))
        self.assertNotIn("current build",str(hint))
        for client in (self.ada,self.cam,self.dan):
            self.assertFalse(mentions(client))
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
        addressed,=self.bob.inbox()["result"]["messages"]
        self.assertEqual(addressed["id"],receipt["event_id"])
        self.assertTrue(addressed["can_acknowledge"])
        self.assertEqual(self.cam.inbox()["result"]["messages"],[])
        self.assertIn("Check the current build.",self.texts(self.cam))
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave")
        self.join(room,self.ada,self.bob,"back")
        self.assertFalse(mentions(self.bob))
        self.assertNotIn("Check the current build.",self.texts(self.bob))

    def test_single_room_status_only_revalidates_its_direct_and_return_routes(self):
        from studio import org_groups,org_replies
        room=self.create()
        self.join(room,self.ada,self.bob)
        other=self.ada.chat.create("Other discussion",operation="other-room")["group_id"]
        self.join(other,self.ada,self.bob,"other-bob")
        self.join(other,self.ada,self.cam,"other-cam")
        root=self.ada.chat.post(self.ada.chat.get(room),"Root request.",operation="root-request",
                                mentions=[self.ids["Bob"]])["event_id"]
        now=self.team.now
        revision=self.ada.chat.get(other)["revision"]
        with self.team.db() as db:
            # Actual existing route author and original question bind the
            # nested check back to the selected room despite another room's
            # current audience. Most synthetic pending routes are unrelated.
            child=org_chat.post(db,now,dict(group_id=other,revision=revision,
                body="Nested check.",mentions=[self.ids["Cam"]]),actor=self.ids["Bob"],
                question=dict(event=root))["event_id"]
            db.executemany("""INSERT INTO org_events(member_id,kind,title,body,created_at)
                VALUES('owner','group','Synthetic unrelated',%s,%s)""",((f"Unrelated request {i}",now) for i in range(300)))
            db.execute("""INSERT INTO org_chat_log(event_id,thread) SELECT id,%s FROM org_events
                WHERE kind='group' AND title='Synthetic unrelated'""",(f"group:{other}",))
            db.execute("""INSERT INTO org_chat_routes(event,member,room) SELECT id,%s,%s FROM org_events
                WHERE kind='group' AND title='Synthetic unrelated'""",(self.ids["Cam"],other))
            def compare():
                all_routes=org_replies.pending(db,now,include_waiting=True,group_status=True)
                expected=[r for r in all_routes if room in (r["room"],r["return_room"])]
                from tests.native_pg_metrics import measure_reads
                with measure_reads() as work:
                    actual=org_replies.pending(db,now,include_waiting=True,group_status=True,rooms=[room])
                self.assertEqual([dict(r) for r in actual],[dict(r) for r in expected])
                def cte(plan):
                    if plan.get("Subplan Name")=="CTE open_routes":
                        yield plan["Actual Rows"]
                    for part in plan.get("Plans",[]):
                        yield from cte(part)
                large=[n for plan in work.plans for n in cte(plan)]
                self.assertEqual(large,[2],"Selected room materialized unrelated standalone open routes")
                full=org_groups.groups(db,now)
                with patch.object(org_replies,"authorities",wraps=org_replies.authorities) as ancestry:
                    scoped=org_groups.groups(db,now,[room])
                self.assertEqual(scoped,{room:full[room]})
                ancestry.assert_called_once()
                self.assertEqual(ancestry.call_args.args[1],{root,child})
                return {r["event"] for r in actual}
            self.assertEqual(compare(),{root,child})
            # Exact source correction still excludes the root and its child.
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_chat.post(db,now,dict(group_id=room,revision=revision,body="Revised context.",
                supersedes=root),actor=self.ids["Ada"],passive=True)
            self.assertEqual(compare(),set())

    def test_batched_route_ancestry_matches_independent_recursive_queries(self):
        from studio import org_replies
        now=self.team.now
        with self.team.db() as db:
            # Two recipient routes can share an event but have different
            # ancestors. Include a synthetic cycle to keep termination and
            # root-local deduplication identical to the previous UNION.
            events=[store.event(db,now,self.ids["Ada"],"handoff","Synthetic source",str(i),peer=self.ids["Bob"])
                    for i in range(4)]
            a,b,c,d=events
            org_replies._save(db,a,self.ids["Bob"],None,dict(event=b))
            org_replies._save(db,a,self.ids["Cam"],None,dict(event=c))
            org_replies._save(db,b,self.ids["Bob"],None,dict(event=a))
            org_replies._save(db,c,self.ids["Cam"],None,dict(event=d))
            # More than one bounded batch, repeated roots and roots with no
            # route must not change which exact original IDs are returned.
            keys=[*events,a,*range(10000,10300)]
            expected={key:{r[0] for r in db.execute("""WITH RECURSIVE origins(id) AS (
                VALUES (%s::bigint) UNION SELECT r.question FROM origins o JOIN org_chat_routes r ON r.event=o.id
                WHERE r.question IS NOT NULL) SELECT id FROM origins""",(key,))} for key in keys}
            class Count:
                calls=0
                def table_exists(self,name):
                    return db.table_exists(name)
                def execute(self,sql,args=()):
                    if "WITH RECURSIVE origins" in sql:
                        self.calls+=1
                    return db.execute(sql,args)
            count=Count()
            self.assertEqual(org_replies.authorities(count,keys),expected)
            self.assertEqual(count.calls,2)
            self.assertEqual(expected[a],{a,b,c,d})
            self.assertEqual(expected[c],{c,d})
            self.assertEqual(org_replies.authority(db,a),expected[a])
            self.assertEqual(org_replies.authority(db,d),{d})
            self.assertEqual(org_replies.authorities(db,[]),{})

    def test_native_conversation_and_exact_attention_while_shared_work_paused(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        old=self.ada.chat.get(room)
        self.team.share(False)
        self.assertRaises(ValueError,self.ada.chat.post,old,"Old draft.",operation="old")
        view=self.ada.chat.get(room)
        self.ada.chat.post(view,"Passive context.",operation="plain")
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])
        post=self.ada.chat.post(view,"Check when you have time.",operation="mention",mentions=[self.ids["Bob"]])
        msg,=self.bob.inbox()["result"]["messages"]
        self.assertEqual(msg["id"],post["event_id"])
        self.assertTrue(msg["conversation_only"])
        self.assertTrue(msg["can_acknowledge"])
        self.assertEqual(self.cam.inbox()["result"]["messages"],[])
        hints=[e for e in self.typed(self.bob) if e["coordination"]["type"]=="channel.mention"]
        self.assertEqual(len(hints),1)
        self.assertEqual(hints[0]["coordination"]["facts"],dict(message=msg["id"]))
        # Recipient decides to acknowledge without public answer. No second route.
        self.bob.reply(msg["id"],"",source=msg["source"])
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])
        self.assertRaises(ValueError,self.ada.chat.create,"Forbidden new group",operation="no-group")
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
        self.team.share(True)
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])

    def test_interactive_pages_reuse_only_the_current_transaction_scope(self):
        from studio import org_app_chat as cards, org_peer_access as access, org_agent_history
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        ids={}
        for i in range(14):
            author,client=("Ada",self.ada) if i%2 else ("Cam",self.cam)
            snapshot=client.chat.get(room)
            ids[client.chat.interactive(snapshot,self.attachment(author),operation=f"scope-card-{i}")["event_id"]]=author
        destination=dict(thread=f"group:{room}",root=0)
        data=dict(action="shared",destination=destination)
        def read(actor):
            with store.database(self.team.path) as db:
                view=cards._View(db,self.team.now,None,actor)
                with patch.object(access,"Scope",wraps=access.Scope) as used:
                    page=cards._page(view,data)
                    # Exactly one shared authority view; the signed member
                    # constructor checks its own placement before rendering.
                    self.assertLessEqual(used.call_count,1)
                independent=cards._View(db,self.team.now,None,actor)
                rows=list(cards._rows(db,"c.thread=%s AND c.root=0",(destination["thread"],),"ORDER BY c.event DESC"))
                fresh=[]
                for row in rows:
                    single=independent.card(row,interactive_scope=access.Scope(db,self.team.now,None,owner=True))
                    if single:
                        # The original cutoff is the same exact current
                        # signed placement used by the independent reader.
                        placed=org_agent_history._placement(db,self.team.now,row["actor"])
                        self.assertTrue(cards.signed_visible(db,self.team.now,row["actor"],destination["thread"],[row["event"]],placed))
                        fresh.append(single)
                if actor=="owner":
                    from studio import org_apps
                    from studio.agent_store import digest
                    hub=org_apps.Hub().read()
                    view=cards._View(db,self.team.now,hub,actor)
                    latest=next((row["seq"] for row in cards._rows(db,"TRUE",(),"ORDER BY c.seq DESC")
                                 if view.card(row)),0)
                    self.assertEqual(cards.stamp(db,self.team.now,hub,actor,None),
                                     digest([hub.policy(db,self.team.now,actor),latest]))
                self.assertEqual(page["items"],fresh[:12])
                return page
        owner=read("owner")
        member=read(self.ids["Bob"])
        self.assertEqual(len(owner["items"]),12)
        self.assertEqual([c["event"] for c in member["items"]],[c["event"] for c in owner["items"]])
        self.assertTrue(all(c["can_respond"] for c in member["items"]))
        self.cam.chat.leave(self.cam.chat.get(room),operation="scope-card-leave")
        # A fresh transaction must not reuse a departed author's seat or
        # revive its old source, even though the stored cards are unchanged.
        current=read("owner")
        self.assertEqual({ids[c["event"]] for c in current["items"]},{"Ada"})
        self.join(room,self.ada,self.cam,"scope-card-rejoin")
        self.assertEqual({ids[c["event"]] for c in read("owner")["items"]},{"Ada"})
        self.team.share(False)
        self.assertEqual(read("owner")["items"],[])
        self.team.share(True)
        self.assertEqual(read("owner")["items"],[])

    def test_exact_signed_card_visibility_reads_only_selected_current_names(self):
        from studio import org_agent_history, org_app_chat
        room=self.create()
        self.join(room,self.ada,self.bob)
        key=self.ada.chat.interactive(self.ada.chat.get(room),self.attachment(),
                                      operation="exact-names-card")["event_id"]
        actor=self.ids["Ada"]
        thread="group:"+str(room)
        peer=self.ids["Bob"]
        pair=self.ada.post(peer,"Exact signed colleague note.",operation="exact-names-pair")["result"]["event"]
        with self.team.db() as db:
            names=org_agent_history._names(db)
            self.assertGreater(len(names),3)
            visible=org_app_chat.signed_visible
            samples=((thread,[key],{"owner",actor}), (org_chat.pair(actor,peer),[pair],{"owner",actor,peer}))
            used=[]
            read_names=org_agent_history._names
            def names_read(*args,**kwargs):
                result=read_names(*args,**kwargs)
                used.append(set(result))
                return result
            for selected,ids,_ in samples:
                self.assertTrue(visible(db,self.team.now,actor,selected,ids,names=dict(names),committed=True))
                with patch.object(org_agent_history,"_names",side_effect=names_read):
                    self.assertTrue(visible(db,self.team.now,actor,selected,ids,committed=True))
            self.assertFalse(visible(db,self.team.now,self.ids["Cam"],thread,[key],committed=True))
            self.assertTrue(visible(db,self.team.now,actor,thread,[],committed=True))
            self.assertEqual(used,[want for _,_,want in samples],"bounded exact current names")

    def test_interactive_exact_lost_post_and_private_callback_cold_replay(self):
        from studio import org_app_chat,agent_messages,agent_observation_turn
        body=self.attachment()
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        view=self.ada.chat.get(room)
        def lost(packet):
            self.team.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(self.ada.path,lost).chat.interactive(view,body,operation="card")
        self.restart_workspace()
        receipt=self.ada.chat.receipt("card")
        self.assertEqual(self.ada.chat.interactive(view,body,operation="card"),receipt)
        key=receipt["event_id"]
        replay=next(e for e in self.bob.events(after=0)["events"] if e["id"]==key)
        self.assertEqual(replay["attachment"]["type"],"interactive")
        self.assertNotIn("data",replay)
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])
        card=self.bob.chat.card(key)
        self.assertTrue(card["can_respond"])
        self.assertEqual(card["data"],body["data"])
        self.assertFalse(self.ada.chat.card(key)["can_respond"])
        values=dict(note="This answer is private.",count=0)
        with self.assertRaises(TimeoutError):
            sdk.Client(self.bob.path,lost).chat.respond(card,"choose",values,operation="clicked")
        self.restart_workspace()
        reply=self.bob.chat.respond(card,"choose",values,operation="clicked")
        self.assertEqual(reply,self.bob.chat.receipt("clicked"))
        self.assertRaises(ValueError,self.bob.chat.respond,card,"choose",dict(note="changed",count=0),operation="clicked")
        # An agent cannot use the portal's separate receipt namespace.
        from studio import org_apps
        self.team.service.apps=org_apps.Hub(owner="owner@example.org")
        self.assertRaises((ValueError,PermissionError),self.bob.apps._send,"respond",event=key,
                          stamp=card["stamp"],button="choose",values=values,request_id="same_delivery_id")
        with self.team.db() as db:
            self.assertRaises(PermissionError,org_app_chat.dispatch,db,self.team.now,None,self.ids["Bob"],
                dict(action="respond",event=key,stamp=card["stamp"],button="choose",values=values,
                     request_id="same_delivery_id"))
        event,=self.callbacks(self.ada)
        self.assertEqual(event["coordination"]["facts"],dict(button="choose",values=values))
        self.assertEqual(self.callbacks(self.bob),[])
        self.assertEqual(self.callbacks(self.cam),[])
        self.assertEqual(self.callbacks(self.lead),[])
        with self.ada.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),[event],replay=True)
        self.assertEqual(agent_observation_turn._body(event),dict(id=event["id"],withheld=True))
        with self.team.db() as db:
            owner=org_app_chat._View(db,self.team.now,None,"owner").exact(key)
            self.assertNotIn(values["note"],str(owner))
            self.assertNotIn(values["note"],str(org_chat.history(db,self.team.now,"group:"+str(room))))
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_log WHERE event_id=%s",(event["id"],)).fetchone())
            self.assertFalse(db.table_exists("org_turns"))
        # An already submitted answer isn't unsent by its sender leaving.
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave")
        self.assertEqual(self.callbacks(self.ada),[event])
        self.owner_group(room,"archive_group")
        self.assertEqual(self.callbacks(self.ada),[event])
        self.assertEqual(self.bob.chat.receipt("clicked"),reply)

    def test_interactive_scope_revision_expiry_receiver_departure_and_exact_forms(self):
        from copy import deepcopy
        room=self.create(self.ada)
        self.join(room,self.ada,self.bob,"bob")
        view=self.bob.chat.get(room)
        body=self.attachment("Bob")
        def invalid(change):
            x=deepcopy(body);change(x)
            with self.assertRaises(ValueError):
                self.bob.chat.interactive(view,x,operation="invalid")
        invalid(lambda x:x.update(receiver=self.ids["Ada"]))
        invalid(lambda x:x["actions"][0]["inputSchema"]["properties"].update(password={"type":"string"}))
        invalid(lambda x:x.update(text="Enter your password in the note field."))
        invalid(lambda x:x["actions"][0]["inputSchema"]["properties"]["note"].update({"$ref":"https://example.invalid"}))
        invalid(lambda x:x["actions"].append(x["actions"][0].copy()))
        invalid(lambda x:x.update(expires=self.team.now))
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_log").fetchone())
        key=self.bob.chat.interactive(view,body,operation="good")["event_id"]
        card=self.ada.chat.card(key)
        for values in ({"note":"Hi"},{"note":"Hi","count":True},{"note":"Hi","count":2},
                       {"note":"x"*101,"count":0},{"note":"Hi","count":0,"extra":"yes"}):
            self.assertRaises(ValueError,self.ada.chat.respond,card,"choose",values,operation="invalid")
        self.assertRaises(ValueError,self.ada.chat.respond,card,"bad",dict(note="Hi",count=0),operation="invalid")
        self.assertFalse(self.callbacks(self.bob))
        self.join(room,self.ada,self.cam,"cam")
        self.assertRaises(ValueError,self.cam.chat.card,key)
        self.assertRaises(ValueError,self.ada.chat.respond,card,"choose",dict(note="Hi",count=0),operation="stale")
        live=self.ada.chat.card(key)
        # Restoring the old spelling is not the old signed sender authority.
        with self.team.db() as db:
            actor=self.ids["Cam"]
            role=store.member(db,actor)["role"]
            db.execute("UPDATE org_members SET role='Changed role' WHERE id=%s",(actor,))
            db.execute("UPDATE org_members SET role=%s WHERE id=%s",(role,actor))
        self.assertRaises(ValueError,self.ada.chat.respond,live,"choose",dict(note="Hi",count=0),operation="old-role")
        live=self.ada.chat.card(key)
        self.owner_group(room,"archive_group")
        self.assertRaises(ValueError,self.ada.chat.respond,live,"choose",dict(note="Hi",count=0),operation="closed")
        self.owner_group(room,"restore_group")
        self.assertRaises(ValueError,self.ada.chat.respond,live,"choose",dict(note="Hi",count=0),operation="old")
        live=self.ada.chat.card(key)
        self.ada.chat.respond(live,"choose",dict(note="Hi",count=0),operation="fresh")
        self.assertEqual(len(self.callbacks(self.bob)),1)
        self.team.now=body["expires"]
        self.assertFalse(self.ada.chat.card(key)["can_respond"])
        self.assertRaises(ValueError,self.ada.chat.respond,live,"choose",dict(note="Hi",count=0),operation="expired")
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="remove-bob")
        self.join(room,self.ada,self.bob,"bob-return")
        self.assertRaises(ValueError,self.bob.chat.card,key)
        self.assertEqual(self.callbacks(self.bob),[])

    def test_read_only_card_uses_same_native_authority_and_replay(self):
        room=self.create(self.ada)
        self.join(room,self.ada,self.bob,"bob")
        view=self.ada.chat.get(room)
        body=dict(self.attachment(),actions=[],data={"Open":3,"Done":12})
        receipt=self.ada.chat.interactive(view,body,operation="dashboard")
        self.assertEqual(self.ada.chat.interactive(view,body,operation="dashboard"),receipt)
        card=self.bob.chat.card(receipt["event_id"])
        self.assertEqual(card["data"],body["data"])
        self.assertEqual(card["actions"],[])
        self.assertFalse(card["can_respond"])
        self.assertRaises(ValueError,self.bob.chat.respond,card,"choose",{},operation="invalid")
        self.assertRaises(ValueError,self.cam.chat.card,receipt["event_id"])
        self.assertNotIn(receipt["event_id"],{e["id"] for e in self.cam.events(after=0)["events"]})
        self.assertFalse([e for e in self.ada.events(after=0)["events"]
                          if e.get("coordination",{}).get("type")=="card.response"])
        events=self.bob.events(after=0,limit=20)["events"]
        event,=[e for e in events if e["id"]==receipt["event_id"]]
        self.assertEqual(event["attachment"]["type"],"interactive")

    def test_native_addressed_card_reply_is_atomic_current_and_exact(self):
        from studio import agent_arrival,agent_messages,agent_chat
        from studio.agent_store import digest
        room=self.create(self.ada)
        self.join(room,self.ada,self.bob,"bob")
        event=self.ada.chat.post(self.ada.chat.get(room),"Current build report?",
            operation="card-question",mentions=[self.ids["Bob"]])["event_id"]
        msg,=self.bob.inbox()["result"]["messages"]
        self.assertIn("reply_card",msg)
        card={"title":"Status board","text":"A current report.",
              "data":{"build":{"columns":["Item","Status"],"rows":[["Test","Ready"]]}}}
        payload=dict(event=event,body=agent_chat.INTERACTIVE_BODY,source=msg["source"],attachment=card,reply_card=msg["reply_card"])
        def send(data):
            return agent_arrival.call(self.bob,"deliver",data,self.team.exchange)["result"]
        for invalid in (dict(payload,attachment=dict(card,actions=[])),
                        dict(payload,delivery={"channel":"Meet","reference":"other"}),
                        {k:v for k,v in payload.items() if k!="reply_card"},
                        dict(payload,reply_card="0"*64)):
            with self.assertRaises(ValueError):
                send(invalid)
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(event,)).fetchone())
        self.join(room,self.ada,self.cam,"cam")
        with self.assertRaises(ValueError):
            send(payload)
        current,=self.bob.inbox()["result"]["messages"]
        self.assertNotEqual(current["reply_card"],msg["reply_card"])
        self.assertNotEqual(current["source"],msg["source"])
        payload["source"]=current["source"]
        with self.assertRaises(ValueError):
            send(payload)  # New ordinary source cannot rebase an old card offer.
        payload["reply_card"]=current["reply_card"]
        # External model-independent SDK uses the same addressed delivery.
        from typing import NotRequired,get_type_hints
        self.assertEqual(get_type_hints(sdk.Message,include_extras=True)["reply_card"],NotRequired[str])
        self.assertEqual(get_type_hints(sdk.Event,include_extras=True)["card_content"],NotRequired[sdk.CardContent])
        self.assertEqual(get_type_hints(sdk.Event,include_extras=True)["reply_checksum"],NotRequired[str])
        self.assertRaises(ValueError,self.bob.reply,event,source=current["source"])
        self.assertRaises(ValueError,self.bob.reply,event,"Separate text",source=current["source"],attachment=card,reply_card=current["reply_card"])
        self.assertRaises(ValueError,self.bob.reply,event,source=current["source"],attachment=dict(card,actions=[]),reply_card=current["reply_card"])
        self.assertRaises(ValueError,self.bob.reply,event,source=msg["source"],attachment=card,reply_card=msg["reply_card"])
        result=self.bob.reply(event,source=current["source"],attachment=card,reply_card=current["reply_card"])["result"]
        self.assertEqual(result,self.bob.reply(event,source=current["source"],attachment=card,reply_card=current["reply_card"])["result"])
        self.assertEqual(result,send(payload))
        self.assertEqual(result["observation"]["card_content"],card)
        reply=result["event"]
        shown=self.ada.chat.card(reply)
        self.assertEqual(shown["data"],card["data"])
        self.assertFalse(shown["can_respond"])
        # A participant added after the original question cannot reopen its
        # reply branch, even if the card was posted after they joined.
        self.assertRaises(ValueError,self.cam.chat.card,reply)
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers WHERE message=%s",(event,)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards WHERE event=%s",(reply,)).fetchone()[0],1)
        checksum=digest(payload)
        expected=dict(event=reply,observation=result["observation"])
        for field in ("receipt","delivered"):
            self.assertEqual(agent_arrival.call(self.bob,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],expected)
            self.assertEqual(agent_arrival.call(self.cam,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],{"event":0})
            self.assertEqual(agent_arrival.call(self.bob,"poll",{field:event,"checksum":"0"*64},self.team.exchange)["result"],{"event":0})
        # Only the author can match a replayed pointer to the committed request.
        own,=[r for r in self.bob.events(after=0)["events"] if r["id"]==reply]
        pointer={k:v for k,v in result["observation"].items() if k!="card_content"}
        self.assertEqual(own,dict(pointer,reply_checksum=checksum))
        self.assertNotIn(reply,{r["id"] for r in self.cam.events(after=0)["events"]})
        recipient,=[r for r in self.ada.events(after=0)["events"] if r["id"]==reply]
        self.assertNotIn("card_content",recipient)
        self.assertNotIn("reply_checksum",recipient)

    def test_owner_dm_card_reuses_exact_sdk_and_owner_view_with_no_cross_audience(self):
        from studio import agent_arrival,agent_chat,cloud_briefing,org_apps
        from studio.agent_store import digest
        member=self.ids["Bob"]
        with self.team.db() as db:
            event=store.event(db,self.team.now,"owner","message","Question","Show a current status.",peer=member,notify=True)
        msg,=self.bob.inbox()["result"]["messages"]
        self.assertIn("reply_card",msg)
        card=dict(title="Private status",text="A current report.",data={"ready":True})
        self.team.share(False)
        with self.assertRaises(ValueError):
            self.bob.reply(event,source=msg["source"],attachment=card,reply_card=msg["reply_card"])
        paused,=self.bob.inbox()["result"]["messages"]
        self.assertNotIn("reply_card",paused)
        with self.assertRaises(ValueError):
            self.bob.reply(event,source=paused["source"],attachment=card,reply_card=msg["reply_card"])
        self.team.share(True)
        current,=self.bob.inbox()["result"]["messages"]
        self.assertNotEqual(msg["source"],current["source"])
        self.assertRaises(ValueError,self.bob.reply,event,source=current["source"],attachment=card,
                          reply_card=msg["reply_card"])
        self.assertRaises(ValueError,self.bob.reply,event,source=current["source"],attachment=card)
        result=self.bob.reply(event,source=current["source"],attachment=card,reply_card=current["reply_card"])["result"]
        self.assertEqual(result,self.bob.reply(event,source=current["source"],attachment=card,reply_card=current["reply_card"])["result"])
        reply=result["event"]
        self.assertEqual(result["observation"]["card_content"],card)
        self.assertEqual(self.bob.chat.card(reply)["data"],card["data"])
        self.assertRaises(ValueError,self.ada.chat.card,reply)
        self.assertNotIn(reply,{r["id"] for r in self.ada.events(after=0)["events"]})
        own,=[r for r in self.bob.events(after=0)["events"] if r["id"]==reply]
        payload=dict(event=event,source=current["source"],body=agent_chat.INTERACTIVE_BODY,attachment=card,reply_card=current["reply_card"])
        checksum=digest(payload)
        pointer={k:v for k,v in result["observation"].items() if k!="card_content"}
        self.assertEqual(own,dict(pointer,reply_checksum=checksum))
        for field in ("receipt","delivered"):
            expected=dict(event=reply,observation=result["observation"])
            self.assertEqual(agent_arrival.call(self.bob,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],expected)
            for wrong in (self.ada,self.cam):
                self.assertEqual(agent_arrival.call(wrong,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],{"event":0})
        hub=org_apps.Hub(owner="owner@example.org")
        with self.team.db() as db:
            page,_,_=cloud_briefing.owner_history(db,self.team.now,"dm:"+member,None,apps=hub)
            shown=page["items"][-1]["app_card"]
            self.assertEqual(shown["data"],card["data"])
            self.assertFalse(shown["can_respond"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards WHERE event=%s",(reply,)).fetchone()[0],1)
        self.team.share(False)
        # A known exact committed reply is still acknowledged, but current
        # shared-card revocation does not reopen its raw card content.
        self.assertEqual(agent_arrival.call(self.bob,"poll",dict(receipt=event,checksum=checksum),self.team.exchange)["result"],{"event":reply})
        with self.team.db() as db:
            page,_,_=cloud_briefing.owner_history(db,self.team.now,"dm:"+member,None,apps=hub)
            self.assertNotIn("app_card",page["items"][-1])

    def test_owner_dm_actions_are_private_exact_responses_without_group_or_tool_authority(self):
        from studio import org_app_chat,org_apps,org_coord_events,agent_observation_turn
        member=self.ids["Bob"]
        with self.team.db() as db:
            event=store.event(db,self.team.now,"owner","message","Question","Choose useful options.",peer=member,notify=True)
        msg,=self.bob.inbox()["result"]["messages"]
        card={k:v for k,v in self.attachment("Bob").items() if k in ("title","text","data","actions")}
        result=self.bob.reply(event,source=msg["source"],attachment=card,reply_card=msg["reply_card"])["result"]
        key=result["event"]
        self.assertEqual(result["observation"]["card_content"],card)
        self.assertEqual(self.bob.reply(event,source=msg["source"],attachment=card,reply_card=msg["reply_card"])["result"],result)
        self.assertEqual(agent_observation_turn._body(result["observation"])["card_actions"],card["actions"])
        self.assertFalse(self.bob.chat.card(key)["can_respond"])
        self.assertRaises(ValueError,self.cam.chat.card,key)
        with self.team.db() as db:
            owner=org_app_chat._View(db,self.team.now,None,"owner").exact(key)
            self.assertTrue(owner["can_respond"])
            self.assertEqual(owner["actions"],card["actions"])
            self.assertEqual(owner["destination"],dict(thread="owner:"+member,root=0))
            response=dict(action="respond",event=key,stamp=owner["stamp"],button="choose",
                          values=dict(note="Private answer.",count=0),request_id="private_reply_001")
            for actor in (self.ids["Bob"],self.ids["Cam"],"human-other"):
                self.assertRaises((ValueError,PermissionError),org_app_chat.dispatch,db,self.team.now,None,actor,response)
            self.assertRaises(ValueError,org_app_chat.dispatch,db,self.team.now,None,"owner",dict(response,stamp="forged"))
            self.assertRaises(ValueError,org_app_chat.dispatch,db,self.team.now,None,"owner",dict(response,values=dict(note="Wrong",count=2)))
            self.assertEqual(org_app_chat.dispatch(db,self.team.now,None,"owner",response),dict(event=key,submitted=True))
            self.assertEqual(org_app_chat.dispatch(db,self.team.now,None,"owner",response),dict(event=key,submitted=True))
            self.assertRaises(ValueError,org_app_chat.dispatch,db,self.team.now,None,"owner",dict(response,values=dict(note="changed",count=0)))
            self.assertTrue(org_app_chat._View(db,self.team.now,None,"owner").exact(key)["sent"])
            self.assertNotIn("Private answer.",str(org_chat.history(db,self.team.now,"dm:"+member)))
            self.assertFalse(db.table_exists("org_turns"))
        callback,=self.callbacks(self.bob)
        self.assertEqual(callback["sender"],"owner")
        self.assertEqual(callback["coordination"],dict(type="card.response",object=f"card:{key}",revision=key,
                         facts=dict(button="choose",values=dict(note="Private answer.",count=0)),expires=0))
        self.assertEqual(self.callbacks(self.cam),[])
        self.assertEqual(self.callbacks(self.ada),[])
        self.assertEqual(self.callbacks(self.lead),[])
        with self.team.db() as db:
            self.assertFalse(org_coord_events.owner_visible(db,callback["id"]))
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_log WHERE event_id=%s",(callback["id"],)).fetchone())
            after=owner["expires"]+1
            self.assertFalse(org_app_chat._View(db,after,None,"owner").exact(key)["can_respond"])
            self.assertRaises(ValueError,org_app_chat.dispatch,db,after,None,"owner",dict(response,request_id="private_reply_002"))
            self.assertEqual(org_app_chat.dispatch(db,after,None,"owner",response),dict(event=key,submitted=True))
        self.team.share(False)
        self.assertEqual(self.callbacks(self.bob),[])
        with self.team.db() as db:
            self.assertRaises(ValueError,org_app_chat.dispatch,db,self.team.now,None,"owner",dict(response,request_id="private_reply_003"))
            self.assertEqual(org_app_chat.dispatch(db,self.team.now,None,"owner",response),dict(event=key,submitted=True))

    def test_owner_dm_callback_replay_reuses_current_page_authority(self):
        from studio import org_agent_history,org_app_chat,org_chat_sources
        member=self.ids["Bob"]
        card={k:v for k,v in self.attachment("Bob").items() if k in ("title","text","data","actions")}
        original=[]
        for index in range(2):
            with self.team.db() as db:
                event=store.event(db,self.team.now,"owner","message",f"Question {index}",
                                  f"Choose option {index}.",peer=member,notify=True)
            msg,=self.bob.inbox()["result"]["messages"]
            result=self.bob.reply(event,source=msg["source"],attachment=card,reply_card=msg["reply_card"])["result"]
            original.append((event,result["event"]))
        after=original[-1][1]
        with self.team.db() as db:
            for _,key in original:
                owner=org_app_chat._View(db,self.team.now,None,"owner").exact(key)
                for i in range(5):
                    org_app_chat.dispatch(db,self.team.now,None,"owner",dict(action="respond",event=key,
                        stamp=owner["stamp"],button="choose",values=dict(note=f"Private choice {i}",count=0),
                        request_id=f"private_choice_{key}_{i}"))
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(member,)).fetchone()
            def read():
                return org_agent_history.events(db,self.team.now,applicant,dict(after=after,limit=20))
            first_work=[]
            with measured(db,work=first_work):
                first=read()
            baseline=sum(first_work)
            self.assertEqual([e["coordination"]["object"] for e in first["events"]],
                             [f"card:{key}" for _,key in original for _ in range(5)])
            # Retired placements, position versions and historical reading
            # rows must not be loaded again for each callback in a page.
            count=24000
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(%s,'coordinator','engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"card-archive-{i}",f"Archived member {i}") for i in range(count)))
            db.executemany("""INSERT INTO org_arrivals(batch,reference,invite_hash,expires,state,member)
                VALUES(%s,%s,%s,1,'left',%s)""",((self.team.batch,f"archived-ref-{i}",f"archived-hash-{i}",
                    f"card-archive-{i}") for i in range(count)))
            db.executemany("INSERT INTO org_peer_positions(actor,revision) VALUES(%s,1)",
                           ((f"card-archive-{i}",) for i in range(count)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",
                           ((f"card-archive-{i}",) for i in range(count)))
            archive_work=[]
            with measured(db,work=archive_work):
                second=read()
            work=sum(archive_work)
            self.assertEqual(second,first)
            self.assertLess(work,baseline+count//2+1000,(baseline,work,count))
        self.assertEqual(self.bob.events(after=after)["events"],first["events"])
        self.assertEqual(self.cam.events(after=after)["events"],[])
        # A new replay transaction must see the source change. The unrelated
        # second card remains available and no cached prior scope survives.
        with self.team.db() as db:
            corrected=store.event(db,self.team.now,"owner","message","Correction","Do not choose.",
                                  peer=member,notify=True)
            org_chat_sources.add(db,self.team.now,"owner",corrected,original[0][0])
        current=self.bob.events(after=after)["events"]
        self.assertEqual([e["coordination"]["object"] for e in current if e["kind"]=="coordination"],
                         [f"card:{original[1][1]}"]*5)
        self.team.share(False)
        self.assertFalse([e for e in self.bob.events(after=after)["events"] if e["kind"]=="coordination"])

    def test_owner_card_actions_cannot_expand_group_reply_or_change_recipient(self):
        member=self.ids["Bob"]
        card={k:v for k,v in self.attachment("Bob").items() if k in ("title","text","data","actions")}
        with self.team.db() as db:
            event=store.event(db,self.team.now,"owner","message","Question","Choose useful options.",peer=member,notify=True)
        msg,=self.bob.inbox()["result"]["messages"]
        for extra in (dict(receiver=self.ids["Cam"]),dict(expires=self.team.now+1),dict(actions=[])):
            self.assertRaises(ValueError,self.bob.reply,event,source=msg["source"],attachment=dict(card,**extra),reply_card=msg["reply_card"])
        room=self.create()
        self.join(room,self.ada,self.bob)
        post=self.ada.chat.post(self.ada.chat.get(room),"Reply privately?",operation="group-question",mentions=[member])["event_id"]
        # Ordinary private owner mail receives priority, handle it first.
        self.bob.reply(event,"Acknowledged.",source=msg["source"])
        group=next(m for m in self.bob.inbox()["result"]["messages"] if m["id"]==post)
        self.assertRaises(ValueError,self.bob.reply,post,source=group["source"],attachment=card,reply_card=group["reply_card"])
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(post,)).fetchone())

    def test_owner_card_offer_is_bound_to_exact_original_question(self):
        member=self.ids["Bob"]
        with self.team.db() as db:
            events=[store.event(db,self.team.now,"owner","message","Question",text,peer=member,notify=True)
                    for text in ("Show check one.","Show check two.")]
        messages={m["id"]:m for m in self.bob.inbox()["result"]["messages"]}
        first,second=(messages[event] for event in events)
        self.assertNotEqual(first["reply_card"],second["reply_card"])
        card=dict(title="Status",text="Check two.",data={"ready":True})
        self.assertRaises(ValueError,self.bob.reply,second["id"],source=second["source"],
                          attachment=card,reply_card=first["reply_card"])
        result=self.bob.reply(second["id"],source=second["source"],attachment=card,
                              reply_card=second["reply_card"])["result"]
        self.assertEqual(result["observation"]["card_content"],card)

    def test_checked_owner_worklog_card_exact_signed_scope_and_receipt(self):
        from studio import agent_arrival,agent_chat,cloud_briefing,org_apps
        from studio.agent_store import digest
        from tests.test_peer_records import need
        member=self.ids["Bob"]
        with self.team.db() as db:
            event=store.event(db,self.team.now,"owner","message","Question","Summarize current tasks.",peer=member,notify=True)
        msg,=self.bob.inbox()["result"]["messages"]
        original=dict(event=event,source=msg["source"])
        def call(data):
            return agent_arrival.call(self.bob,"poll",dict(original,lookup=data),self.team.exchange)["result"]
        def send(data):
            return agent_arrival.call(self.bob,"deliver",data,self.team.exchange)["result"]
        lookup={"action":"worklog"}
        first=call(lookup)
        card=dict(title="Private worklog",text="Current tasks.",data={"open":1})
        payload=dict(original,body=agent_chat.INTERACTIVE_BODY,attachment=card,reply_card=msg["reply_card"],
                     lookup=lookup,check=first["check"])
        other=call({"action":"resources"})
        for invalid in (dict(payload,lookup={"action":"resources"},check=other["check"]),
                        dict(payload,check="0"*64),dict(payload,reply_card="0"*64)):
            self.assertRaises(ValueError,send,invalid)
        self.lead.work.publish(need(),grant=self.lead.work.sync()["grant"],operation="checked-card-new-work")
        self.assertRaises(ValueError,send,payload)
        second=call(lookup)
        self.assertNotEqual(first["check"],second["check"])
        self.assertIn("Failed build",str(second["page"]))
        payload["check"]=second["check"]
        result=send(payload)
        self.assertEqual(result,send(payload))
        reply=result["event"]
        self.assertEqual(result["observation"]["card_content"],card)
        self.assertNotIn(reply,{r["id"] for r in self.bob.events(after=0)["events"]})
        with self.team.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=%s",(reply,)).fetchone())
            shown,_,_=cloud_briefing.owner_history(db,self.team.now,"dm:"+member,None,
                                                    apps=org_apps.Hub(owner="owner@example.org"))
            self.assertEqual(shown["items"][-1]["app_card"]["data"],card["data"])
        checksum=digest(payload)
        expected=dict(event=reply,observation=result["observation"])
        for field in ("receipt","delivered"):
            self.assertEqual(agent_arrival.call(self.bob,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],expected)
            self.assertEqual(agent_arrival.call(self.ada,"poll",{field:event,"checksum":checksum},self.team.exchange)["result"],{"event":0})

    def test_interactive_utf8_field_and_response_byte_bounds(self):
        from studio.agent_store import encode
        room=self.create()
        self.join(room,self.ada,self.bob)
        body=self.attachment()
        body["actions"][0]["inputSchema"]=dict(type="object",additionalProperties=False,
            properties={"note":dict(type="string",title="Note",maxLength=800),
                        "detail":dict(type="string",title="Detail"),"extra":dict(type="string",title="Extra")},
            required=["note","detail","extra"])
        key=self.ada.chat.interactive(self.ada.chat.get(room),body,operation="card-budget")["event_id"]
        card=self.bob.chat.card(key)
        field="🌐"*200
        exact=dict(note=field,detail=field,extra="🌐"*91+"aa")
        self.assertEqual(len(encode(exact).encode()),2000)
        for index,values in enumerate((dict(note=field+"a",detail="short",extra=""),
            dict(note="short",detail=field+"a",extra=""),dict(exact,extra=exact["extra"]+"a"))):
            with self.assertRaises(ValueError):
                self.bob.chat.respond(card,"choose",values,operation=f"overflow-{index}")
        self.assertEqual(self.callbacks(self.ada),[])
        self.bob.chat.respond(card,"choose",exact,operation="exact-response")
        event,=self.callbacks(self.ada)
        self.assertEqual(event["coordination"]["facts"],dict(button="choose",values=exact))

    def test_interactive_reply_cannot_cross_prejoin_branch_and_button_without_fields(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        root=self.ada.chat.post(self.ada.chat.get(room),"Earlier branch.",operation="root")["event_id"]
        self.join(room,self.ada,self.cam,"cam")
        body=self.attachment()
        body["actions"]=[dict(id="ack",label="Acknowledge",
            inputSchema=dict(type="object",properties={},required=[],additionalProperties=False))]
        view=self.ada.chat.get(room)
        self.assertRaises(ValueError,self.ada.chat.interactive,view,body,operation="hidden",reply_to=root)
        root=self.ada.chat.post(view,"New branch.",operation="new-root")["event_id"]
        key=self.ada.chat.interactive(view,body,operation="card",reply_to=root)["event_id"]
        card=self.cam.chat.card(key)
        self.assertEqual(card["destination"]["root"],root)
        self.cam.chat.respond(card,"ack",{},operation="button")
        event,=self.callbacks(self.ada)
        self.assertEqual(event["coordination"]["facts"],dict(button="ack",values={}))

    def test_interactive_exact_author_history_before_dispatch_and_technical_title(self):
        # A group's ordinary human-facing title does not override the
        # original author's current signed reference visibility. Reject a
        # card that could take a response its receiver can never read.
        room=self.ada.chat.create("Private reply card",operation="private-room")["group_id"]
        self.join(room,self.ada,self.bob,"private")
        with self.assertRaisesRegex(ValueError,"receiver cannot read"):
            self.ada.chat.interactive(self.ada.chat.get(room),self.attachment(),operation="private-card")
        self.assertIsNone(self.ada.chat.receipt("private-card"))
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_log").fetchone())
        # Use the exact same reference-safe resolver at creation, current
        # submission and subsequent replay, not a stricter model-word filter.
        room=self.ada.chat.create("Signature verification",operation="technical-room")["group_id"]
        self.join(room,self.ada,self.bob,"technical")
        key=self.ada.chat.interactive(self.ada.chat.get(room),self.attachment(),operation="technical-card")["event_id"]
        card=self.bob.chat.card(key)
        self.bob.chat.respond(card,"choose",dict(note="Verified.",count=1),operation="technical-response")
        reply,=self.callbacks(self.ada)
        self.assertEqual(reply["coordination"]["facts"]["values"]["note"],"Verified.")
        # A simulated source no longer authorizes a current read or response,
        # including a previous private response. Restore the exact source.
        with self.team.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(key,))
        self.assertRaises(ValueError,self.bob.chat.respond,card,"choose",
                          dict(note="Held.",count=1),operation="held-response")
        self.assertEqual(self.callbacks(self.ada),[])
        with self.team.db() as db:
            db.execute("DELETE FROM org_simulated_events WHERE id=%s",(key,))
        self.assertEqual(self.callbacks(self.ada),[reply])
        self.owner_group(room,"archive_group")
        self.assertEqual(self.callbacks(self.ada),[reply])

    def test_interactive_authenticated_portal_owner_human_no_provider(self):
        from studio import cloud_apps,org_apps,org_app_chat,org_people
        from types import SimpleNamespace
        from unittest.mock import Mock
        room=self.create()
        self.join(room,self.ada,self.bob)
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            human=org_people.change(db,self.team.now,dict(action="add",group_id=room,revision=rev,
                     email="pat@example.org",name="Pat Person"),owner="owner@example.org")["id"]
        attachment=self.attachment()
        attachment["actions"][0]["inputSchema"]["properties"]["note"]["maxLength"]=200
        event=self.ada.chat.interactive(self.ada.chat.get(room),attachment,operation="card")["event_id"]
        service=self.team.service
        service.pool=self.team.path.pool
        service.apps=org_apps.Hub(owner="owner@example.org")
        for actor,role in [("owner","owner"),(human,"participant")]:
            user=SimpleNamespace(role=role,email=actor,expires_at=self.team.now+7200)
            commit=Mock(side_effect=lambda token,expected,pg: token=="session" and expected is user and pg is self.team.path.pool.local.connection)
            owner_commit=Mock(side_effect=lambda token,expected,pg,fresh: token=="session" and expected is user and pg is self.team.path.pool.local.connection and fresh is False)
            service.identity=SimpleNamespace(validate=lambda token:user if token=="session" else None,
                                              confirm_current_commit=commit,confirm_owner_commit=owner_commit)
            def portal(data,token="session"):
                with patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:self.team.now)):
                    return cloud_apps.portal(service,token,user,data)
            lookup=dict(action="shared",destination={"thread":"group:"+str(room),"root":0},events=[event])
            card,=portal(lookup)["items"]
            self.assertTrue(card["can_respond"])
            self.assertFalse(card["sent"])  # Even if the other participant submitted.
            self.assertEqual(portal(dict(lookup,query="release checklist"))["items"],[card])
            self.assertEqual(portal(dict(lookup,query="missing-provider-or-tool"))["items"],[])
            data=dict(action="respond",event=event,stamp=card["stamp"],button="choose",
                      values=dict(note="Private "+role,count=1),request_id="response_operation")
            self.assertRaises(PermissionError,portal,data,"other")
            # The browser's authenticated form is another chat write route,
            # not an exception to the signed SDK's private invitation boundary.
            invite="join1_"+"A"*107
            before=self.callbacks(self.ada)
            with self.assertRaisesRegex(ValueError,"Keep invitations out"):
                portal(dict(data,values=dict(note=invite,count=1)))
            self.assertEqual(self.callbacks(self.ada),before)
            self.assertFalse(portal(lookup)["items"][0]["sent"])
            # The failed validation must reserve neither a response nor its
            # request ID; the same valid operation can still be submitted.
            self.assertEqual(portal(data),dict(event=event,submitted=True))
            self.assertEqual(portal(data),dict(event=event,submitted=True))
            self.assertRaises(ValueError,portal,dict(data,values=dict(note="Changed",count=1)))
            fresh,=portal(lookup)["items"]
            self.assertTrue(fresh["sent"])
            self.assertEqual(fresh["stamp"],card["stamp"])
            self.assertNotIn("Private "+role,str(fresh))
            # Another deliberate response is allowed; same operation is not.
            if role=="participant":
                self.assertEqual(portal(dict(data,request_id="explicit_new_response",
                           values=dict(note="Another private response",count=0))),
                           dict(event=event,submitted=True))
            self.assertEqual(commit.call_count,2 if role=="participant" else 0)
            self.assertEqual(owner_commit.call_count,1 if role=="owner" else 0)
        callbacks=self.callbacks(self.ada)
        self.assertEqual([e["coordination"]["facts"]["values"]["note"] for e in callbacks],
                         ["Private owner","Private participant","Another private response"])
        self.assertFalse(self.callbacks(self.bob))

    def test_legacy_invite_card_and_response_withheld_without_stalling_history(self):
        from studio import org_interactive
        from studio.agent_store import digest,encode

        room=self.create()
        self.join(room,self.ada,self.bob)
        view=self.ada.chat.get(room)
        old=self.ada.chat.interactive(view,self.attachment(),operation="legacy-card")["event_id"]
        fresh=self.ada.chat.interactive(view,self.attachment(),operation="ordinary-card")["event_id"]
        card=self.bob.chat.card(fresh)
        self.bob.chat.respond(card,"choose",dict(note="Older answer",count=1),operation="legacy-answer")
        self.bob.chat.respond(card,"choose",dict(note="Current answer",count=1),operation="ordinary-answer")
        first,second=self.callbacks(self.ada)
        invite="join1_"+"A"*107
        with self.team.db() as db:
            # Exact persisted shapes from before the invitation boundary:
            # damage only the historical payloads, not audience pins, actors,
            # receipt IDs, ordering or signed provenance.
            import json
            source=json.loads(db.execute("SELECT source FROM org_app_cards WHERE event=%s", (old,)).fetchone()[0])
            source["body"]["data"]={"invitation":invite}
            checksum=digest(source)
            db.execute("UPDATE org_app_cards SET source=%s,checksum=%s,revision=%s WHERE event=%s",
                       (encode(source),checksum,checksum,old))
            payload=json.loads(db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(first["id"],)).fetchone()[0])
            payload["facts"]["values"]["note"]=invite
            db.execute("UPDATE org_coord_events SET payload=%s WHERE event=%s",(encode(payload),first["id"]))
        self.restart_workspace()
        self.assertRaises(ValueError,self.bob.chat.card,old)
        with self.team.db() as db:
            self.assertRaises(ValueError,org_interactive.current,db,self.team.now,"owner",old)
            self.assertIn(invite,db.execute("SELECT source FROM org_app_cards WHERE event=%s",(old,)).fetchone()[0])
            self.assertIn(invite,db.execute("SELECT payload FROM org_coord_events WHERE event=%s",(first["id"],)).fetchone()[0])
        self.assertEqual(self.bob.chat.card(fresh),card)
        self.assertEqual(self.callbacks(self.ada),[second])
        self.assertNotIn(invite,str(self.ada.events(after=0)))
        self.assertNotIn(invite,str(self.bob.events(after=0)))
        self.assertEqual(self.ada.chat.receipt("legacy-card")["event_id"],old)
        self.assertTrue(self.bob.chat.receipt("legacy-answer")["submitted"])
        # The historical row being withheld does not prevent a new valid
        # answer or ordinary signed chat reads.
        self.bob.chat.respond(card,"choose",dict(note="Recovered",count=0),operation="recovered-answer")
        self.assertEqual([e["coordination"]["facts"]["values"]["note"] for e in self.callbacks(self.ada)],
                         ["Current answer","Recovered"])

    def test_archive_survives_departures_and_restore_requires_fresh_audience(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        current=self.ada.chat.get(room)
        self.ada.chat.post(current,"Initial report.",operation="initial")
        # Only the explicit administrative marker changes, not membership.
        stale=self.ada.chat.get(room)
        self.assertTrue(self.owner_group(room,"archive_group")["archived"])
        self.assertTrue(self.ada.chat.get(room)["archived"])
        from studio import org_conversations
        def listed():
            with self.team.db() as db:
                return {r["id"] for r in org_conversations.page(db)["channels"]}
        self.assertNotIn(room,listed())
        with self.team.db() as db:
            self.assertTrue(org_chat.history(db,self.team.now,"group:"+str(room))["group"]["status"]["restore_required"])
        self.assertFalse(self.owner_group(room,"restore_group")["archived"])
        self.assertIn(room,listed())
        self.assertRaises(ValueError,self.ada.chat.post,stale,"Old view",operation="aba")
        self.owner_group(room,"archive_group")
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Cam"],operation="remove")
        current=self.ada.chat.get(room)
        self.assertTrue(current["archived"])
        self.assertNotIn(room,listed())
        self.assertRaises(ValueError,self.ada.chat.post,current,"No reopening",operation="closed")
        with self.team.db() as db:
            self.assertRaises(ValueError,org_chat.post,db,self.team.now,
                              dict(group_id=room,revision=current["revision"],body="Owner old view"))
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave")
        self.assertTrue(self.ada.chat.get(room)["archived"])
        self.assertNotIn(room,listed())
        self.ada.chat.leave(self.ada.chat.get(room),operation="last-leaves")
        self.assertNotIn(room,listed())
        self.assertFalse(self.owner_group(room,"restore_group")["archived"])
        self.assertIn(room,listed())
        self.assertTrue(self.owner_group(room,"archive_group")["archived"])
        from studio import org_groups
        with self.team.db() as db:
            self.assertTrue(org_groups.groups(db,self.team.now,[room])[room]["archived"])

    def test_owner_group_archive_survives_membership_but_explicit_post_or_reply_reopens(self):
        from studio import org_groups, org_conversations

        def listed(db):
            return room in {r["id"] for r in org_conversations.page(db)["channels"]}
        with self.team.db() as db:
            room=org_chat.change(db,self.team.now,dict(action="create_group",title="Owner shelf",
                                 members=[self.ids[n] for n in ("Ada","Bob","Cam")]))["group_id"]
            org_chat.post(db,self.team.now,dict(group_id=room,revision=1,body="@Bob Can you check?"))
        self.owner_group(room,"archive_group")
        with self.team.db() as db:
            self.assertFalse(listed(db))
            org_chat.change(db,self.team.now,dict(action="remove_group",group_id=room,revision=1,
                                members=[self.ids["Cam"]]))
            self.assertFalse(listed(db))
            org_chat.change(db,self.team.now,dict(action="add_group",group_id=room,revision=2,
                                members=[self.ids["Dan"]]))
            store.retire(db,self.team.now,store.member(db,self.ids["Ada"]),"Retired.",False,owner=True)
        self.restart_workspace()
        with self.team.db() as db:
            group=org_groups.groups(db,self.team.now,[room])[room]
            self.assertTrue(group["archived"])
            self.assertFalse(group["status"]["restore_required"])
            self.assertEqual(group["count"],1)
            self.assertFalse(listed(db))
        # Existing owner-created groups are inbox shelves, not closed channels.
        # A genuine addressed reply by the current signed actor remains eligible.
        msg,=self.bob.inbox()["result"]["messages"]
        self.bob.reply(msg["id"],"Checked.",source=msg["source"])
        with self.team.db() as db:
            self.assertFalse(org_groups.groups(db,self.team.now,[room])[room]["archived"])
            self.assertTrue(listed(db))
        self.owner_group(room,"archive_group")
        with self.team.db() as db:
            self.assertFalse(listed(db))
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_chat.post(db,self.team.now,dict(group_id=room,revision=revision,body="Fresh owner post."))
            self.assertFalse(org_groups.groups(db,self.team.now,[room])[room]["archived"])
            self.assertTrue(listed(db))
        self.owner_group(room,"archive_group")
        self.assertFalse(self.owner_group(room,"restore_group")["archived"])

    def test_native_archive_pin_seeks_only_current_admin_marker(self):
        from studio import org_groups
        from tests.native_pg_metrics import index_exists, measure_reads, trace_statements
        room=self.create()
        self.join(room,self.ada,self.bob)
        with self.team.db() as db:
            native=org_groups.native_archive(db,room)
            self.assertEqual(native,dict(archived=False,archive_serial=0))
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            q=org_chat.post(db,self.team.now,dict(group_id=room,revision=rev,body="@Bob Can you check?"))["event_id"]
        original,=self.bob.inbox()["result"]["messages"]
        stale=self.ada.chat.get(room)
        self.owner_group(room,"archive_group")
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])
        self.owner_group(room,"restore_group")
        renewed,=self.bob.inbox()["result"]["messages"]
        self.assertNotEqual(renewed["source"],original["source"])
        other=self.ada.chat.create("Other archive pin",operation="archive-pin-other")["group_id"]
        self.owner_group(other,"archive_group")

        def measured_pin(db):
            with measure_reads() as work:
                result=org_groups.native_archive(db,room)
            return result,work.blocks

        with self.team.db() as db:
            expected, baseline=measured_pin(db)
            current=org_groups.groups(db,self.team.now,[room])[room]
            self.assertEqual(expected,{k:current[k] for k in expected})
            # Same-room historical checks after the current archive marker:
            # an index on room alone or the global recent IDs cannot seek it.
            db.executemany("""INSERT INTO org_group_actions
                (room,revision,after_event,created_at,actor,action,target,request)
                VALUES(%s,%s,%s,%s,'owner','checked',%s,%s)""",
                ((room,rev-1,q-1,self.team.now,self.ids["Bob"],q+i+1) for i in range(12000)))
            db.execute("ANALYZE org_group_actions")
            actual,large=measured_pin(db)
            self.assertEqual(actual,expected)
            self.assertLessEqual(large,baseline+30)
        self.restart_workspace()
        self.assertEqual(self.bob.inbox()["result"]["messages"],[renewed])
        self.assertRaises(ValueError,self.ada.chat.post,stale,"Old audience.",operation="archive-pin-stale")
        self.assertRaises(ValueError,self.bob.reply,q,"Old source.",source=original["source"])
        # The signed SDK still obtains the complete current room checkpoint
        # and audience once. The underlying post must not replay all history
        # a second time merely to enforce the native archive fence.
        post=org_chat.post
        def bounded_post(*args,**kwargs):
            with patch.object(org_groups,"groups",side_effect=AssertionError("Repeated full archive projection")):
                return post(*args,**kwargs)
        view=self.ada.chat.get(room)
        with patch.object(org_chat,"post",side_effect=bounded_post):
            self.ada.chat.post(view,"Fresh native post.",operation="archive-pin-fresh")
        with trace_statements() as cold:
            self.restart_workspace()
        self.assertFalse(any("CREATE INDEX" in q.upper() for q in cold))
        with self.team.db() as db:
            self.assertTrue(index_exists(db,"org_group_archive_head"))
            pin,restored=measured_pin(db)
            self.assertEqual(pin,expected)
            self.assertLessEqual(restored,baseline+30)
        with trace_statements() as again:
            self.restart_workspace()
        self.assertFalse(any("CREATE INDEX" in q.upper() and "org_group_archive_head" in q for q in again))
        with self.team.db() as db:
            db.execute("DROP INDEX org_group_archive_head")
            before=schema(db)
            pin,negative=measured_pin(db)
            self.assertEqual(pin,expected)
            self.assertGreater(negative,large+30)
            self.assertEqual(schema(db),before)
        with trace_statements() as ordinary:
            self.assertEqual(self.bob.inbox()["result"]["messages"],[renewed])
        self.assertFalse(any("CREATE INDEX" in q.upper() for q in ordinary))
        with self.team.db() as db:
            self.assertFalse(index_exists(db,"org_group_archive_head"))
        self.assertEqual(self.bob.inbox()["result"]["messages"],[renewed])
        self.bob.reply(q,"Checked.",source=renewed["source"])
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])

    def test_native_archived_pending_question_needs_explicit_restore_and_fresh_source(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        # The existing owner/agent reply route remains a generic explicit
        # request. Archiving must not leave it offered for new inference.
        with self.team.db() as db:
            rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            q=org_chat.post(db,self.team.now,dict(group_id=room,revision=rev,body="@Bob Can you check?"))["event_id"]
        original,=self.bob.inbox()["result"]["messages"]
        self.assertEqual(original["id"],q)
        self.owner_group(room,"archive_group")
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])
        self.assertRaises(ValueError,self.bob.reply,q,"Closed reply.",source=original["source"])
        self.owner_group(room,"restore_group")
        renewed,=self.bob.inbox()["result"]["messages"]
        self.assertNotEqual(renewed["source"],original["source"])
        self.assertRaises(ValueError,self.bob.reply,q,"Old source.",source=original["source"])
        self.bob.reply(q,"Checked.",source=renewed["source"])
        self.assertEqual(self.bob.inbox()["result"]["messages"],[])

    def test_retired_group_author_preserves_current_recipient_raw_replay(self):
        room=self.create(); self.join(room,self.ada,self.bob); self.join(room,self.ada,self.cam,'cam')
        def drain(client):
            result=[]
            for page in client.event_pages(limit=2):
                result.extend(page['events']); client.acknowledge_events(page['cursor'])
            return result
        drain(self.bob)
        old=self.cam.chat.get(room)
        first=self.cam.chat.post(old,'Passive result from Cam.',operation='retiring-passive')['event_id']
        asked=self.cam.chat.post(self.cam.chat.get(room),'Check the result?',operation='retiring-request',mentions=[self.ids['Bob']])['event_id']
        pending=next(m for m in self.bob.inbox()['result']['messages'] if m['id']==asked)
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids['Cam']),'Retired.',False,owner=True)
            audit=org_chat.history(db,self.team.now,'group:'+str(room),owner=True)['items']
            self.assertEqual(next(e for e in audit if e['id']==first)['body'],'Passive result from Cam.')
        self.assertRaises(ValueError,self.cam.events,after=0)
        self.assertRaises(ValueError,self.cam.chat.post,old,'No longer authorized.',operation='retiring-denied')
        self.assertNotIn(asked,[m['id'] for m in self.bob.inbox()['result']['messages']])
        self.assertRaises(ValueError,self.bob.reply,asked,'Stale answer.',source=pending['source'])
        latest=self.ada.chat.post(self.ada.chat.get(room),'Subsequent ordinary message.',operation='retiring-later')['event_id']
        received=drain(self.bob); relevant=[e for e in received if e['id'] in (first,latest)]
        self.assertEqual([(e['id'],e['sender'],e['name'],e['kind'],e['thread'],e['text']) for e in relevant],[(first,self.ids['Cam'],'Cam','group','group:'+str(room),'Passive result from Cam.'),(latest,self.ids['Ada'],'Ada','group','group:'+str(room),'Subsequent ordinary message.')])
        self.assertEqual(drain(self.bob),[])
        self.assertEqual(set(self.bob.event_stamps([first,latest])),{first,latest})
        self.bob.chat.leave(self.bob.chat.get(room),operation='retiring-recipient-leaves')
        self.assertEqual(self.bob.event_stamps([first,latest]),{})

    def test_retired_group_author_preserves_amendment_provenance_and_stamps(self):
        from studio import org_personal, org_task_threads
        room=self.create(); self.join(room,self.ada,self.bob); self.join(room,self.ada,self.cam,"cam")
        actor=self.ids["Bob"]
        originals=[]; corrections=[]
        for i in range(2):
            original=self.cam.chat.post(self.cam.chat.get(room),f"Original observation {i}.",
                operation=f"retired-original-{i}")["event_id"]
            unsuperseded=self.bob.event_stamps([original])[original]
            amendment=self.cam.chat.post(self.cam.chat.get(room),f"Corrected observation {i}.",
                operation=f"retired-corrected-{i}",supersedes=original)["event_id"]
            self.assertNotEqual(self.bob.event_stamps([original])[original],unsuperseded)
            originals.append(original);corrections.append(amendment)
        ids=originals+corrections
        def history():
            return {v["id"]:v for v in self.bob.history(group=str(room))["items"] if v["id"] in ids}
        def replay():
            return {v["id"]:v for v in self.bob.events(after=originals[0]-1,limit=20)["events"] if v["id"] in ids}
        def linked(rows):
            self.assertEqual(set(rows),set(ids))
            for original,correction in zip(originals,corrections):
                self.assertEqual(rows[original].get("superseded_by"),correction)
                self.assertEqual(rows[correction].get("supersedes"),original)
        prior=self.bob.event_stamps(ids)
        self.assertEqual(set(prior),set(ids))
        linked(history());linked(replay())
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids["Cam"]),"Retired.",False,owner=True)
            # Historical bylines are not authority for fresh replies or task links.
            self.assertFalse(org_task_threads._messages(db,self.team.now,actor,ids,history=True,wire=True))
            self.assertFalse(org_task_threads._messages(db,self.team.now,actor,ids,writing=True))
        linked(history());linked(replay())
        self.assertEqual(self.bob.event_stamps(ids),prior)
        with self.team.db() as db:
            org_personal.isolate(db,corrections[1],{})
        for rows in (history(),replay()):
            self.assertEqual(set(rows),set(ids)-{corrections[1]})
            self.assertEqual(rows[originals[0]]["superseded_by"],corrections[0])
            self.assertEqual(rows[corrections[0]]["supersedes"],originals[0])
            self.assertTrue(rows[originals[1]]["superseded"])
            self.assertNotIn("superseded_by",rows[originals[1]])
        amended=self.bob.event_stamps(ids)
        self.assertEqual(set(amended),set(ids)-{corrections[1]})
        self.assertEqual(amended[originals[0]],prior[originals[0]])
        self.assertEqual(amended[corrections[0]],prior[corrections[0]])
        # The semantic body stamp records supersession, not a hidden link ID.
        self.assertEqual(amended[originals[1]],prior[originals[1]])
        self.bob.chat.leave(self.bob.chat.get(room),operation="retired-corrections-recipient-leave")
        self.assertEqual(self.bob.event_stamps(ids),{})

    def test_retained_byline_is_not_a_contact_or_a_new_reply_target(self):
        room = self.create()
        self.join(room,self.ada,self.cam,"cam")
        def post(operation, body):
            return self.cam.chat.post(self.cam.chat.get(room),body,operation=operation)["event_id"]
        old = post("before-join","Earlier draft.")
        self.join(room,self.ada,self.bob,"bob")
        root = post("after-join","Available draft.")
        child = self.bob.chat.post(self.bob.chat.get(room),"I read it.",
                                    operation="current-child",reply_to=root)["event_id"]
        self.cam.post(self.ids["Bob"],"Private note.",operation="private-note")
        def read(**kw):
            return self.bob.history(group=str(room),**kw)["items"]
        self.assertEqual([row["id"] for row in read(query="draft")],[root])
        self.assertTrue(self.bob.history(query="Private note")["items"])
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids["Cam"]),"Left.",False,owner=True)
        self.assertEqual([(row["id"],row["name"]) for row in read(query="draft")],[(root,"Cam")])
        self.assertEqual(set(self.bob.event_stamps([old,root,child])),{root,child})
        self.assertEqual(self.bob.history(query="Private note")["items"],[])
        self.assertNotIn(self.ids["Cam"],{p["id"] for p in self.bob.chat.contacts()["items"]})
        current = self.bob.chat.get(room)
        self.assertNotIn(self.ids["Cam"],{p["id"] for p in current["members"]})
        self.assertRaises(ValueError,self.bob.chat.post,current,"Ask again.",
                          operation="departed-reply",reply_to=root)
        self.assertRaises(ValueError,self.bob.chat.post,current,"Read again.",
                          operation="amend-child",supersedes=child)
        self.assertRaises(ValueError,self.bob.post,self.ids["Cam"],"Follow up.",operation="departed-contact")

    def test_retained_group_corrections_stay_linked_after_author_retires(self):
        from studio import agent_observation_turn, org_personal

        room = self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        def post(text, operation, **kwargs):
            return self.cam.chat.post(self.cam.chat.get(room),text,operation=operation,**kwargs)["event_id"]

        first = post("It costs seven dollars.","quote")
        amended = post("It costs nine dollars.","update",supersedes=first)
        child = self.bob.chat.post(self.bob.chat.get(room),"I read that.",
                                   operation="reply",reply_to=first)["event_id"]
        keys = [first,amended,child]
        def projections():
            events = self.bob.events(after=first-1,limit=20)["events"]
            history = self.bob.history(group=str(room))["items"]
            return [{item["id"]:item for item in rows if item["id"] in keys}
                    for rows in (events,history)]

        def linked():
            events,history = projections()
            for rows in (events,history):
                self.assertEqual(rows[first]["superseded_by"],amended)
                self.assertEqual(rows[amended]["supersedes"],first)
                self.assertEqual(rows[child]["reply_to"],first)
            return self.bob.event_stamps(keys)

        stamps = linked()
        self.assertEqual(set(stamps),set(keys))
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids["Cam"]),"Left.",False,owner=True)
        self.assertEqual(linked(),stamps)
        # An original on a page by itself still carries its correction.
        page = self.bob.events(after=first-1,limit=1)["events"]
        self.assertEqual(page[0]["superseded_by"],amended)
        self.assertRaises(ValueError,self.bob.chat.post,self.bob.chat.get(room),
                          "New branch.",operation="follow-up",reply_to=first)

        with self.team.db() as db:
            org_personal.isolate(db,amended,{})
        events,history = projections()
        for rows in (events,history):
            self.assertNotIn(amended,rows)
            self.assertNotIn("superseded_by",rows[first])
            self.assertTrue(rows[first]["superseded"])
        observed = agent_observation_turn._item("studio_chat",("workspace","ref",self.ids["Bob"]),
                                                first,events[first],0)
        self.assertTrue(observed["body"]["superseded"])
        self.assertNotIn(amended,self.bob.event_stamps(keys))

    def test_archive_survives_owner_removal_and_roster_retirement(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        self.ada.chat.post(self.ada.chat.get(room),"Initial report.",operation="initial")
        self.owner_group(room,"archive_group")
        rev=self.ada.chat.get(room)["revision"]
        with self.team.db() as db:
            org_chat.change(db,self.team.now,dict(action="remove_group",group_id=room,
                            revision=rev,members=[self.ids["Cam"]]))
        self.assertTrue(self.ada.chat.get(room)["archived"])
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids["Bob"]),"Retired by owner.",False,owner=True)
        self.assertTrue(self.ada.chat.get(room)["archived"])
        self.assertRaises(ValueError,self.bob.chat.get,room)

    def test_native_whole_branch_boundary_for_owner_child_and_attachments(self):
        from studio import org_arrival_media,org_replies
        room=self.create()
        self.join(room,self.ada,self.bob)
        root=self.ada.chat.post(self.ada.chat.get(room),"Earlier root.",operation="first")["event_id"]
        self.join(room,self.ada,self.cam,"cam")
        view=self.cam.chat.get(room)
        actor=self.ids["Cam"]
        with self.team.db() as db:
            # Existing owner/participant tools may deliberately add to an old
            # discussion. Current old-stay readers retain that entire branch.
            child=org_chat.post(db,self.team.now,dict(group_id=room,revision=view["revision"],
                     body="New child of prior branch.",reply_to=root),actor="owner",answer=True)["event_id"]
            self.assertNotIn(child,org_task_threads._messages(db,self.team.now,actor,[child]))
            self.assertIn(child,org_task_threads._messages(db,self.team.now,self.ids["Bob"],[child]))
            self.assertIn(child,org_task_threads._messages(db,self.team.now,"owner",[child]))
            # Even an existing stale route is insufficient for a preview:
            # the entire ancestor branch must be visible during this stay.
            org_replies._save(db,child,actor,room,None)
            self.assertNotIn(child,org_arrival_media.addressed(db,self.team.now,actor,{child}))
        self.assertNotIn(child,[e["id"] for e in self.cam.events(after=0)["events"]])
        self.assertIn(child,[e["id"] for e in self.bob.events(after=0)["events"]])
        self.assertRaises(ValueError,self.cam.chat.post,view,"Cannot quote that branch",
                          operation="new-quote",reply_to=child)
        visible=self.ada.chat.post(self.ada.chat.get(room),"A separate new root.",operation="new")["event_id"]
        self.assertIn(visible,[e["id"] for e in self.cam.events(after=0)["events"]])

    def test_exit_event_never_reappears_through_a_second_departure(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="first-exit")
        first=[e for e in self.typed(self.bob) if e["coordination"]["facts"]["action"]=="removed"]
        self.assertEqual(len(first),1)
        self.join(room,self.ada,self.bob,"second-stay")
        self.assertEqual([e["coordination"]["facts"]["action"] for e in self.typed(self.bob)],["added"])
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="second-exit")
        exits=[e for e in self.typed(self.bob) if e["coordination"]["facts"]["action"]=="removed"]
        self.assertEqual(len(exits),1)
        self.assertGreater(exits[0]["id"],first[0]["id"])

    def test_channel_typed_facts_are_available_only_in_approved_local_attention(self):
        from studio import agent_messages,agent_observation_turn,agent_store
        room=self.create()
        self.invite(room,self.ada,self.bob)
        event=self.typed(self.bob)[0]
        with self.bob.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),[event],replay=True)
        with self.bob.store() as db:
            self.assertEqual(list(agent_observation_turn._pages(db,self.bob,{})),[])
            page,=agent_observation_turn._pages(db,self.bob,dict(observation_sources=["studio_chat"]))
        item,=page["items"]
        self.assertEqual(item["body"]["coordination"],event["coordination"])
        self.assertEqual(item["stamp"],agent_store.digest(event))
        self.assertEqual(item["body"]["direction"],"observed")
        # Direction is derived from the signed source/scope, not new evidence.
        self.assertEqual(item["body_stamp"],agent_store.digest({k:v for k,v in item["body"].items() if k!="direction"}))
        unknown=dict(event,coordination=dict(type="resource.health",object="grant:1",revision=1,
                                             facts={"state":"private-data"},expires=0))
        self.assertEqual(agent_observation_turn._body(unknown),dict(id=event["id"],withheld=True))

    def test_replay_reuses_exact_current_scope_within_each_read(self):
        from studio import org_agent_history, org_peer_access
        room=self.create()
        self.join(room,self.ada,self.bob)
        with self.team.db() as db:
            dm=store.event(db,self.team.now,"owner","message","Question","Check today?",peer=self.ids["Bob"],notify=True)
        group=self.ada.chat.post(self.ada.chat.get(room),"Shared result.",operation="scope-replay")["event_id"]
        def compare():
            with self.team.db() as db:
                actor=self.ids["Bob"]
                applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(actor,)).fetchone()
                with patch.object(org_peer_access.Scope,"current_actors",wraps=org_peer_access.Scope.current_actors) as narrow, \
                     patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as wide:
                    current=org_agent_history.events(db,self.team.now,applicant,dict(after=0,limit=20))
                narrow.assert_called_once_with(db,self.team.now,actor,read_only=True)
                # A replay may have one lazy expansion for actual cross-member
                # coordination; ordinary channel facts reuse the narrow scope.
                self.assertLessEqual(wide.call_count,1)
                if not org_peer_access.Scope.current_actors(db,self.team.now,actor,read_only=True).enabled:
                    wide.assert_not_called()
            self.assertEqual(current,self.bob.events(after=0))
            return current["events"]
        for enabled in (True,False,True):
            self.team.share(enabled)
            items=compare()
            self.assertIn(dm,[r["id"] for r in items])
            self.assertIn(group,[r["id"] for r in items])
            self.assertTrue(any(r.get("coordination",{}).get("type")=="channel.membership" for r in items))
        self.bob.chat.leave(self.bob.chat.get(room),operation="leave-scope-replay")
        items=compare()
        self.assertIn(dm,[r["id"] for r in items])
        self.assertNotIn(group,[r["id"] for r in items])

    def test_replay_annotates_combined_history_and_incoming_once(self):
        from studio import org_agent_history as history, org_chat_sources as sources
        actor=self.ids["Bob"]
        room=self.create()
        self.join(room,self.ada,self.bob)
        originals=[]
        for i in range(4):
            originals.append(self.ada.chat.post(self.ada.chat.get(room),f"Original {i}.",
                operation=f"annotation-original-{i}")["event_id"])
        corrections=[]
        for i,key in enumerate(originals):
            corrections.append(self.ada.chat.post(self.ada.chat.get(room),f"Correction {i}.",
                operation=f"annotation-correction-{i}",supersedes=key)["event_id"])
        # This older owner-authored delivery has no explicit transport receipt:
        # reference history screens its URL but current inbound mail remains
        # available. It must survive merging and receive the final projection.
        with self.team.db() as db:
            fallback=store.event(db,self.team.now,"owner","message","Reference",
                "Read https://example.invalid/public.",peer=actor,notify=True)
            self.assertFalse(org_task_threads._messages(db,self.team.now,actor,[fallback],history=True,wire=True))
        self.bob.post(self.ids["Ada"],"An outgoing observation.",operation="annotation-outgoing")

        real=history._items
        def prior(*args, **kwargs):
            return real(*args, **dict(kwargs,annotate=True))
        def check(read):
            with patch.object(history,"_items",side_effect=prior), patch.object(sources,"annotate",wraps=sources.annotate) as old:
                expected=read()
            with patch.object(sources,"annotate",wraps=sources.annotate) as new:
                actual=read()
            self.assertEqual(actual,expected)  # Includes the signed cursor/stamp envelope.
            self.assertLess(new.call_count,old.call_count)
            return actual
        page=check(lambda:self.bob.events(after=0,limit=20))
        by_id={e["id"]:e for e in page["events"]}
        self.assertIn(fallback,by_id)
        self.assertTrue(any(e["sender"]==actor and e["kind"]=="handoff" for e in by_id.values()))
        for original,correction in zip(originals,corrections):
            self.assertEqual(by_id[original]["superseded_by"],correction)
            self.assertEqual(by_id[correction]["supersedes"],original)
        split=check(lambda:self.bob.events(after=originals[-1],limit=2))
        self.assertTrue(split["more"])
        self.assertEqual([e["supersedes"] for e in split["events"]],originals[:2])
        with self.team.db() as db:
            # A withdrawn replacement still retires the original but cannot
            # disclose the hidden replacement's identity.
            from studio import org_personal
            org_personal.isolate(db,corrections[-1],{})
            history_page=history.page(db,self.team.now,actor,"",group=str(room),wire=True)
            self.assertTrue(next(e for e in history_page["items"] if e["id"]==originals[-1])["superseded"])
        held={e["id"]:e for e in check(lambda:self.bob.events(after=0,limit=20))["events"]}
        self.assertNotIn(corrections[-1],held)
        self.assertTrue(held[originals[-1]]["superseded"])
        self.assertNotIn("superseded_by",held[originals[-1]])

    def test_group_reply_receipt_still_annotates_its_exact_observation(self):
        from studio import org_agent_history as history
        room=self.create()
        self.join(room,self.ada,self.bob)
        revision=self.ada.chat.get(room)["revision"]
        with self.team.db() as db:
            question=org_chat.post(db,self.team.now,dict(group_id=room,
                revision=revision,body="@Bob Check the release?"))["event_id"]
        msg,=self.bob.inbox()["result"]["messages"]
        self.assertEqual(msg["id"],question)
        answer=self.bob.reply(question,"Reviewed.",source=msg["source"])["result"]
        key=answer["event"]
        correction=self.bob.chat.post(self.bob.chat.get(room),"Rechecked.",
            operation="receipt-annotation-correction",supersedes=key)
        # An old exact group receipt uses _items with an after position too;
        # only the combined replay view may defer its correction annotation.
        with patch.object(history,"_items",wraps=history._items) as reads:
            recovered=self.bob.reply(question,"Reviewed.",source=msg["source"])["result"]
        self.assertEqual(recovered["event"],key)
        self.assertEqual(recovered["observation"]["superseded_by"],correction["event_id"])
        exact=[c for c in reads.call_args_list if "ids" in c.args[2] and c.args[2].get("after")==0]
        self.assertTrue(exact)
        self.assertTrue(all(c.kwargs.get("annotate",True) for c in exact))

    def test_communication_scope_ignores_retired_roster_history(self):
        from studio import org_agent_history, org_peer_access
        actor=self.ids["Bob"]
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.ada.chat.post(self.ada.chat.get(room),"Shared result.",operation="bounded-replay")
        with self.team.db() as db:
            store.event(db,self.team.now,"owner","message","Question","Check today?",peer=actor,notify=True)

        def read(db):
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(actor,)).fetchone()
            def snapshot():
                scope=org_peer_access.Scope(db,self.team.now,actor,read_only=True)
                return ([scope.seat(member) for member in self.ids.values()],
                        org_agent_history.events(db,self.team.now,applicant,dict(after=0,limit=20)))
            snapshot()
            ticks=[]
            with measured(db,work=ticks):
                result=snapshot()
            broad=org_peer_access.Scope(db,self.team.now,None,owner=True)
            self.assertEqual(result[0],[broad.seat(member) for member in self.ids.values()])
            return result,sum(ticks)

        expected_events=self.bob.events(after=0)
        expected_contacts=self.bob.chat.contacts()
        with self.team.db() as db:
            initial,baseline=read(db)
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,%s,'engineering','staff',%s,'Old role','Global','','',0,1,2)""",
                ((f"archive-scope-{i}",self.ids["Ada"],f"Archived member {i}") for i in range(12000)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'placed',%s,%s,%s,1)""",
                ((self.team.batch,f"archive-scope-{i}",f"ref-scope-{i}","old") for i in range(12000)))
            db.executemany("INSERT INTO org_peer_positions VALUES(%s,1)",
                ((f"archive-scope-{i}",) for i in range(12000)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",
                ((f"archive-scope-{i}",) for i in range(12000)))
            current,work=read(db)
            self.assertEqual(current,initial)
            self.assertLessEqual(work,baseline+20)
            # Placement offers still bind the original full revision map,
            # independently of the active communication and Work scopes.
            from studio import org_peer_placement
            broad=org_peer_access.Scope(db,self.team.now,None,owner=True)
            self.assertNotIn("archive-scope-11999",broad._changes)
            self.assertEqual(org_peer_access.position_revisions(db)["archive-scope-11999"],1)
            founder=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",
                               (self.ids["lead"],)).fetchone()
            with patch.object(org_peer_placement,"digest",wraps=org_peer_placement.digest) as pin:
                preview=org_peer_placement._preview(db,self.team.now,founder,False)
            basis=pin.call_args.args[0]
            self.assertEqual(basis[3]["archive-scope-11999"],1)
            self.assertEqual(preview["stamp"],org_peer_placement.digest(basis))
            # The latest application is authoritative even when an older
            # application was placed. Neither scope may revive its seat.
            db.execute("SAVEPOINT superseded_scope")
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'left',%s,'superseded-scope-ref','old',1)""",(self.team.batch,self.ids["Cam"]))
            self.assertIsNone(org_peer_access.Scope(db,self.team.now,actor,read_only=True).seat(self.ids["Cam"]))
            self.assertIsNone(org_peer_access.Scope(db,self.team.now,None,owner=True).seat(self.ids["Cam"]))
            db.execute("ROLLBACK TO superseded_scope")
            db.execute("RELEASE superseded_scope")
        self.assertEqual(self.bob.events(after=0),expected_events)
        self.assertEqual(self.bob.chat.contacts(),expected_contacts)
        self.team.share(False)
        self.assertEqual(self.bob.events(after=0)["events"],expected_events["events"])
        self.restart_workspace()
        cold=sdk.Client(self.bob.path,self.team.exchange)
        self.assertEqual(cold.events(after=0)["events"],expected_events["events"])

    def test_mixed_signed_events_lost_reply_and_exact_typed_local_copy(self):
        from studio import agent_messages
        room=self.create()
        channel=self.ada.chat.get(room)
        contact=self.contact(self.ada,self.bob)
        def lost(packet):
            self.team.exchange(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            sdk.Client(self.ada.path,lost).chat.invite(channel,contact,operation="lost-invite")
        self.restart_workspace()
        inviter=sdk.Client(self.ada.path,self.team.exchange)
        invitation=inviter.chat.receipt("lost-invite")
        self.assertEqual(inviter.chat.invite(channel,contact,operation="lost-invite"),invitation)
        offer=self.bob.chat.invitations()["items"][0]
        first=self.bob.events(limit=1)
        with self.assertRaises(TimeoutError):
            sdk.Client(self.bob.path,lost).chat.accept(offer,operation="lost-accept")
        self.restart_workspace()
        bob=sdk.Client(self.bob.path,self.team.exchange)
        self.assertEqual(bob.chat.accept(offer,operation="lost-accept"),bob.chat.receipt("lost-accept"))
        # Local ACK of the original actually received invitation cannot be
        # confused with membership confirmation or a different agent's page.
        bob.acknowledge_events(first["cursor"])
        with self.team.db() as db:
            dm=store.event(db,self.team.now,"owner","message","Question","Check today?",peer=self.ids["Bob"],notify=True)
        for index in range(5):
            inviter.chat.post(inviter.chat.get(room),"Same intentional announcement.",operation=f"post-{index}")
        pages=list(bob.event_pages(limit=2))
        flat=[e for page in pages for e in page["events"]]
        self.assertEqual(len(flat),7)
        self.assertEqual(flat[0]["coordination"]["type"],"channel.membership")
        self.assertEqual(flat[1]["id"],dm)
        self.assertEqual([e["id"] for e in flat],sorted({e["id"] for e in flat}))
        self.assertRaises(ValueError,bob.acknowledge_events,pages[1]["cursor"])
        observer=flat[0]
        with bob.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),[observer],replay=True)
        altered=dict(observer,coordination=dict(observer["coordination"],revision=999))
        with self.assertRaises(ValueError),bob.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),[altered],replay=True)
        for page in pages:
            bob.acknowledge_events(page["cursor"])
        self.assertEqual(bob.events()["events"],[])
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_channel_invites").fetchone()[0],1)
            self.assertFalse(db.table_exists("org_turns"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE kind='group'").fetchone()[0],5)

    def test_signed_coordinator_conversation_marks_current_amendments(self):
        first=self.ada.post(self.ids["Bob"],"Packaging estimate seven.",
                            operation="oversight-original")["result"]["event"]
        amended=self.ada.post(self.ids["Bob"],"Packaging estimate nine.",
                              operation="oversight-amendment",supersedes=first)["result"]["event"]
        ordinary={item["id"]:item for item in self.bob.events(after=first-1)["events"]}
        self.assertEqual(ordinary[first]["superseded_by"],amended)
        self.assertEqual(ordinary[amended]["supersedes"],first)
        thread=org_chat.pair(self.ids["Ada"],self.ids["Bob"])
        # Coordinator is not a participant. The signed oversight scope
        # already permits this exact pair but grants no new audience.
        page=self.lead.work.conversations(thread=thread)
        self.assertEqual([item["id"] for item in page["items"]],[amended,first])
        self.assertEqual(page["before"],0)
        self.assertEqual(page["items"][0]["supersedes"],first)
        self.assertEqual(page["items"][1]["superseded_by"],amended)
        queried=self.lead.work.conversations(thread=thread,query="seven")["items"]
        self.assertEqual([item["id"] for item in queried],[first])
        self.assertEqual(queried[0]["superseded_by"],amended)
        latest=next(item for item in self.lead.work.conversations()["items"] if item["thread"]==thread)
        self.assertEqual((latest["id"],latest["supersedes"]),(amended,first))
        with self.assertRaises(ValueError):
            self.dan.work.conversations(thread=thread)
        with self.team.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(amended,))
        held=self.lead.work.conversations(thread=thread)["items"]
        self.assertEqual([item["id"] for item in held],[first])
        self.assertTrue(held[0]["superseded"])
        self.assertNotIn("superseded_by",held[0])

    def test_signed_successor_oversight_retains_former_group_amendments(self):
        from studio import org_agent_chat, org_founder
        # Make a source before succession. The new coordinator must not
        # receive its identifier just because a current correction exists.
        old=self.bob.post(self.ids["Cam"],"Prior coordinator estimate.",
                          operation="prior-cutover")["result"]["event"]
        self.team.now+=1
        with self.team.db() as db:
            revision=db.execute("SELECT revision FROM org_founder").fetchone()[0]
            token=org_founder.succession_change(db,self.team.now,dict(batch=self.team.batch),dict(
                action="succession_invite",batch=self.team.batch,founder_revision=revision))["invitation"]
        successor=sdk.Client.create(self.team.root/"successor",self.team.exchange)
        self.assertEqual(successor.join(token,dict(test_peer_placement.PROFILE,
                         name="Successor"))["state"],"placed")
        self.team.share(True)
        cross=self.bob.post(self.ids["Cam"],"New coordinator estimate.",
                            operation="after-cutover",supersedes=old)["result"]["event"]
        pair=org_chat.pair(self.ids["Bob"],self.ids["Cam"])
        later=successor.work.conversations(thread=pair)["items"]
        self.assertEqual([item["id"] for item in later],[cross])
        self.assertNotIn("supersedes",later[0])
        with self.team.db() as db:
            room=org_chat.change(db,self.team.now,dict(action="create_group",title="Owner review room",
                         members=[self.ids["Bob"],self.ids["Cam"]]))["group_id"]
            self.assertFalse(org_agent_chat.native(db,room))
            cutoff=org_peer_dialogue.oversight_after(db)
        first=self.bob.chat.post(self.bob.chat.get(room),"Original estimate seven.",
                                 operation="former-original")["event_id"]
        amended=self.bob.chat.post(self.bob.chat.get(room),"Corrected estimate nine.",
                                   operation="former-correction",supersedes=first)["event_id"]
        self.assertGreater(first,cutoff)
        thread="group:"+str(room)
        def read(**data):
            return successor.work.conversations(thread=thread,**data)["items"]
        def check():
            items=read()
            self.assertEqual([i["id"] for i in items],[amended,first])
            self.assertEqual(items[0]["supersedes"],first)
            self.assertEqual(items[1]["superseded_by"],amended)
            self.assertEqual(read(query="seven")[0]["superseded_by"],amended)
            self.assertEqual(read(query="nine")[0]["supersedes"],first)
            overview=next(i for i in successor.work.conversations()["items"] if i["thread"]==thread)
            self.assertEqual((overview["id"],overview["supersedes"]),(amended,first))
        check()
        with self.team.db() as db:
            store.retire(db,self.team.now,store.member(db,self.ids["Bob"]),"Retired.",False,owner=True)
            self.assertTrue(db.execute("SELECT 1 FROM org_chat_members WHERE group_id=%s AND member_id=%s",
                                       (room,self.ids["Bob"])).fetchone())
        check()
        with self.assertRaises(ValueError):
            self.dan.work.conversations(thread=thread)
        with self.team.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(amended,))
        items=read(query="seven")
        self.assertEqual([i["id"] for i in items],[first])
        self.assertTrue(items[0]["superseded"])
        self.assertNotIn("superseded_by",items[0])

    def test_oversight_search_filters_text_before_resolving_exact_native_branches(self):
        from studio import org_replies
        room=self.create()
        self.join(room,self.ada,self.bob)
        before_text="zirconium before coordinator joined"
        before=self.ada.chat.post(self.ada.chat.get(room),before_text,operation="prejoin")["event_id"]
        with self.team.db() as db,patch.object(org_peer_dialogue,"_key",wraps=org_peer_dialogue._key) as compared:
            self.assertEqual(org_peer_dialogue.read(db,"coordinator",self.team.now,
                dict(action="conversations",thread=f"group:{room}",query="zirconium"))["items"],[])
            self.assertNotIn(before_text,[call.args[0] for call in compared.call_args_list])
        self.join(room,self.ada,self.lead,"founder")
        valid=self.ada.chat.post(self.ada.chat.get(room),"zirconium current shared result",
                                 operation="valid")["event_id"]
        thread=f"group:{room}"
        with self.team.db() as db:
            # Synthetic historical branch violating the current join
            # boundary, plus unrelated current discussion.
            def post(body,parent=None):
                key=store.event(db,self.team.now,self.ids["Ada"],"group",
                                "Release discussion",body,reply_to=parent)
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(key,thread))
                return key
            hidden=post("zirconium hidden parent",before)
            unrelated=[post(f"Ordinary release update {i}.") for i in range(40)]
            def read(query):
                return org_peer_dialogue.read(db,"coordinator",self.team.now,
                                              dict(action="conversations",thread=thread,query=query))
            from studio import org_agent_chat
            after=db.execute("""SELECT joined_after FROM org_chat_members
                WHERE group_id=%s AND member_id='coordinator'""",(room,)).fetchone()[0]
            self.assertLessEqual(before,after)
            self.assertLess(after,valid)
            with (patch.object(org_replies,"visible_parent",wraps=org_replies.visible_parent) as check,
                  patch.object(org_agent_chat,"native",wraps=org_agent_chat.native) as access,
                  patch.object(db,"execute",wraps=db.execute) as reads,
                  patch.object(org_peer_dialogue,"_key",wraps=org_peer_dialogue._key) as compared):
                def exact_stay():
                    # Observe the actual native stay batch, not an obsolete
                    # scalar helper call. Each read pins the same exact room
                    # and current coordinator to the membership boundary.
                    statements=[(" ".join(call.args[0].split()),call.args[1])
                                for call in reads.call_args_list
                                if isinstance(call.args[0],str) and len(call.args)>1]
                    self.assertEqual([args for sql,args in statements if sql==
                        "SELECT room FROM org_agent_channels WHERE room=ANY(%s::bigint[])"],[([room],)])
                    self.assertEqual([args for sql,args in statements if sql==
                        "SELECT group_id,joined_after FROM org_chat_members WHERE group_id=ANY(%s::bigint[]) AND member_id=%s"],
                        [([room],"coordinator")])
                self.assertEqual(read("no-match-here")["items"],[])
                check.assert_not_called()
                access.assert_not_called()
                exact_stay()
                self.assertNotIn(before_text,[call.args[0] for call in compared.call_args_list])
                reads.reset_mock()
                self.assertEqual([r["id"] for r in read("zirconium")["items"]],[valid])
                exact_stay()
                self.assertEqual({(call.args[2],call.args[3],call.args[4]) for call in check.call_args_list},
                                 {(room,valid,after),(room,hidden,after)})
                self.assertFalse({call.args[3] for call in check.call_args_list}.intersection(unrelated))
            self.assertNotIn(before,{r["id"] for r in read("zirconium")["items"]})
            self.assertNotIn(hidden,{r["id"] for r in read("zirconium")["items"]})
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(valid,))
            self.assertEqual(read("zirconium")["items"],[])

    def test_opt_in_audience_prejoin_no_model_and_explicit_conclusion(self):
        room=self.create()
        self.assertEqual(self.ada.chat.get(room)["members"][0]["id"],self.ids["Ada"])
        self.assertTrue(self.ada.chat.get(room)["admin"])
        self.assertTrue(self.ada.chat.get(room)["owner_visible"])
        self.assertEqual(self.bob.chat.list()["items"],[])
        self.assertRaises(ValueError,self.bob.chat.get,room)
        self.assertRaises(ValueError,self.ada.chat.post,self.ada.chat.get(room),"No other recipient",operation="empty")
        offer=self.invite(room,self.ada,self.cam)
        invitations=self.cam.chat.invitations()["items"]
        self.assertEqual([v["id"] for v in invitations],[offer["invitation"]])
        page=self.cam.events()
        self.assertEqual([e["coordination"]["type"] for e in page["events"]],["channel.invited"])
        self.assertEqual(page["events"][0]["id"],offer["invitation"])
        self.assertEqual(self.bob.events()["events"],[])
        self.assertRaises(ValueError,self.lead.acknowledge_events,page["cursor"])
        # An ACK is not consent and no content can be read before acceptance.
        self.cam.acknowledge_events(page["cursor"])
        self.assertRaises(ValueError,self.cam.chat.get,room)
        self.cam.chat.accept(invitations[0],operation="accept")
        first=self.ada.chat.post(self.ada.chat.get(room),"First build evidence?",operation="first")["event_id"]
        self.assertEqual(self.texts(self.cam),["First build evidence?"])
        self.assertEqual(self.cam.inbox()["result"]["messages"],[])
        self.assertEqual(self.lead.events()["events"],[])
        with self.team.db() as db:
            self.assertEqual(org_peer_dialogue.read(db,"coordinator",self.team.now,
                dict(action="conversations",thread=f"group:{room}"))["items"],[])
            self.assertEqual(org_task_threads._messages(db,self.team.now,"coordinator",[first]),{})
            self.assertIn(first,org_task_threads._messages(db,self.team.now,"owner",[first]))
            self.assertFalse(db.table_exists("org_turns"))
        # The creator's manager and other group's subordinates do not acquire
        # this channel, but a later explicitly invited member can join.
        self.join(room,self.ada,self.bob,"bob")
        self.assertEqual(self.texts(self.bob),[])
        self.assertRaises(ValueError,self.bob.chat.post,self.bob.chat.get(room),"Prejoin reply",
                          operation="quote",reply_to=first)
        self.assertRaises(ValueError,self.ada.chat.post,self.ada.chat.get(room),"Old quote for new audience",
                          operation="leaky",reply_to=first)
        second=self.bob.chat.post(self.bob.chat.get(room),"New build passed.",operation="second")["event_id"]
        self.assertEqual(self.texts(self.bob),["New build passed."])
        self.assertEqual(self.dan.events()["events"],[])
        self.assertFalse(self.ada.chat.conclude(self.ada.chat.get(room),operation="vote-a")["concluded"])
        self.assertFalse(self.cam.chat.conclude(self.cam.chat.get(room),operation="vote-c")["concluded"])
        self.assertTrue(self.bob.chat.conclude(self.bob.chat.get(room),operation="vote-b")["concluded"])
        self.assertRaises(ValueError,self.bob.chat.post,self.bob.chat.get(room),"Closed",operation="closed")
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(unvalidated_fks(db))
        self.assertTrue(second>first)

    def test_native_conclusion_reopens_after_explicit_owner_restore(self):
        from studio import org_groups
        room=self.create()
        self.join(room,self.ada,self.bob)
        first=self.ada.chat.post(self.ada.chat.get(room),"Initial result.",operation="initial")["event_id"]
        start=self.ada.chat.get(room)
        self.assertFalse(self.ada.chat.conclude(start,operation="first-vote")["concluded"])
        final_view=self.bob.chat.get(room)
        closed=self.bob.chat.conclude(final_view,operation="final-vote")
        self.assertTrue(closed["concluded"])
        concluded=self.ada.chat.get(room)
        self.assertTrue(concluded["concluded"])
        with self.assertRaises(ValueError):
            self.ada.chat.post(concluded,"Before reopening.",operation="before-restore")
        self.assertTrue(self.owner_group(room,"archive_group")["archived"])
        archived=self.ada.chat.get(room)
        self.assertTrue(archived["archived"] and archived["concluded"])
        self.assertFalse(self.owner_group(room,"restore_group")["archived"])
        self.restart_workspace()
        restored=self.ada.chat.get(room)
        self.assertFalse(restored["archived"] or restored["concluded"])
        self.assertNotEqual(restored["audience"],archived["audience"])
        def facts():
            with self.team.db() as db:
                current=org_groups.groups(db,self.team.now,[room])[room]
                rows=[tuple(r) for r in db.execute(
                    "SELECT action,after_event FROM org_group_actions WHERE room=%s ORDER BY id",(room,))]
                return current["status"],current["last"],rows
        status,last,rows=facts()
        self.assertEqual(last,first)
        self.assertEqual(status["agreed"],0)
        self.assertFalse(status["concluded"] or status["restore_required"])
        self.assertEqual(rows,[(a,first) for a in ("agreed","agreed","concluded","archived","restored")])
        with self.assertRaises(ValueError):
            self.ada.chat.post(concluded,"Old audience.",operation="stale")
        with self.assertRaises(ValueError):
            self.cam.chat.get(room)
        self.assertEqual(self.bob.chat.conclude(final_view,operation="final-vote"),closed)
        self.assertEqual(self.bob.chat.receipt("final-vote"),closed)
        self.assertEqual(facts(),(status,last,rows))
        latest=self.bob.chat.post(self.bob.chat.get(room),"New result.",operation="restored")["event_id"]
        self.assertGreater(latest,first)
        self.assertEqual(self.texts(self.ada),["Initial result.","New result."])
        self.assertFalse(self.ada.chat.conclude(self.ada.chat.get(room),operation="second-vote")["concluded"])
        self.assertTrue(self.bob.chat.conclude(self.bob.chat.get(room),operation="second-final")["concluded"])
        # Another owner restore permits a new deliberate agreement round
        # even if the participants choose to conclude the same last post.
        self.owner_group(room,"archive_group")
        self.owner_group(room,"restore_group")
        self.assertFalse(self.ada.chat.conclude(self.ada.chat.get(room),operation="third-vote")["concluded"])
        self.assertTrue(self.bob.chat.conclude(self.bob.chat.get(room),operation="third-final")["concluded"])
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_turns"))

    def test_native_partial_agreement_survives_administrative_restore(self):
        from studio import org_groups
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.ada.chat.post(self.ada.chat.get(room),"One pending vote.",operation="initial")
        initial=self.ada.chat.get(room)
        vote=self.ada.chat.conclude(initial,operation="partial")
        self.assertFalse(vote["concluded"])
        stale=self.bob.chat.get(room)
        self.owner_group(room,"archive_group")
        self.owner_group(room,"restore_group")
        current=self.bob.chat.get(room)
        self.assertFalse(current["concluded"] or current["archived"])
        with self.team.db() as db:
            status=org_groups.groups(db,self.team.now,[room])[room]["status"]
            self.assertEqual((status["agreed"],status["total"]),(1,2))
        self.assertEqual(self.ada.chat.conclude(initial,operation="partial"),vote)
        with self.assertRaises(ValueError):
            self.bob.chat.conclude(stale,operation="old-view")
        self.assertTrue(self.bob.chat.conclude(current,operation="current-vote")["concluded"])

    def test_replay_receipts_stale_audiences_and_rejoin(self):
        room=self.create()
        self.join(room,self.ada,self.bob)
        before=self.bob.chat.get(room)
        def lost(packet):
            self.team.exchange(packet)
            raise TimeoutError
        path=self.bob.path
        lost_client=sdk.Client(path,lost)
        with self.assertRaises(TimeoutError):
            lost_client.chat.post(before,"One ordinary post.",operation="post")
        cold=sdk.Client(path,self.team.exchange)
        receipt=cold.chat.receipt("post")
        self.assertEqual(cold.chat.post(before,"One ordinary post.",operation="post"),receipt)
        self.assertRaises(ValueError,cold.chat.post,before,"Changed body",operation="post")
        oldpage=cold.events()
        self.assertIn("One ordinary post.",self.texts(self.ada))
        self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="remove")
        self.assertRaises(ValueError,cold.chat.get,room)
        self.assertEqual(self.texts(cold),[])
        self.assertEqual(cold.chat.receipt("post"),receipt)
        self.assertEqual(cold.chat.post(before,"One ordinary post.",operation="post"),receipt)
        self.assertRaises(ValueError,cold.chat.post,before,"Another post",operation="new")
        # The exact original page has already been received locally. Its ACK
        # remains valid, but replay cannot reveal past channel content.
        cold.acknowledge_events(oldpage["cursor"])
        self.assertEqual([e["coordination"]["facts"]["action"] for e in self.typed(cold)],["removed"])
        self.join(room,self.ada,cold,"reinvite")
        self.assertEqual(self.texts(cold),[])
        self.assertRaises(ValueError,cold.chat.post,before,"Stale old stay",operation="stale")
        self.assertEqual([e["coordination"]["facts"]["action"] for e in self.typed(cold)],["added"])

    def test_decline_withdraw_expiry_changed_role_and_original_creator_authority(self):
        room=self.create()
        pending=self.invite(room,self.ada,self.cam)
        saved=self.cam.chat.invitations()["items"][0]
        self.cam.chat.decline(saved["id"],operation="decline")
        self.assertEqual(self.cam.chat.invitations()["items"],[])
        self.assertRaises(ValueError,self.cam.chat.accept,saved,operation="late")
        self.assertEqual(self.cam.chat.receipt("decline")["state"],"declined")
        next_offer=self.invite(room,self.ada,self.cam,"next")
        self.ada.chat.withdraw(next_offer["invitation"],operation="withdraw")
        self.assertEqual([e["coordination"]["facts"]["state"] for e in self.typed(self.cam)],["declined","withdrawn"])
        self.assertEqual([e["coordination"]["facts"]["state"] for e in self.typed(self.ada)
                          if e["coordination"]["type"]=="channel.invitation_state"],["declined","withdrawn"])
        self.assertEqual(self.bob.events()["events"],[])
        self.invite(room,self.ada,self.cam,"role")
        stale=self.cam.chat.invitations()["items"][0]
        with self.team.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE id=%s",(self.ids["Cam"],))
        self.assertRaises(ValueError,self.cam.chat.accept,stale,operation="stale-role")
        self.assertFalse(self.cam.chat.invitations()["items"])
        self.invite(room,self.ada,self.cam,"expire")
        stale=self.cam.chat.invitations()["items"][0]
        self.team.now=stale["expires"]
        self.assertRaises(ValueError,self.cam.chat.accept,stale,operation="expired")
        self.join(room,self.ada,self.bob,"join")
        self.assertFalse(self.bob.chat.get(room)["admin"])
        self.assertRaises(ValueError,self.bob.chat.invite,self.bob.chat.get(room),self.contact(self.bob,self.ada),
                          operation="not-admin")
        self.ada.chat.leave(self.ada.chat.get(room),operation="leave")
        # Owner removal authority is retained, but direct owner add cannot
        # bypass the opt-in path or recreate the original creator's admin.
        latest=self.bob.chat.get(room)["revision"]
        with self.team.db() as db:
            self.assertRaises(ValueError,org_chat.change,db,self.team.now,
                              dict(action="add_group",group_id=room,revision=latest,
                                   members=[self.ids["Ada"]]))
        self.assertRaises(ValueError,self.ada.chat.get,room)

    def test_invitations_follow_live_audience_and_sharing_receipts(self):
        room=self.create()
        self.invite(room,self.ada,self.bob)
        stale=self.bob.chat.invitations()["items"][0]
        self.join(room,self.ada,self.cam,"cam")
        self.assertRaises(ValueError,self.bob.chat.accept,stale,operation="old-audience")
        # The outstanding invitation can be reviewed against the new audience,
        # rather than silently accepted or prematurely invalidated.
        fresh=self.bob.chat.invitations()["items"][0]
        self.assertNotEqual(stale["channel"]["audience"],fresh["channel"]["audience"])
        self.bob.chat.accept(fresh,operation="fresh")
        good=self.bob.chat.get(room)
        receipt=self.bob.chat.post(good,"A report.",operation="publish")
        self.team.share(False)
        self.assertEqual(self.bob.chat.receipt("publish"),receipt)
        self.assertRaises(ValueError,self.bob.chat.post,good,"New post",operation="blocked")
        replay=self.bob.events()
        self.assertTrue(any(e["text"]=="A report." for e in replay["events"]))
        # Current membership communication can be replayed; the obsolete
        # work grant still cannot authorize a new post or invitation.
        self.assertFalse(any(e.get("coordination",{}).get("type") in ("channel.invited","channel.mention","work.lease")
                             for e in replay["events"]))
        self.team.share(True)
        self.assertRaises(ValueError,self.bob.chat.post,good,"Stale scope",operation="old")
        self.assertEqual(self.bob.chat.post(good,"A report.",operation="publish"),receipt)


class Channels(Scenarios,TestCase):
    def setUp(self):
        super().setUp()
        self.ws=self.team.path
        self.pool=self.ws.pool
        self.hints=self.enterContext(patch.object(cloud_updates,"publish"))

    def restart_workspace(self):
        self.team.path=self.team.service.swarm.db_path=reopen(self.ws)
        self.ws=self.team.path

    def test_exact_coordination_stamps_reuse_only_this_current_recipient_stay(self):
        from studio import org_agent_chat, org_coord_events
        room=self.create()
        self.join(room,self.ada,self.bob)
        actor=self.ids["Bob"]
        def emit(count):
            with self.team.db() as db:
                applicant=db.execute("SELECT id FROM org_arrivals WHERE member=%s AND state='placed'",
                                     (actor,)).fetchone()[0]
                pin=org_agent_chat._stay(db,room,actor)
                self.assertTrue(pin)
                revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                # Bulk equivalent of already committed channel facts for this
                # one recipient stay: no model, new membership or receipt slot.
                return [org_coord_events.emit(db,self.team.now,self.ids["Ada"],"channel.agreement",
                    f"group:{room}",revision,dict(concluded=bool(i%2)),{applicant:pin}) for i in range(count)]
        ids=emit(32)
        visible=org_coord_events.visible
        def scalar(*args,**kwargs):
            kwargs.pop("_channel_memo",None)
            return visible(*args,**kwargs)
        with patch.object(org_coord_events,"visible",side_effect=scalar):
            expected=self.bob.event_stamps(ids)
            page=self.bob.events(after=ids[0]-1,limit=20)
        self.assertEqual(set(expected),set(ids))
        with patch.object(org_agent_chat,"_placed",wraps=org_agent_chat._placed) as placements, \
             patch.object(org_agent_chat,"_stay",wraps=org_agent_chat._stay) as stays:
            self.assertEqual(self.bob.event_stamps(ids),expected)
            self.assertEqual((placements.call_count,stays.call_count),(1,1))
        self.assertEqual(self.bob.events(after=ids[0]-1,limit=20),page)
        # The next signed check is independently current. Removing and
        # rejoining never makes an old audience pin usable again.
        self.ada.chat.remove(self.ada.chat.get(room),actor,operation="coord-memo-remove")
        self.assertEqual(self.bob.event_stamps(ids),{})
        self.join(room,self.ada,self.bob,"coord-memo-rejoin")
        self.assertEqual(self.bob.event_stamps(ids),{})
        fresh=emit(1)
        self.assertEqual(set(self.bob.event_stamps(ids+fresh)),set(fresh))

    def test_exact_event_stamps_read_one_snapshot_during_concurrent_withdrawal(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from studio import org_agent_history
        room=self.create()
        self.join(room,self.ada,self.bob)
        first=self.ada.chat.post(self.ada.chat.get(room),"Shared before withdrawal.",operation="first")["event_id"]
        with self.team.db() as db:
            second=store.event(db,self.team.now,"owner","message","Independent","Still visible.",
                               peer=self.ids["Bob"],notify=True)
        expected=self.bob.event_stamps([first,second])
        self.assertEqual(set(expected),{first,second})
        from studio import agent_messages
        cursor=agent_messages.observations(self.bob)["acknowledged"]
        entered,writing=threading.Event(),threading.Event()
        original=org_agent_history._items
        checkout=self.ws.org_database
        def items(db,now,params,names,terms,**kwargs):
            for item in original(db,now,params,names,terms,**kwargs):
                if params.get("ids") and item["id"]==first and not entered.is_set():
                    entered.set()
                    self.assertTrue(writing.wait(5))
                yield item
        def entering(write=False,**options):
            if write and entered.is_set():
                writing.set()
            return checkout(write=write,**options)
        def withdraw():
            self.assertTrue(entered.wait(5))
            return self.ada.chat.remove(self.ada.chat.get(room),self.ids["Bob"],operation="withdraw")
        with patch.object(org_agent_history,"_items",side_effect=items), \
                patch.object(self.ws,"org_database",side_effect=entering), ThreadPoolExecutor(2) as executor:
            reader=executor.submit(self.bob.event_stamps,[first,second])
            writer=executor.submit(withdraw)
            self.assertEqual(reader.result(timeout=10),expected)
            writer.result(timeout=10)
        self.assertEqual(self.bob.event_stamps([first,second]),{second:expected[second]})
        # Neither digest-only read acknowledged or advanced ordinary replay.
        self.assertEqual(agent_messages.observations(self.bob)["acknowledged"],cursor)
        replay={e["id"] for e in self.bob.events()["events"]}
        self.assertIn(second,replay)
        self.assertNotIn(first,replay)

    def test_invitation_hints_only_for_exact_recipient_and_no_replay(self):
        room=self.create()
        self.hints.reset_mock()
        channel=self.ada.chat.get(room)
        contact=self.contact(self.ada,self.bob)
        self.hints.assert_not_called()
        receipt=self.ada.chat.invite(channel,contact,operation="hint")
        self.hints.assert_called_once()
        _,namespace,area,members=self.hints.call_args.args
        self.assertEqual((namespace,area,members),(self.ws.record_namespace,"chat",{self.ids["Bob"]:"chat"}))
        self.hints.reset_mock()
        self.assertEqual(self.ada.chat.invite(channel,contact,operation="hint"),receipt)
        self.bob.events()
        self.hints.assert_not_called()
        invitation=self.bob.chat.invitations()["items"][0]
        self.bob.chat.accept(invitation,operation="join")
        self.hints.assert_called_once()
        _,_,area,members=self.hints.call_args.args
        self.assertEqual((area,members),("chat",{self.ids["Ada"]:"chat",self.ids["Bob"]:"chat"}))

    def test_interactive_callback_hints_only_recipient_and_no_owner_aggregation(self):
        from studio import org_updates
        from types import SimpleNamespace
        room=self.create()
        self.join(room,self.ada,self.bob)
        self.join(room,self.ada,self.cam,"cam")
        self.hints.reset_mock()
        key=self.ada.chat.interactive(self.ada.chat.get(room),self.attachment(),operation="card")["event_id"]
        self.hints.assert_called_once()
        self.assertEqual(self.hints.call_args.args[2:],("chat",{self.ids["Bob"]:"chat",self.ids["Cam"]:"chat"}))
        self.hints.reset_mock()
        card=self.bob.chat.card(key)
        with patch.object(org_updates,"time",SimpleNamespace(time=lambda:self.team.now)):
            self.bob.chat.respond(card,"choose",dict(note="Private",count=0),operation="button")
        self.hints.assert_called_once()
        self.assertEqual(self.hints.call_args.args[2:],("",{self.ids["Ada"]:"chat"}))
        self.hints.reset_mock()
        self.bob.chat.respond(card,"choose",dict(note="Private",count=0),operation="button")
        self.hints.assert_not_called()

    def test_card_response_hints_use_only_current_receiving_author_scope(self):
        from types import SimpleNamespace
        from studio import org_coord_events as coord, org_updates
        room=self.create()
        self.join(room,self.ada,self.bob,"hint-scope-bob")
        self.join(room,self.ada,self.cam,"hint-scope-cam")
        group=self._callback_scope_group_card(room,"hint-scope-card")
        _,dm=self._callback_scope_dm_card()
        expected=self.ids["Bob"]
        original=coord.recipients
        observed=[]
        def recipients(db,now,event,placed):
            with patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as roster:
                result=list(original(db,now,event,placed))
            roster.assert_not_called()
            observed.append(event)
            self.assertEqual(result,[expected])
            yield from result
        for response in (lambda:self._callback_scope_group_responses([group],self.cam,1),
                         lambda:self._callback_scope_dm_responses(dm,1)):
            self.hints.reset_mock()
            with patch.object(org_updates,"time",SimpleNamespace(time=lambda:self.team.now)), \
                    patch.object(coord,"recipients",side_effect=recipients):
                response()
            self.hints.assert_called_once()
            self.assertEqual(self.hints.call_args.args[2:],("",{expected:"chat"}))
        self.assertEqual(len(set(observed)),2)
        self.assertEqual(len(observed),2)
        self.assertEqual(set(self.bob.event_stamps(observed)),set(observed))
        self.assertEqual(self.cam.event_stamps(observed),{})

    def test_native_prejoin_branch_never_hints_new_agent_or_human_stay(self):
        from types import SimpleNamespace
        from studio import org_people,org_updates
        room=self.create()
        self.join(room,self.ada,self.bob)
        root=self.ada.chat.post(self.ada.chat.get(room),"Earlier root.",operation="initial")["event_id"]
        self.join(room,self.ada,self.cam,"cam")
        with self.team.db() as db:
            rev=db.execute(
                "SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            human=org_people.change(db,self.team.now,dict(action="add",group_id=room,revision=rev,
                     email="pat@example.org",name="Pat Person"),owner="owner@example.org")["id"]
        self.hints.reset_mock()
        with patch.object(org_updates,"time",SimpleNamespace(time=lambda:self.team.now)):
            with self.team.db() as db:
                rev=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
                child=org_chat.post(db,self.team.now,dict(group_id=room,revision=rev,body="Later child.",
                                           reply_to=root),answer=True)["event_id"]
            self.hints.assert_called_once()
            self.assertEqual(self.hints.call_args.args[2:],("chat",{
                self.ids["Ada"]:"chat",self.ids["Bob"]:"chat"}))
            self.hints.reset_mock()
            with self.team.db() as db:
                org_chat.post(db,self.team.now,dict(group_id=room,revision=rev,body="Current root."),answer=True)
            self.hints.assert_called_once()
            self.assertEqual(self.hints.call_args.args[2:],("chat",{
                self.ids["Ada"]:"chat",self.ids["Bob"]:"chat",self.ids["Cam"]:"chat",human:"chat"}))
        self.assertNotIn(child,[e["id"] for e in self.cam.events(after=0)["events"]])

    def _callback_scope_dm_card(self):
        q=self
        with q.team.db() as db:
            parent=store.event(db,q.team.now,"owner","message","Callback review","Choose the next item.",
                               peer=self.ids["Bob"],notify=True)
        msg=next(m for m in self.bob.inbox()["result"]["messages"] if m["id"]==parent)
        body={k:v for k,v in q.attachment("Bob").items() if k in ("title","text","data","actions")}
        event=self.bob.reply(parent,source=msg["source"],attachment=body,reply_card=msg["reply_card"])["result"]["event"]
        return parent,event

    def _callback_scope_dm_responses(self,key,count):
        q=self
        with q.team.db() as db:
            owner=org_app_chat._View(db,q.team.now,None,"owner").exact(key)
            self.assertTrue(owner["can_respond"])
            for i in range(count):
                result=org_app_chat.dispatch(db,q.team.now,None,"owner",
                    dict(action="respond",event=key,stamp=owner["stamp"],button="choose",
                         values=dict(note=f"Private choice {i}",count=0),request_id=f"callback_scope_dm_{i}"))
                self.assertEqual(result,dict(event=key,submitted=True))

    def _callback_scope_group_card(self,room,operation):
        return self.bob.chat.interactive(self.bob.chat.get(room),self.attachment("Bob"),
                                         operation=operation)["event_id"]

    def _callback_scope_group_responses(self,keys,agent,count):
        for key in keys:
            card=agent.chat.card(key)
            self.assertTrue(card["can_respond"])
            for i in range(count):
                agent.chat.respond(card,"choose",dict(note=f"Group choice {i}",count=0),
                                   operation=f"callback-scope-group-{key}-{i}")

    def _callback_scope_measured(self,read,*,label):
        full_rows=[]
        callback_rows=[]
        original_roster=org_peer_access._full_roster
        original_visible=org_interactive.event_visible
        def full(*args,**kwargs):
            roster=original_roster(*args,**kwargs)
            full_rows.append(len(roster[0]))
            return roster
        def visible(*args,**kwargs):
            before=len(full_rows)
            scope=kwargs.get("scope")
            answer=original_visible(*args,**kwargs)
            callback_rows.append(dict(current=bool(answer),narrow=scope.narrow if scope is not None else None,
                                      whole_reads=len(full_rows)-before))
            return answer
        with patch.object(org_peer_access,"_full_roster",side_effect=full), \
                patch.object(org_interactive,"event_visible",side_effect=visible), measure_reads() as work:
            page=read()
        metrics=dict(label=label,queries=len(work.statements),blocks=work.blocks,
                     whole_reads=len(full_rows),whole_rows=sum(full_rows),callbacks=callback_rows)
        print("CALLBACK_SCOPE_MEASURE",json.dumps(metrics),flush=True)
        self.assertEqual(len(callback_rows),9)
        self.assertTrue(all(r["current"] for r in callback_rows))
        # Neither the callback nor its enclosing replay needs unrelated
        # active roster rows for these exact receiving-author sources.
        self.assertEqual(full_rows,[],metrics)
        self.assertTrue(all(r["narrow"] and r["whole_reads"]==0 for r in callback_rows),metrics)
        return page,metrics

    def test_signed_callback_replay_sparse_dense_and_original_source_lifecycle(self):
        q=self
        room=q.create()
        q.join(room,q.ada,self.bob,"callback-scope-bob")
        q.join(room,q.ada,q.cam,"callback-scope-cam")
        keys=[self._callback_scope_group_card(room,f"callback-card-{i}") for i in range(2)]
        parent,dm=self._callback_scope_dm_card()
        after=dm
        self._callback_scope_group_responses(keys,q.cam,3)
        self._callback_scope_dm_responses(dm,3)
        sparse,small=self._callback_scope_measured(lambda:self.bob.events(after=after,limit=20),label="sparse_page")
        events=sparse["events"]
        self.assertEqual([e["coordination"]["object"] for e in events],
                         [f"card:{key}" for key in keys for _ in range(3)]+[f"card:{dm}"]*3)
        ids=[e["id"] for e in events]
        group_ids,dm_ids=ids[:6],ids[6:]
        self.assertTrue(all(e["coordination"]["facts"]["values"]["count"]==0 for e in events))
        self.assertTrue(all(e["coordination"]["facts"]["values"]["note"]==f"Group choice {i}"
                            for i,e in zip([0,1,2]*2,events[:6])))
        self.assertTrue(all(e["coordination"]["facts"]["values"]["note"]==f"Private choice {i}"
                            for i,e in enumerate(events[6:])))
        stamps,small_stamps=self._callback_scope_measured(lambda:self.bob.event_stamps(ids),label="sparse_stamps")
        self.assertEqual(set(stamps),set(ids))
        for peer in (q.ada,q.cam,q.lead):
            self.assertEqual(peer.event_stamps(ids),{})
        # Same established synthetic live-roster population as the adjacent
        # native signed channel get/list scaling witnesses. No extra actors
        # are in either original group or the private author/owner exchange.
        count=1000
        with q.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'callback-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(1,%s) i""",(count,))
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                SELECT %s,'placed','callback-scale-'||i,'callback-scale-'||i,'old',1,
                    'callback-scale-'||i,'key-'||i FROM generate_series(1,%s) i""",(q.team.batch,count))
            db.execute("ANALYZE org_members,org_arrivals")
        dense,large=self._callback_scope_measured(lambda:self.bob.events(after=after,limit=20),label="dense_page")
        dense_stamps,large_stamps=self._callback_scope_measured(lambda:self.bob.event_stamps(ids),label="dense_stamps")
        self.assertEqual(dense,sparse)
        self.assertEqual(dense_stamps,stamps)
        self.assertLess(large["blocks"],2*small["blocks"],(small,large))
        self.assertLess(large_stamps["blocks"],2*small_stamps["blocks"],(small_stamps,large_stamps))
        print("CALLBACK_SCOPE_EXACT_PARITY",json.dumps(dict(ids=ids,dense=count,
                         sparse_blocks=[small["blocks"],small_stamps["blocks"]],
                         dense_blocks=[large["blocks"],large_stamps["blocks"]])),flush=True)
        # Sender departure, archive and form expiry do not unsend the
        # already committed response to its still-current receiving author.
        q.cam.chat.leave(q.cam.chat.get(room),operation="callback-scope-sender-leave")
        q.owner_group(room,"archive_group")
        q.team.now+=3601
        self.assertEqual(self.bob.event_stamps(ids),stamps)
        q.owner_group(room,"restore_group")
        # Losing the receiving author's exact stay does retire group callbacks.
        q.ada.chat.remove(q.ada.chat.get(room),self.ids["Bob"],operation="callback-scope-receiver-remove")
        self.assertEqual(self.bob.event_stamps(ids),{k:stamps[k] for k in dm_ids})
        # The unrelated dense roster now spans contact pages. Select the
        # exact current recipient, not the first default contact page.
        contact,=q.ada.chat.contacts(ids=[self.ids["Bob"]])["items"]
        self.assertEqual(contact["id"],self.ids["Bob"])
        joined=q.ada.chat.invite(q.ada.chat.get(room),contact,operation="callback-scope-receiver-return")
        invitation=next(x for x in self.bob.chat.invitations()["items"] if x["id"]==joined["invitation"])
        self.bob.chat.accept(invitation,operation="callback-scope-receiver-return-accept")
        self.assertEqual(self.bob.event_stamps(ids),{k:stamps[k] for k in dm_ids})
        # Owner correction retires the exact original private source.
        with q.team.db() as db:
            correction=store.event(db,q.team.now,"owner","message","Correction","Do not choose.",
                                    peer=self.ids["Bob"],notify=True)
            org_chat_sources.add(db,q.team.now,"owner",correction,parent)
        self.assertEqual(self.bob.event_stamps(ids),{})

    def test_current_receiver_role_and_invitation_boundaries(self):
        q=self
        room=q.create()
        q.join(room,q.ada,self.bob,"callback-scope-role-bob")
        key=self._callback_scope_group_card(room,"callback-role-original")
        self._callback_scope_group_responses([key],q.ada,1)
        event,=[e["id"] for e in q.callbacks(self.bob) if e["coordination"]["object"]==f"card:{key}"]
        # create() is deliberately idempotent with a fixed operation key;
        # a distinct genuine room needs its own title and operation.
        other=q.ada.chat.create("Second callback invitation",operation="callback-scope-invite-room")["group_id"]
        self.assertNotEqual(other,room)
        invite=q.invite(other,q.ada,self.bob,"callback-scope-invite")["invitation"]
        exact=self.bob.event_stamps([event,invite])
        self.assertEqual(set(exact),{event,invite})
        self.assertEqual(q.cam.event_stamps([event,invite]),{})
        # A fresh unrelated colleague role does not change this source.
        with q.team.db() as db:
            db.execute("UPDATE org_members SET role='Changed unrelated role' WHERE id=%s",(q.ids["Dan"],))
        self.assertEqual(self.bob.event_stamps([event,invite]),exact)
        # The actual receiving author's role generation is part of both
        # original current grants. Restoring the spelling cannot revive them.
        with q.team.db() as db:
            role=store.member(db,self.ids["Bob"])["role"]
            db.execute("UPDATE org_members SET role='New receiver role' WHERE id=%s",(self.ids["Bob"],))
        self.assertEqual(self.bob.event_stamps([event,invite]),{})
        with q.team.db() as db:
            db.execute("UPDATE org_members SET role=%s WHERE id=%s",(role,self.ids["Bob"]))
        self.assertEqual(self.bob.event_stamps([event,invite]),{})
        new=self._callback_scope_group_card(room,"callback-role-current")
        self._callback_scope_group_responses([new],q.ada,1)
        fresh,=[e["id"] for e in q.callbacks(self.bob) if e["coordination"]["object"]==f"card:{new}"]
        self.assertEqual(set(self.bob.event_stamps([event,invite,fresh])),{fresh})
        q.team.share(False)
        self.assertEqual(self.bob.event_stamps([event,invite,fresh]),{})
        q.team.share(True)
        self.assertEqual(self.bob.event_stamps([event,invite,fresh]),{})

    def _pair_history_post(self):
        q=self
        originals=[]
        others=[]
        def acknowledge(recipient,event):
            # A non-reply message is still unread until its actual receiving
            # actor settles the exact signed source. The normal backlog
            # fence cannot be bypassed by needs_reply=False.
            msg=next(item for item in recipient.inbox()["result"]["messages"] if item["id"]==event)
            self.assertFalse(msg["can_reply"])
            receipt=recipient.acknowledge(event,source=msg["source"])["result"]
            self.assertEqual(receipt["event"],event)
        for i in range(10):
            sender,recipient,target=(q.bob,q.ada,self.ids["Ada"]) if i%2==0 else (q.ada,q.bob,self.ids["Bob"])
            receipt=sender.post(target,f"Pair check {i}.",operation=f"pair-history-{i}",needs_reply=False)["result"]
            originals.append(receipt["event"])
            acknowledge(recipient,receipt["event"])
        changed=q.bob.post(self.ids["Ada"],"Pair check corrected.",supersedes=originals[0],
                           operation="pair-history-corrected",needs_reply=False)["result"]["event"]
        acknowledge(q.ada,changed)
        others.append(q.bob.post(q.ids["Dan"],"Pair check unrelated.",operation="pair-history-foreign")["result"]["event"])
        return originals,changed,others

    def _pair_history_pages(self):
        q=self
        pages=[]
        before=0
        while True:
            page=q.bob.history("pair",person=self.ids["Ada"],limit=4,before=before)
            pages.append(page)
            if not page["before"]:
                break
            self.assertTrue(not before or page["before"]<before)
            before=page["before"]
            self.assertLess(len(pages),5)
        return dict(pages=pages,
                    sent=q.bob.history("pair",person=self.ids["Ada"],direction="sent",limit=20),
                    received=q.bob.history("pair",person=self.ids["Ada"],direction="received",limit=20))

    def _pair_history_measured(self,read,label):
        full_names=[]
        pair_names=[]
        all_names=history._names
        selected=history._pair_names
        def names(*args,**kwargs):
            result=all_names(*args,**kwargs)
            if kwargs.get("ids") is None:
                full_names.append(len(result))
            return result
        def pair(*args,**kwargs):
            result=selected(*args,**kwargs)
            pair_names.append(set(result))
            return result
        with patch.object(history,"_names",side_effect=names), \
                patch.object(history,"_pair_names",side_effect=pair), measure_reads() as work:
            page=read()
        counts=dict(label=label,queries=len(work.statements),blocks=work.blocks,
                    full_reads=len(full_names),full_names=sum(full_names),selected=[len(n) for n in pair_names])
        print("PAIR_HISTORY_SCOPE_MEASURE",json.dumps(counts),flush=True)
        self.assertEqual(full_names,[],counts)
        self.assertEqual(len(pair_names),len(page["pages"])+2)
        self.assertTrue(all(n=={"owner",self.ids["Bob"],self.ids["Ada"]} for n in pair_names),pair_names)
        return page,counts

    def _pair_history_add_roster(self,start,end):
        q=self
        with q.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'history-pair-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(%s::integer,%s::integer) i""",(start,end))
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                SELECT %s,'placed','history-pair-scale-'||i,'history-pair-scale-'||i,'old',1,
                    'history-pair-scale-'||i,'key-'||i FROM generate_series(%s::integer,%s::integer) i""",(q.team.batch,start,end))
            if start==1:
                # A display label can equal another member's opaque ID;
                # exact current identity must still select that peer.
                db.execute("UPDATE org_members SET name=%s WHERE id='history-pair-scale-1'",(self.ids["Ada"],))
            db.execute("ANALYZE org_members,org_arrivals")

    def test_exact_signed_pair_pages_sparse_1000_4096_and_reference_parity(self):
        q=self
        originals,changed,others=self._pair_history_post()
        with q.team.db() as db:
            owner=store.event(db,q.team.now,"owner","message","Owner context","Owner note.",
                              peer=self.ids["Bob"],notify=True)
        room=q.create()
        q.join(room,q.ada,q.bob,"history-pair-group")
        group=q.ada.chat.post(q.ada.chat.get(room),"Group note.",operation="history-pair-group-note")["event_id"]
        owner_page=q.bob.history(person="owner",limit=20)
        group_page=q.bob.history(person="Ada",group=str(room),limit=20)
        self.assertIn(owner,{r["id"] for r in owner_page["items"]})
        with store.database(q.team.path) as db:
            direct=history.page(db,q.team.now,self.ids["Bob"],"",direct_only=True,limit=20,wire=True)
        self.assertEqual(direct,owner_page)
        self.assertIn(group,{r["id"] for r in group_page["items"]})
        sparse,small=self._pair_history_measured(self._pair_history_pages,"sparse")
        pages=sparse["pages"]
        records=[item for page in pages for item in page["items"]]
        self.assertEqual([r["id"] for r in records],list(reversed([*originals,changed])))
        self.assertEqual([r["id"] for r in sparse["sent"]["items"]],list(reversed([*originals[::2],changed])))
        self.assertEqual([r["id"] for r in sparse["received"]["items"]],list(reversed(originals[1::2])))
        self.assertTrue(all(r["thread"]==org_chat.pair(self.ids["Bob"],self.ids["Ada"]) for r in records))
        self.assertTrue(all(r["name"]==("Bob" if r["sender"]==self.ids["Bob"] else "Ada") for r in records))
        by_id={r["id"]:r for r in records}
        self.assertEqual(by_id[originals[0]]["superseded_by"],changed)
        self.assertEqual(by_id[changed]["supersedes"],originals[0])
        self.assertFalse(set(others)&set(by_id))
        self.assertEqual(q.bob.history("pair",person="Ada",limit=4),pages[0])
        self.assertEqual(q.bob.history("pair",person="not-a-current-name",limit=4),dict(items=[],before=0))
        self._pair_history_add_roster(1,1000)
        medium,work1000=self._pair_history_measured(self._pair_history_pages,"1000")
        self.assertEqual(medium,sparse)
        self._pair_history_add_roster(1001,4096)
        dense,work4096=self._pair_history_measured(self._pair_history_pages,"4096")
        self.assertEqual(dense,sparse)
        self.assertLess(work1000["blocks"],2*small["blocks"],(small,work1000))
        self.assertLess(work4096["blocks"],2*small["blocks"],(small,work4096))
        self.assertEqual(q.bob.history("pair",person="Ada",limit=4),pages[0])
        self.assertEqual(q.bob.history(person="owner",limit=20),owner_page)
        self.assertEqual(q.bob.history(person="Ada",group=str(room),limit=20),group_page)
        print("PAIR_HISTORY_SCOPE_PARITY",json.dumps(dict(ids=list(by_id),blocks=[small["blocks"],work1000["blocks"],work4096["blocks"]],
                     names=[small["full_names"],work1000["full_names"],work4096["full_names"]])),flush=True)

    def test_retired_reader_unknown_and_ambiguity_fallback(self):
        q=self
        dan,cam=q.ids["Dan"],q.ids["Cam"]
        dan_event=q.bob.post(dan,"Current colleague note.",operation="pair-history-reader")["result"]["event"]
        cam_event=q.bob.post(cam,"Current colleague note.",operation="pair-history-retired")["result"]["event"]
        self.assertEqual([r["id"] for r in q.bob.history(person=dan)["items"]],[dan_event])
        self.assertEqual([r["id"] for r in q.bob.history(person=cam)["items"]],[cam_event])
        with q.team.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(dan,))
        self.assertEqual(q.bob.history(person=dan),dict(items=[],before=0))
        self.assertEqual(q.bob.history(person="Dan"),dict(items=[],before=0))
        # An unavailable literal ID may still be a different active
        # colleague's display label. Preserve full-name fallback.
        active_event=q.ada.post(self.ids["Bob"],"Current reporting colleague.",operation="pair-history-fallback")["result"]["event"]
        with q.team.db() as db:
            db.execute("UPDATE org_members SET name=%s WHERE id=%s",(dan,self.ids["Ada"]))
        fallback=q.bob.history(person=dan)["items"]
        self.assertEqual([r["id"] for r in fallback],[active_event])
        self.assertEqual(fallback[0]["name"],dan)
        with q.team.db() as db:
            store.retire(db,q.team.now,store.member(db,cam),"Retired.",False,owner=True)
        for selector in (cam,"Cam","unknown-person"):
            self.assertEqual(q.bob.history(person=selector),dict(items=[],before=0))
        with q.team.db() as db:
            db.execute("UPDATE org_members SET name=%s WHERE id=%s",(cam,self.ids["Ada"]))
        fallback=q.bob.history(person=cam)["items"]
        self.assertEqual([r["id"] for r in fallback],[active_event])
        self.assertEqual(fallback[0]["name"],cam)
        # Current roster allocation normally reserves unique name keys.
        # Preserve the resolver's defensive ambiguity and exact ID rule
        # without creating an impossible duplicate current placement.
        self.assertIsNone(history._resolve("Shared",{"a":"Shared","b":"shared"}))
        self.assertEqual(history._resolve("a",{"a":"Exact current ID","b":"a"}),"a")

    def _group_history_add_person(self,email,name):
        with self.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(self._group_history_room,)).fetchone()[0]
            return org_people.change(db,self.team.now,dict(action="add",group_id=self._group_history_room,revision=revision,
                        email=email,name=name),owner="owner@example.invalid")["id"]

    def _group_history_human_post(self,actor,key,body):
        with self.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(self._group_history_room,)).fetchone()[0]
            return org_people_chat.post(db,self.team.now,actor,dict(group_id=self._group_history_room,revision=revision,
                        body=body,request_id=key))["event_id"]

    def _group_history_read(self,**kw):
        return self.bob.history(group=str(self._group_history_room),**kw)

    def _group_history_add_roster(self,start,end):
        with self.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'history-group-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(%s::integer,%s::integer) i""",(start,end))
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                SELECT %s,'placed','history-group-scale-'||i,'history-group-scale-'||i,'old',1,
                    'history-group-scale-'||i,'key-'||i FROM generate_series(%s::integer,%s::integer) i""",(self.team.batch,start,end))
            db.execute("ANALYZE org_members,org_arrivals")

    def _group_history_pages(self):
        pages=[]
        before=0
        while True:
            page=self._group_history_read(limit=3,before=before)
            pages.append(page)
            if not page["before"]:
                break
            self.assertTrue(not before or page["before"]<before)
            before=page["before"]
            self.assertLess(len(pages),8)
        q=self
        return dict(pages=pages,sent=self._group_history_read(direction="sent",limit=20),
                    received=self._group_history_read(direction="received",limit=20),
                    current=self._group_history_read(person=q.ids["Ada"],limit=20),
                    former=self._group_history_read(person=q.ids["Cam"],limit=20),
                    human=self._group_history_read(person=self._group_history_current_human,limit=20))

    def _group_history_measured(self,label):
        full=[]
        selected=[]
        original=history._names
        def names(*args,**kw):
            result=original(*args,**kw)
            if kw.get("ids") is None:
                full.append(len(result))
            else:
                selected.append(set(result))
            return result
        with patch.object(history,"_names",side_effect=names),measure_reads() as work:
            page=self._group_history_pages()
        print("GROUP_HISTORY_SCOPE_MEASURE",json.dumps(dict(label=label,queries=len(work.statements),blocks=work.blocks,
                full_calls=len(full),names=sum(full),selected=[len(n) for n in selected])),flush=True)
        self.assertEqual(full,[])
        permitted={"owner",*self.ids.values()}
        self.assertTrue(all(n<=permitted for n in selected),selected)
        return page,work.blocks

    def test_exact_group_history_sparse_dense_and_retained_bylines(self):
        q=self
        self._group_history_room=self.create()
        room=self._group_history_room
        # Dan is originally a cross-team colleague. The coordinator moves
        # him to Ada's team through the existing signed placement contract
        # before the genuine room invitation.
        from tests.independent_fixtures import place
        offer=q.lead.work.placements()
        ids={r["name"]:r["application"] for r in offer["packet"]["applications"]}
        q.lead.work.place(offer,dict(partial=True,placements=[place(ids["Dan"],ids["Ada"],"engineering",role="Writer")]),
                          operation="group-history-same-team")
        q.join(room,q.ada,q.lead,"group-history-lead")
        pre=q.ada.chat.post(q.ada.chat.get(room),"Before Bob joined.",operation="group-history-pre")["event_id"]
        q.join(room,q.ada,q.bob,"group-history-bob")
        q.join(room,q.ada,q.cam,"group-history-cam")
        q.join(room,q.ada,q.dan,"group-history-dan")
        self._group_history_current_human=self._group_history_add_person("current@example.invalid","Current Visitor")
        former_human=self._group_history_add_person("former@example.invalid","Former Visitor")
        def post(sender,key,body,**kw):
            return sender.chat.post(sender.chat.get(room),body,operation=key,**kw)["event_id"]
        ada=post(q.ada,"group-history-ada","Current Ada observation.")
        bob=post(q.bob,"group-history-bob-note","Bob acknowledgement.",reply_to=ada)
        cam=post(q.cam,"group-history-cam-note","Former active Cam observation.")
        correction=post(q.cam,"group-history-cam-correction","Former active Cam correction.",supersedes=cam)
        dan=post(q.dan,"group-history-dan-note","Retired Dan observation.")
        lead=post(q.lead,"group-history-lead-note","Current Quinn observation.")
        current=self._group_history_human_post(self._group_history_current_human,"group-history-current-human","Current visitor observation.")
        former=self._group_history_human_post(former_human,"group-history-former-human","Former visitor observation.")
        with q.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            hidden=org_chat.post(db,q.team.now,dict(group_id=room,revision=revision,
                       body="Child of the hidden branch.",reply_to=pre),answer=True)["event_id"]
        q.cam.chat.leave(q.cam.chat.get(room),operation="group-history-cam-leave")
        with q.team.db() as db:
            store.retire(db,q.team.now,store.member(db,q.ids["Dan"]),"Retired.",False,owner=True)
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_people.change(db,q.team.now,dict(action="remove",group_id=room,revision=revision,id=former_human),
                              owner="owner@example.invalid")
        sparse,small=self._group_history_measured("sparse")
        rows=[item for p in sparse["pages"] for item in p["items"]]
        by_id={r["id"]:r for r in rows}
        ids=[ada,bob,cam,correction,dan,lead,current,former]
        self.assertEqual([r["id"] for r in rows],ids[::-1])
        self.assertFalse({pre,hidden}&by_id.keys())
        self.assertEqual([by_id[i]["name"] for i in ids],["Ada","Bob","Cam","Cam","Dan","Quinn","Current Visitor","Former Visitor"])
        self.assertEqual(by_id[bob]["reply_to"],ada)
        self.assertEqual(by_id[cam]["superseded_by"],correction)
        self.assertEqual(by_id[correction]["supersedes"],cam)
        self.assertEqual([r["id"] for r in sparse["sent"]["items"]],[bob])
        self.assertEqual([r["id"] for r in sparse["received"]["items"]],[i for i in ids[::-1] if i!=bob])
        self.assertEqual([r["id"] for r in sparse["former"]["items"]],[correction,cam])
        self.assertEqual([r["id"] for r in sparse["human"]["items"]],[current])
        self.assertEqual(self._group_history_read(person=q.ids["Dan"]),dict(items=[],before=0))
        self.assertEqual(self._group_history_read(person=former_human),dict(items=[],before=0))
        self.assertEqual(self._group_history_read(person="Cam"),sparse["former"])
        self.assertEqual(self._group_history_read(person="Current Visitor"),sparse["human"])
        self.assertEqual([r["id"] for r in self._group_history_read(query="Former visitor")["items"]],[former])
        self.assertEqual(self._group_history_read(person="Unknown speaker"),dict(items=[],before=0))
        self._group_history_add_roster(1,1000)
        medium,mid=self._group_history_measured("1000")
        self.assertEqual(medium,sparse)
        self._group_history_add_roster(1001,4096)
        dense,large=self._group_history_measured("4096")
        self.assertEqual(dense,sparse)
        self.assertEqual(self._group_history_read(person="history-group-scale-1"),dict(items=[],before=0))
        self.assertEqual(self._group_history_read(person="Cam"),sparse["former"])
        self.assertEqual(self._group_history_read(person="Current Visitor"),sparse["human"])
        # Exact active ID wins over another display label, even outside room.
        with q.team.db() as db:
            db.execute("UPDATE org_members SET name=%s WHERE id='history-group-scale-1'",(q.ids["Cam"],))
        self.assertEqual(self._group_history_read(person=q.ids["Cam"],limit=20),sparse["former"])
        # Retired literal ID can match an active current name, exactly as the
        # original global resolution does. It still cannot reopen the old author.
        with q.team.db() as db:
            db.execute("UPDATE org_members SET name=%s WHERE id=%s",(q.ids["Dan"],q.ids["Ada"]))
        self.assertEqual([r["id"] for r in self._group_history_read(person=q.ids["Dan"])["items"]],[ada])
        print("GROUP_HISTORY_SCOPE_PARITY",json.dumps(dict(ids=ids,blocks=[small,mid,large])),flush=True)

    def test_group_name_fallback_preserves_global_ambiguity_and_exact_current_id(self):
        q=self
        self._group_history_room=self.create()
        q.join(self._group_history_room,q.ada,q.bob,"group-name-bob")
        note=q.ada.chat.post(q.ada.chat.get(self._group_history_room),"Exact active author.",operation="group-name-note")["event_id"]
        self.assertEqual([r["id"] for r in self._group_history_read(person=q.ids["Ada"])["items"]],[note])
        self.assertEqual(self._group_history_read(person=q.ids["Cam"]),dict(items=[],before=0))
        self.assertEqual(self._group_history_read(person="Ada"),self._group_history_read(person=q.ids["Ada"]))
        # Actual allocation reserves unique ordinary name keys; the defensive
        # resolver preserves the old global ambiguity rule if labels collide.
        self.assertIsNone(history._resolve("Shared",{"in":"Shared","out":"shared"}))
        self.assertEqual(history._resolve("in",{"in":"Exact","out":"in"}),"in")

    def _owner_dm_card_add_roster(self, start, end):
        with self.team.db() as db:
            db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                SELECT 'dm-scope-scale-'||i,'coordinator','studio','staff','Unrelated '||i,
                    'Unrelated','Global','','',1,1 FROM generate_series(%s::integer,%s::integer) i""",(start,end))
            db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                SELECT %s,'placed','dm-scope-scale-'||i,'dm-scope-scale-'||i,'old',1,
                    'dm-scope-scale-'||i,'key-'||i FROM generate_series(%s::integer,%s::integer) i""",
                (self.team.batch,start,end))
            db.execute("ANALYZE org_members,org_arrivals")

    def _owner_dm_card_sample(self,label):
        full_rows=[]
        original=org_peer_access._full_roster
        def full(*args,**kwargs):
            result=original(*args,**kwargs)
            full_rows.append(len(result[0]))
            return result
        with patch.object(org_peer_access,"_full_roster",side_effect=full), measure_reads() as work:
            page=self.bob.inbox()["result"]
        metrics=dict(label=label,whole_reads=len(full_rows),whole_rows=sum(full_rows),
                     queries=len(work.statements),blocks=work.blocks)
        print("OWNER_DM_CARD_SCOPE",json.dumps(metrics),flush=True)
        return page,metrics

    def _owner_dm_card_exact_offer(self,question,page):
        from studio import org_arrival_mail as mail
        from studio.agent_store import digest
        message,=[m for m in page["messages"] if m["id"]==question]
        self.assertTrue(message["can_reply"])
        self.assertEqual(message["sender"],"owner")
        self.assertEqual(message["kind"],"message")
        with self.team.db() as db:
            actor=self.ids["Bob"]
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed' ORDER BY id DESC LIMIT 1",(actor,)).fetchone()
            broad=org_peer_access.Scope(db,self.team.now,actor)
            narrow=org_peer_access.Scope.current_actors(db,self.team.now,actor)
            self.assertEqual(broad.eligible_seat(actor),narrow.eligible_seat(actor))
            self.assertEqual(broad.eligible_seat(actor).grant,narrow.eligible_seat(actor).grant)
            expected=mail._card_audience(db,self.team.now,applicant,None,scope=broad)
            self.assertIsInstance(expected,str)
            self.assertEqual(message["reply_card"],digest([message["source"],expected]))
        return message

    def test_signed_owner_text_offer_scope_pressure_and_exact_reply(self):
        empty,empty_metrics=self._owner_dm_card_sample("no-question")
        self.assertEqual(empty_metrics["whole_reads"],0)
        actor=self.ids["Bob"]
        with self.team.db() as db:
            question=store.event(db,self.team.now,"owner","message","Question","Show a current status.",peer=actor,notify=True)
        original,small=self._owner_dm_card_sample("sparse")
        first=self._owner_dm_card_exact_offer(question,original)
        self._owner_dm_card_add_roster(1,1000)
        medium,medium_metrics=self._owner_dm_card_sample("1000")
        self.assertEqual(self._owner_dm_card_exact_offer(question,medium),first)
        self.assertEqual(medium["messages"],original["messages"])
        self._owner_dm_card_add_roster(1001,4096)
        dense,dense_metrics=self._owner_dm_card_sample("4096")
        self.assertEqual(self._owner_dm_card_exact_offer(question,dense),first)
        self.assertEqual(dense["messages"],original["messages"])
        # Each roster size is a complete signed poll. The small directory
        # intentionally differs from the existing large-directory projection.
        self.assertEqual(self.bob.inbox()["result"],dense)
        self.assertTrue(all(x["whole_rows"]==0 for x in (small,medium_metrics,dense_metrics)))
        self.team.share(False)
        paused,paused_metrics=self._owner_dm_card_sample("paused")
        old,=[m for m in paused["messages"] if m["id"]==question]
        self.assertNotIn("reply_card",old)
        self.assertEqual(paused_metrics["whole_reads"],0)
        card=dict(title="Private status",text="A current report.",data={"ready":True})
        with self.assertRaises(ValueError):
            self.bob.reply(question,source=first["source"],attachment=card,reply_card=first["reply_card"])
        self.team.share(True)
        current,current_metrics=self._owner_dm_card_sample("restored")
        live=self._owner_dm_card_exact_offer(question,current)
        self.assertNotEqual(live["source"],first["source"])
        self.assertNotEqual(live["reply_card"],first["reply_card"])
        with self.assertRaises(ValueError):
            self.bob.reply(question,source=live["source"],attachment=card,reply_card=first["reply_card"])
        result=self.bob.reply(question,source=live["source"],attachment=card,reply_card=live["reply_card"])["result"]
        self.assertEqual(result,self.bob.reply(question,source=live["source"],attachment=card,reply_card=live["reply_card"])["result"])
        self.assertEqual(result["observation"]["card_content"],card)
        self.assertEqual(self.bob.chat.card(result["event"])["data"],card["data"])
        self.assertRaises(ValueError,self.ada.chat.card,result["event"])
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers WHERE message=%s",(question,)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards WHERE event=%s",(result["event"],)).fetchone()[0],1)
        print("OWNER_DM_CARD_PARITY",json.dumps(dict(sparse=small,medium=medium_metrics,dense=dense_metrics,
              resumed=current_metrics,exact_messages=True,exact_current_pin=True,replayed_once=True)),flush=True)

    def test_signed_exact_room_preserves_nested_return_without_other_room_routes(self):
        from studio import org_groups,org_replies
        f=self
        room=f.create()
        f.join(room,f.ada,f.bob,"selected-bob")
        other=f.ada.chat.create("Other nested discussion",operation="other-nested-room")["group_id"]
        f.join(other,f.ada,f.bob,"other-nested-bob")
        f.join(other,f.ada,f.cam,"other-nested-cam")
        root=f.ada.chat.post(f.ada.chat.get(room),"Selected root.",operation="selected-nested-root",
                             mentions=[f.ids["Bob"]])["event_id"]
        unrelated=f.ada.chat.post(f.ada.chat.get(other),"Other root.",operation="other-nested-root",
                                  mentions=[f.ids["Bob"]])["event_id"]
        now=f.team.now
        revision=f.ada.chat.get(other)["revision"]
        with f.team.db() as db:
            # Actual route parent and author bind these distinct nested
            # questions to their exact original rooms.
            child=org_chat.post(db,now,dict(group_id=other,revision=revision,
                body="Selected nested return.",mentions=[f.ids["Cam"]]),actor=f.ids["Bob"],
                question=dict(event=root))["event_id"]
            other_child=org_chat.post(db,now,dict(group_id=other,revision=revision,
                body="Other nested return.",mentions=[f.ids["Cam"]]),actor=f.ids["Bob"],
                question=dict(event=unrelated))["event_id"]
            samples=[dict(db.execute("SELECT * FROM org_events WHERE id=%s",(key,)).fetchone())
                     for key in (unrelated,other_child)]
            self.assertEqual(tuple(db.execute("SELECT room,question FROM org_chat_routes WHERE event=%s AND member=%s",
                (other_child,f.ids["Cam"])).fetchone()),(other,unrelated))
        expected_view=f.ada.chat.get(room)
        previous=0
        def seed(scale):
            nonlocal previous
            with f.team.db() as db:
                # Bulk equivalent of these same two accepted route/event
                # shapes in the unrelated room, preserving exact author,
                # member, group and linked parent for every root and child.
                base=db.execute("SELECT max(id) FROM org_events").fetchone()[0]
                events=[]
                roots=[]
                children=[]
                for i in range(scale-previous):
                    a,b=base+2*i+1,base+2*i+2
                    events.extend([dict(samples[0],id=a),dict(samples[1],id=b)])
                    roots.append((a,f.ids["Bob"],other))
                    children.append((b,f.ids["Cam"],other,a))
                db.executemany("INSERT INTO org_events("+",".join(samples[0])+") VALUES("+",".join("%("+k+")s" for k in samples[0])+")",events)
                advance_identity(db,"org_events")
                db.executemany("INSERT INTO org_chat_log(event_id,thread,inferred) VALUES(%s,%s,0)",
                               ((e["id"],f"group:{other}") for e in events))
                db.executemany("INSERT INTO org_chat_routes(event,member,room) VALUES(%s,%s,%s)",roots)
                db.executemany("INSERT INTO org_chat_routes(event,member,room,question) VALUES(%s,%s,%s,%s)",children)
                db.execute("ANALYZE org_chat_routes,org_chat_log,org_events")
            previous=scale
        def cte(plan):
            if plan.get("Subplan Name")=="CTE open_routes":
                yield plan["Actual Rows"]
            for part in plan.get("Plans",[]):
                yield from cte(part)
        def report(label,scale,work):
            rows=[n for plan in work.plans for n in cte(plan)]
            print("NESTED_ROOM_SCOPE",label,scale,rows,work.blocks,flush=True)
            self.assertEqual(rows,[2],(label,scale,rows))
            return work.blocks
        baseline=None
        for scale in (0,64,256,512,4096):
            if scale:seed(scale)
            with measure_reads() as work:
                current=f.ada.chat.get(room)
            report("signed-get",scale,work)
            self.assertEqual(current,expected_view)
            with f.team.db() as db:
                all_routes=org_replies.pending(db,now,include_waiting=True,group_status=True)
                expected=[dict(r) for r in all_routes if room in (r["room"],r["return_room"])]
                with measure_reads() as direct:
                    selected=org_replies.pending(db,now,include_waiting=True,group_status=True,rooms=[room])
                charged=report("direct-pending",scale,direct)
                if baseline is None:baseline=charged
                else:self.assertLessEqual(charged,baseline+50,(scale,baseline,charged))
                self.assertEqual([dict(r) for r in selected],expected)
                self.assertEqual({r["event"] for r in selected},{root,child})
                self.assertEqual(org_groups.groups(db,now,[room]),{room:org_groups.groups(db,now)[room]})
        self.assertRaises(ValueError,f.dan.chat.get,room)
        with f.team.db() as db:
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]
            org_chat.post(db,now,dict(group_id=room,revision=revision,body="Revised selected source.",
                supersedes=root),actor=f.ids["Ada"],passive=True)
            self.assertEqual(org_replies.pending(db,now,include_waiting=True,group_status=True,rooms=[room]),[])
        admin,member=f.ada.chat.get(room),f.bob.chat.get(room)
        self.assertEqual((admin["members"],admin["checkpoint"]),(member["members"],member["checkpoint"]))
