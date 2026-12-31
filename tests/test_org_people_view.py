"""Real workspace grants and discussion history, with no browser, mail or services."""
import os
from tests.borrowed_fixture import setup_fixture
from unittest import TestCase, skipUnless

from studio import org_chat, org_people, org_people_chat, org_people_view as view, org_store as store
from studio import org_task_threads
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import measured, relations, schema as native_schema, assert_read_only


OWNER = "owner@example.org"
NOW = 1_800_000_000


def create(db, title, members=("coordinator","engineering")):
    return org_chat.change(db,NOW,dict(action="create_group",title=title,members=list(members)))["group_id"]


def version(db, room):
    return db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(room,)).fetchone()[0]


def add(db, room, name="Sam Miller"):
    return org_people.change(db,NOW,dict(action="add",group_id=room,revision=version(db,room),
        name=name,email=name.split()[0].lower()+"@example.org"),owner=OWNER)["id"]


def remove(db, room, actor):
    org_people.change(db,NOW,dict(action="remove",group_id=room,revision=version(db,room),id=actor),owner=OWNER)


def post(db, room, text, *, author="owner", parent=None, now=NOW):
    data = dict(group_id=room,body=text,revision=version(db,room))
    if parent is not None:
        data["reply_to"] = parent
    return org_chat.post(db,now,data,actor=author)["event_id"]


class Channel(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW)
        with store.database(self.path,write=True) as db:
            self.g = create(db,"Packaging")
            self.old = post(db,self.g,"Before either viewer arrived.")
            self.sam = add(db,self.g)

    def test_channels_ignore_prejoin_ancestors_even_after_a_new_reply(self):
        with store.database(self.path,write=True) as db:
            root = post(db,self.g,"First visible.",author="engineering")
            ren = add(db,self.g,"Ren Lane")
            child = post(db,self.g,"A separate observation.",parent=root)
            grandchild = post(db,self.g,"Related answer.",parent=child)
            old_child = post(db,self.g,"Quoted earlier item.",parent=self.old)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(view.overview(db,NOW,self.sam)["channels"][0]["latest"],grandchild)
            second = view.overview(db,NOW,ren)
            self.assertEqual(second["channels"],[dict(id=self.g,title="Packaging",revision=3,
                                                      latest=0,updated_at=0)])
            self.assertEqual(view.conversation(db,NOW,ren,self.g)["items"],[])
            for actor,event in ((self.sam,old_child),(ren,root),(ren,child),(ren,grandchild)):
                self.assertRaises(store.Conflict,view.verify_reply,db,NOW,actor,self.g,event)
                self.assertRaises(store.Conflict,view.conversation,db,NOW,actor,self.g,root=event)
            page = view.conversation(db,NOW,self.sam,self.g,root=grandchild)
            self.assertEqual(page["root"]["id"],root)
            self.assertEqual(page["root"]["discussion"]["count"],2)
            self.assertEqual([r["id"] for r in page["items"]],[child,grandchild])
            self.assertEqual(page["items"][-1]["reply"]["id"],child)
            self.assertNotIn("earlier",str(page))

    def test_exact_participant_page_and_reply_do_not_transfer_unrelated_roster(self):
        from unittest.mock import patch
        from studio import org_roster
        from studio.client_roster import _name_key
        with store.database(self.path,write=True) as db:
            root=post(db,self.g,"Current authored source.",author="engineering")
            child=post(db,self.g,"Current reply.",parent=root)
            org_chat.change(db,NOW,dict(action="remove_group",group_id=self.g,revision=version(db,self.g),
                                        members=["engineering"]))
            db.execute("UPDATE org_members SET name='Renamed author' WHERE id='engineering'")
        original=view._members
        def snapshot():
            rows=[]
            def observed(db,*args,**kwargs):
                result=original(db,*args,**kwargs)
                rows.append(len(result))
                return result
            with store.database(self.path) as db, patch.object(view,"_members",side_effect=observed):
                page=view.conversation(db,NOW,self.sam,self.g)
                reply=view.verify_reply(db,NOW,self.sam,self.g,child)
                self.assertEqual(reply,child)
                self.assertEqual([item["id"] for item in page["items"]],[root,child])
                self.assertEqual(page["names"],{"engineering":"Renamed author","owner":"Owner"})
                self.assertEqual(page["group"]["members"],["coordinator"])
            return (page,reply),sum(rows)
        expected,small=snapshot()
        with store.database(self.path,write=True) as db:
            names=[f"Local fixture person {i}" for i in range(256)]
            db.executemany(org_roster._INSERT,(
                (f"fixture-{i}","engineering","engineering","staff",name,"Synthetic specialist",
                 "Global","Synthetic personality","Synthetic interests",NOW) for i,name in enumerate(names)))
            db.executemany(org_roster._RESERVE,((_name_key(name),None) for name in names))
        actual,large=snapshot()
        self.assertEqual(actual,expected)
        print("PARTICIPANT_ROSTER_PROJECTED_ROWS",small,large,flush=True)
        with self.subTest(projection="unrelated active roster"):
            self.assertEqual(large,small)
            self.assertLessEqual(large,4)
        with store.database(self.path,write=True) as db:
            self.assertIn("fixture-255",{m["id"] for m in view.overview(db,NOW,self.sam)["members"]})
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='engineering'",(NOW,))
            self.assertEqual(view.conversation(db,NOW,self.sam,self.g)["items"],[])
            self.assertRaises(store.Conflict,view.verify_reply,db,NOW,self.sam,self.g,child)

    def test_read_only_participant_view_without_optional_active_index(self):
        with store.database(self.path,write=True) as db:
            post(db,self.g,"Visible note.",author="engineering")
        def projection():
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                return view.overview(db,NOW,self.sam),view.conversation(db,NOW,self.sam,self.g)
        before=projection()
        with store.database(self.path,write=True) as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(projection(),before)
        with store.database(self.path) as db:
            self.assertNotIn("org_active_role",relations(db,"i"))

    def test_no_group_authority_by_name_viewer_or_other_channel(self):
        with store.database(self.path,write=True) as db:
            other = create(db,"Second room")
            ren = add(db,other,"Ren Lane")
            foreign = post(db,other,"Second room note.")
            dm = store.event(db,NOW,"owner","message","Private","Not a group post.",peer="engineering")
            for actor in (None,"owner","coordinator","viewer","human-"+"b"*32):
                self.assertRaises(PermissionError,view.overview,db,NOW,actor)
            for actor,key in ((self.sam,other),(ren,self.g),(self.sam,other+1)):
                self.assertRaises(PermissionError,view.conversation,db,NOW,actor,key)
            for event in (foreign,dm,self.old):
                self.assertRaises(store.Conflict,view.conversation,db,NOW,self.sam,self.g,root=event)
            for bad in (True,0,-1,1.0,"1",10**18):
                self.assertRaises(ValueError,view.conversation,db,NOW,self.sam,self.g,before=bad)
                self.assertRaises(ValueError,view.conversation,db,NOW,self.sam,self.g,root=bad)
                self.assertRaises(ValueError,view.conversation,db,NOW,self.sam,bad)
                self.assertRaises(ValueError,view.verify_reply,db,NOW,self.sam,self.g,bad)

    def test_broad_channel_list_includes_quiet_rooms_and_checks_latest_visible_post(self):
        with store.database(self.path,write=True) as db:
            expected = {self.g:0}
            for n in range(65):
                room = create(db,f"Room {n}")
                old = post(db,room,"Before arrival.")
                self.assertEqual(add(db,room),self.sam)
                expected[room] = 0
                if n%5:
                    key = post(db,room,"Current.")
                    expected[room] = key
                    if n%5==1:
                        post(db,room,"Ineligible older parent.",parent=old)
                    elif n%5==2:
                        held = post(db,room,"On hold.")
                        db.execute("INSERT INTO org_simulated_events VALUES(%s)",(held,))
                    elif n%5==3:
                        expected[room] = post(db,room,"Answer.",parent=key)
            remove(db,room,self.sam)
            del expected[room]
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            data = view.overview(db,NOW,self.sam)
            self.assertEqual(len(data["channels"]),65)
            self.assertEqual({c["id"]:c["latest"] for c in data["channels"]},expected)
            self.assertTrue(all(c["updated_at"]==(NOW if c["latest"] else 0) for c in data["channels"]))
            self.assertNotIn("before",data)

    def test_standalone_latest_posts_share_a_visibility_check_without_including_ungranted_rooms(self):
        from unittest.mock import patch
        with store.database(self.path,write=True) as db:
            expected = set()
            for i in range(48):
                room = create(db,f"Channel {i}")
                add(db,room)
                expected.add(post(db,room,"Current update."))
            post(db,create(db,"Elsewhere"),"Another audience.")
            with patch.object(view,"_visible",wraps=view._visible) as visible:
                data = view.overview(db,NOW,self.sam)
                self.assertEqual(visible.call_count,1)
                self.assertEqual(set(visible.call_args.args[2]),expected)
            self.assertEqual({c["latest"] for c in data["channels"]},expected|{0})

    def _dirty_heads(self, postgres):
        from unittest.mock import patch
        from studio import org_discussions
        with store.database(self.path,write=True) as db:
            rooms, roots, prejoins = [], [], []
            for i in range(48):
                room=create(db,f"Current room {i}")
                rooms.append(room)
                prejoins.append(post(db,room,"Before the invitation."))
                self.assertEqual(add(db,room),self.sam)
                roots.append(post(db,room,"Current update."))
            dense=rooms[-1]
            dense_posts=[post(db,dense,f"Current report {i}.") for i in range(64)]
            elsewhere=post(db,create(db,"Uninvited room"),"Other audience.")

        path=self.path
        if postgres:
            path=reopen_workspace(self,path)
            self.path.pool.close()
            self.path=path

        recent=view._Room.recent
        def snapshot(expected_fallback=None):
            with store.database(path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                before_schema=native_schema(db)
                revision=db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0]
                fallbacks,work,queries=[],[],[]
                def fallback(room,*args,**kw):
                    fallbacks.append(room.thread)
                    return recent(room,*args,**kw)
                with measured(db,work=work,sql=queries):
                    with patch.object(view._Room,"recent",fallback), patch.object(
                            view,"_visible",wraps=view._visible) as visible:
                        result=view.overview(db,NOW+10,self.sam)
                assert_read_only(queries)
                self.assertEqual(native_schema(db),before_schema)
                self.assertEqual(db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0],revision)
            if expected_fallback is not None:
                self.assertCountEqual(fallbacks,expected_fallback)
            return result, sum(work), visible.call_count

        expected,clean,checks=snapshot([])
        self.assertEqual(checks,1)
        # A corrected post elsewhere is not a change to these exact stays.
        with store.database(path,write=True) as db:
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(NOW+1,elsewhere))
            self.assertFalse(org_discussions.indexed(db))
        same,unrelated,checks=snapshot([])
        self.assertEqual(same,expected)
        self.assertEqual(checks,1)
        print(f"current participant native executor rows: clean {clean}, unrelated dirty {unrelated}")

        # Only the actual dirty selected rooms need their original history.
        # A held latest post and a prejoin branch must not become visible.
        with store.database(path,write=True) as db:
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(NOW+2,roots[0]))
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(dense_posts[-1],))
            db.execute("UPDATE org_events SET created_at=%s WHERE id=%s",(NOW+3,dense_posts[-1]))
            hidden=post(db,dense,"Prejoin reply.",parent=prejoins[-1])
            self.assertFalse(org_discussions.indexed(db))
        dirty=[f"group:{rooms[0]}",f"group:{dense}"]
        current,_,_=snapshot(dirty)
        by_room={row["id"]:row for row in current["channels"]}
        self.assertEqual(by_room[rooms[0]]["updated_at"],NOW+2)
        self.assertEqual(by_room[dense]["latest"],dense_posts[-2])
        self.assertNotIn(hidden,{row["latest"] for row in current["channels"]})
        self.assertEqual(set(by_room),{self.g,*rooms})

        # Reopening must preserve visibility and current invalidations.
        path = reopen_workspace(self,path)
        self.assertEqual(snapshot(dirty)[0],current)
        with store.database(path) as db:
            self.assertTrue(db.table_exists("org_discussion_rooms"))
            self.assertIn("org_chat_history",relations(db,"i"))

    def test_only_dirty_selected_stays_need_individual_latest_reads(self):
        self._dirty_heads(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL.")
    def test_only_dirty_selected_stays_need_individual_latest_reads_postgres(self):
        self._dirty_heads(True)

    def test_removal_rejoin_and_new_identity_after_last_room(self):
        with store.database(self.path,write=True) as db:
            other = create(db,"Other")
            self.assertEqual(add(db,other),self.sam)
            original = post(db,self.g,"Visible at first.")
            self.assertEqual(view.verify_reply(db,NOW,self.sam,self.g,original),original)
            remove(db,self.g,self.sam)
            self.assertRaises(PermissionError,view.conversation,db,NOW,self.sam,self.g)
            self.assertRaises(PermissionError,view.verify_reply,db,NOW,self.sam,self.g,original)
            gap = post(db,self.g,"Written between stays.")
            self.assertEqual(add(db,self.g),self.sam)
            hidden = post(db,self.g,"Old thread.",parent=gap)
            current = post(db,self.g,"New thread.")
            self.assertEqual([i["id"] for i in view.conversation(db,NOW,self.sam,self.g)["items"]],[current])
            for anchor in (original,gap,hidden):
                self.assertRaises(store.Conflict,view.verify_reply,db,NOW,self.sam,self.g,anchor)
            remove(db,self.g,self.sam)
            remove(db,other,self.sam)
            new = add(db,self.g)
        with store.database(self.path) as db:
            self.assertNotEqual(new,self.sam)
            self.assertRaises(PermissionError,view.overview,db,NOW,self.sam)
            self.assertEqual(view.conversation(db,NOW,new,self.g)["items"],[])

    def test_human_post_has_only_display_identity_even_after_departure(self):
        with store.database(self.path,write=True) as db:
            ren = add(db,self.g,"Ren Lane")
            sent = org_people_chat.post(db,NOW,ren,dict(group_id=self.g,revision=3,request_id="ren-one",
                                                      body="Can we compare the packages?"))
            remove(db,self.g,ren)
            page = view.conversation(db,NOW,self.sam,self.g)
            self.assertEqual(page["names"],{ren:"Ren Lane"})
            self.assertEqual(page["items"][0]["id"],sent["event_id"])
            self.assertEqual(page["group"]["people"],[dict(id=self.sam,name="Sam Miller")])
            self.assertNotIn("example.org",str(page))
            self.assertRaises(PermissionError,view.conversation,db,NOW,ren,self.g)

    def test_current_text_and_reads_never_copy_owner_work_or_metadata(self):
        with store.database(self.path,write=True) as db:
            plain = "@Aster Verify token metadata in https://example.org/releases"
            root = post(db,self.g,plain)
            good = post(db,self.g,"Checked.",parent=root)
            hidden = post(db,self.g,"Held copy.",author="engineering",parent=root,now=NOW+1)
            following = post(db,self.g,"A reply about that copy.",parent=hidden,now=NOW+2)
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(hidden,))
            simulated = post(db,self.g,"Simulated.")
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(simulated,))
            inferred = post(db,self.g,"Inferred.")
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
            work = post(db,self.g,"Work packet.")
            db.execute("UPDATE org_events SET work_id=99 WHERE id=%s",(work,))
            future = post(db,self.g,"Not yet.",now=NOW+5)
            db.execute("UPDATE org_events SET sources='[\"private-file\"]' WHERE id=%s",(root,))
        with store.database(self.path) as db:
            page = view.conversation(db,NOW+2,self.sam,self.g)
            self.assertEqual([item["id"] for item in page["items"]],[root,good])
            self.assertEqual(page["items"][0]["body"],plain)
            self.assertEqual(page["items"][1]["reply"]["body"],plain)
            self.assertNotIn("private-file",str(page))
            info = page["items"][0]["discussion"]
            self.assertEqual((info["count"],info["latest"],info["updated_at"],info["participants"]),
                             (1,good,NOW,["owner"]))
            self.assertEqual(set(page["names"]),{"owner"})
            for key in (hidden,following,simulated,inferred,work,future):
                self.assertRaises(store.Conflict,view.verify_reply,db,NOW+2,self.sam,self.g,key)
            channel, = view.overview(db,NOW+2,self.sam)["channels"]
            self.assertEqual((channel["latest"],channel["updated_at"]),(good,NOW))

    def test_hidden_actor_and_branch_vanish_from_all_projections(self):
        with store.database(self.path,write=True) as db:
            for actor in ("coordinator","engineering"):
                key = post(db,self.g,"Review privately.",author=actor)
                post(db,self.g,"A dependent reply.",parent=key)
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='engineering'",(NOW,))
            db.execute("INSERT INTO org_reading(member_id) VALUES('coordinator')")
            page = view.conversation(db,NOW,self.sam,self.g)
            self.assertEqual((page["names"],page["items"],page["group"]["members"]),({},[],[]))
            data = view.overview(db,NOW,self.sam)
            self.assertFalse({"coordinator","engineering"} & {m["id"] for m in data["members"]})
            self.assertEqual(data["channels"][0]["latest"],0)

    def test_simulated_ancestor_cannot_authorize_a_current_reply(self):
        with store.database(self.path,write=True) as db:
            head = post(db,self.g,"Restricted report.")
            child = post(db,self.g,"A dependent answer.",parent=head)
            other = post(db,self.g,"Workshop notes.")
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(head,))
            data = dict(group_id=self.g,revision=2,request_id="followup",body="Thanks.",reply_to=child)
            self.assertRaises(store.Conflict,org_people_chat.post,db,NOW,self.sam,data)
            result = org_people_chat.post(db,NOW,self.sam,dict(data,reply_to=other))
            page = view.conversation(db,NOW,self.sam,self.g)
            self.assertEqual([i["id"] for i in page["items"]],[other,result["event_id"]])
            self.assertNotIn("Restricted",str(page))

    def test_unrelated_room_history_does_not_require_source_checks_per_post(self):
        from unittest.mock import patch
        with store.database(self.path,write=True) as db:
            for i in range(512):
                key = store.event(db,NOW,"owner","group","Packaging",f"Post {i}.")
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(key,f"group:{self.g}"))
            checked = []
            visible = view._visible
            def track(db,now,ids,*args,**kw):
                checked.extend(ids)
                return visible(db,now,ids,*args,**kw)
            with patch.object(view,"_visible",side_effect=track):
                page = view.conversation(db,NOW,self.sam,self.g)
                self.assertEqual(len(page["items"]),40)
                self.assertLessEqual(len(checked),41)
                checked.clear()
                self.assertEqual(view.overview(db,NOW,self.sam)["channels"][0]["latest"],key)
                self.assertEqual(checked,[key])

    def test_flat_and_nested_paging_match_with_interleaved_ineligible_posts(self):
        with store.database(self.path,write=True) as db:
            root = post(db,self.g,"Discussion start.")
            ids = []
            for n in range(85):
                ids.append(post(db,self.g,f"Reply {n}.",parent=ids[-1] if ids else root))
                if n%3==1:
                    post(db,self.g,"Old reply.",parent=self.old)
        with store.database(self.path) as db:
            for anchor in (None,ids[-1]):
                before = None
                seen = []
                for _ in range(3):
                    page = view.conversation(db,NOW,self.sam,self.g,before=before,root=anchor)
                    before = page["before"]
                    if anchor:
                        self.assertEqual(page["root"]["id"],root)
                    self.assertLessEqual(len(page["items"]),40)
                    seen[:0] = [item["id"] for item in page["items"]]
                self.assertIsNone(before)
                self.assertEqual(seen,ids if anchor else [root]+ids)


class PublicTasks(TestCase):
    def setUp(self):
        from tests import test_peer_tasks
        self.t = t = setup_fixture(self,test_peer_tasks.Tasks())
        t.act(t.dan,"volunteer",body="Only the board should include this work plan.")
        self.worker = t.dan.sync()["actor"]
        self.key = f"peer:{t.key}"
        team = t.post(t.bob,dict(test_peer_tasks.need(audience="team"),title="Restricted checklist"))
        with t.p.db() as db:
            self.g = create(db,"Studio discussion",["coordinator",self.worker])
            other = create(db,"Other channel",["coordinator",self.worker])
            old = post(db,self.g,"Previous group update.")
            self.sam = add(db,self.g)
            other_item = post(db,other,"Other room text.")
            reply = post(db,self.g,"Discuss that earlier update.",parent=old)
            self.item = post(db,self.g,"New public update.")
            self.ren = add(db,self.g,"Ren Lane")
            later = post(db,self.g,"Newer restricted task update.")
            self.thread = f"group:{self.g}"
            for group,key,event in ((self.g,self.key,old),(self.g,self.key,reply),(self.g,self.key,self.item),
                                    (other,self.key,other_item),(self.g,f"peer:{team}",later)):
                org_task_threads.bind(db,NOW,"owner",key,f"group:{group}",event)
            dm = store.event(db,NOW,"owner","message","Owner task","Owner instructions.",peer=self.worker)
            org_task_threads.bind(db,NOW,"owner",self.key,"dm:"+self.worker,dm)

    def test_real_commitments_project_only_the_public_task_and_authorized_link(self):
        with store.database(self.t.p.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            data = view.overview(db,NOW,self.sam)
            self.assertEqual(set(data),{"id","name","channels","members","tasks","portrait","owner_portrait"})
            self.assertEqual((data["portrait"],data["owner_portrait"]), ("",""))
            for member in data["members"]:
                self.assertTrue({"id","name","role"} <= set(member) <=
                    {"id","name","role","portrait","appearance_managed","appearance_status"})
                if "appearance_managed" in member:
                    self.assertTrue(member["appearance_managed"])
            card, = data["tasks"]
            self.assertEqual(card,dict(key=self.key,title="Failed build",state="working",
                updated=NOW,workers=[self.worker],links=[dict(thread=self.thread,id=self.item)]))
            for word in ("Restricted checklist","Owner instructions","Other room text","work plan",
                         "New public update","budget","grant","@example.org","missing package"):
                self.assertNotIn(word,str(data))
            later, = view.overview(db,NOW,self.ren)["tasks"]
            self.assertEqual(later,dict(card,links=[]))
            room = view.conversation(db,NOW,self.sam,self.g,root=self.item)
            self.assertEqual(room["root"]["body"],"New public update.")
            self.assertNotIn(self.key,str(room))

    def test_recheck_task_and_chat_separately_on_simulation_pause_and_revocation(self):
        with self.t.p.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(self.item,))
            self.assertFalse(view.overview(db,NOW,self.sam)["tasks"][0]["links"])
            self.assertRaises(store.Conflict,view.conversation,db,NOW,self.sam,self.g,root=self.item)
        self.t.p.share(False)
        with self.t.p.db() as db:
            self.assertFalse(view.overview(db,NOW,self.sam)["tasks"])
            self.assertTrue(view.conversation(db,NOW,self.sam,self.g)["items"])
            remove(db,self.g,self.sam)
        self.t.p.share(True)
        with self.t.p.db() as db:
            self.assertRaises(PermissionError,view.overview,db,NOW,self.sam)

    def test_closing_opportunity_removes_task_without_removing_channel_post(self):
        self.t.bob.close(self.t.key,grant=self.t.bob.sync()["grant"],operation="done")
        with self.t.p.db() as db:
            self.assertFalse(view.overview(db,NOW,self.sam)["tasks"])
            self.assertEqual(view.verify_reply(db,NOW,self.sam,self.g,self.item),self.item)

    def test_recent_link_limit_applies_after_simulated_post_and_descendants_are_filtered(self):
        with self.t.p.db() as db:
            posts = [post(db,self.g,f"Next {i}") for i in range(4)]
            child = post(db,self.g,"Newest, with a hidden parent.",parent=posts[-1])
            for event in [*posts,child]:
                org_task_threads.bind(db,NOW,"owner",self.key,self.thread,event)
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(posts[-1],))
            card, = view.overview(db,NOW,self.sam)["tasks"]
            self.assertEqual(card["links"],[dict(thread=self.thread,id=e) for e in reversed(posts[:-1])])

    def test_task_link_pages_batch_private_ancestry_without_reordering_or_reopening_stays(self):
        from tests.native_pg_metrics import trace_statements
        with self.t.p.db() as db:
            other=create(db,"Second invited channel",["coordinator",self.worker])
            other_thread=f"group:{other}"
            old=post(db,other,"Before Sam's second stay.")
            org_task_threads.bind(db,NOW,"owner",self.key,other_thread,old)
            self.assertEqual(add(db,other),self.sam)
            visible=[]
            for room in (self.g,other,self.g,other):
                ident=post(db,room,f"Valid task link {len(visible)}.")
                thread=f"group:{room}"
                org_task_threads.bind(db,NOW,"owner",self.key,thread,ident)
                visible.append(dict(thread=thread,id=ident))
            # Bind repeated requests idempotently, then isolate the shared
            # ancestors. Newer linked descendants cannot reopen the root.
            last=visible[-1]
            org_task_threads.bind(db,NOW,"owner",self.key,last["thread"],last["id"])
            parents={room:post(db,room,f"Reviewed root {room}.") for room in (self.g,other)}
            for n in range(30):
                room=(self.g,other)[n%2]
                ident=post(db,room,f"Linked descendant {n}.",parent=parents[room])
                org_task_threads.bind(db,NOW,"owner",self.key,f"group:{room}",ident)
            from studio import org_personal
            for ident in parents.values():
                org_personal.isolate(db,ident,{})

        def links(*,before=None,measure=False):
            with store.database(self.t.p.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
                grants=org_people.channels(db,self.sam)
                members=view._members(db)
                names=view._names(members)
                rooms={f"group:{g['id']}":view._Room(db,NOW,g,names) for g in grants}
                with trace_statements() as statements:
                    cards,cursor=view._tasks(db,NOW,rooms,members,before)
                assert_read_only(statements)
                if measure:
                    chain=[q for q in statements if "WITH RECURSIVE chain(event,reply_to)" in q]
                    seeks=[q for q in statements if "SELECT thread,event FROM org_task_threads" in q]
                    self.assertGreater(len(chain),0)
                    self.assertLessEqual(len(chain),10,chain)
                    self.assertLessEqual(len(seeks),5,seeks)
                actual=[c["links"] for c in cards if c["key"]==self.key]
                if before is None:
                    expected=[c["links"] for c in view.overview(db,NOW,self.sam)["tasks"] if c["key"]==self.key]
                    self.assertEqual(actual,expected)
                return actual,cursor

        self.assertEqual(links(measure=True),([list(reversed(visible))[:3]],None))
        self.assertEqual(links(before=f"{NOW}:{self.t.key}"),([],None))
        # A new stay is not a continuation of the old channel invitation,
        # even when all linked events still exist.
        with self.t.p.db() as db:
            remove(db,other,self.sam)
        expected=[visible[2],visible[0],dict(thread=self.thread,id=self.item)]
        self.assertEqual(links(),([expected],None))
        with self.t.p.db() as db:
            self.assertEqual(add(db,other),self.sam)
            fresh=post(db,other,"Only this newly joined update is visible.")
            org_task_threads.bind(db,NOW,"owner",self.key,other_thread,fresh)
        self.assertEqual(links(),([[dict(thread=other_thread,id=fresh),*expected[:2]]],None))

    def test_task_pages_batch_initial_link_candidates(self):
        from tests.native_pg_metrics import trace_statements
        from tests.test_peer_records import need
        client = self.t.bob
        grant = client.sync()["grant"]
        ids = [self.t.key] + [client.publish(dict(need(), title=f"Build item {i}"),
            grant=grant, operation=f"first-link-{i}")["id"] for i in range(45)]
        expected = {self.key: [self.item]}
        with self.t.p.db() as db:
            # Empty and populated tasks on both pages. Keep the newest three
            # of multiple genuinely linked public messages, in the same order.
            for i in (2, 12, 20, 28, 39, 44):
                key = f"peer:{ids[i]}"
                events = [post(db, self.g, f"Task {i} update {j}.") for j in range(1+i%4)]
                for event in events:
                    org_task_threads.bind(db, NOW, "owner", key, self.thread, event)
                expected[key] = events[::-1][:3]

        revision = self.t.p.path.revision()
        seen, cursor = [], None
        with store.database(self.t.p.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            for size in (40, 6):
                with trace_statements() as statements:
                    page = view.overview(db, NOW+2, self.sam, before=cursor)
                assert_read_only(statements)
                self.assertEqual(len(page["tasks"]), size)
                for card in page["tasks"]:
                    self.assertEqual(card["links"], [dict(thread=self.thread, id=event)
                                     for event in expected.get(card["key"], [])])
                    seen.append(card["key"])
                self.assertEqual(sum("SELECT thread,event FROM org_task_threads" in q for q in statements), 1)
                cursor = page.get("before")
        self.assertEqual(seen, [f"peer:{key}" for key in reversed(ids)])
        self.assertIsNone(cursor)
        self.assertEqual(self.t.p.path.revision(), revision)

    def test_task_pages_share_first_link_ancestry_by_current_room(self):
        from tests.native_pg_metrics import trace_statements
        from tests.test_peer_records import need
        from studio import org_personal

        client=self.t.bob
        grant=client.sync()["grant"]
        ids=[self.t.key]+[client.publish(dict(need(),title=f"Fictional build item {i}"),grant=grant,
                                       operation=f"dense-visibility-{i}")["id"] for i in range(45)]
        expected={}
        with self.t.p.db() as db:
            other=create(db,"Second invited room",[self.worker,"coordinator"])
            other_thread=f"group:{other}"
            old=post(db,other,"Before the second invitation.")
            org_task_threads.bind(db,NOW,"owner",self.key,other_thread,old)
            self.assertEqual(add(db,other),self.sam)
            rooms=(self.g,other)
            roots={}
            for room in rooms:
                root=post(db,room,"Shared valid discussion root.")
                for n in range(12):
                    root=post(db,room,f"Shared ancestor {n}.",parent=root)
                roots[room]=root
            held={room:post(db,room,"Held source fixture.") for room in rooms}
            for i,ident in enumerate(ids):
                key=f"peer:{ident}"
                events=[]
                for j in range(4):
                    room=rooms[(i+j)%2]
                    event=post(db,room,f"Valid task {i} update {j}.",parent=roots[room])
                    thread=f"group:{room}"
                    org_task_threads.bind(db,NOW,"owner",key,thread,event)
                    events.append(dict(thread=thread,id=event))
                if i%8==0:
                    # Current candidate pages start with hidden descendants.
                    # Keep the existing per-task cursor retry for older links.
                    for j in range(3):
                        room=rooms[(i+j)%2]
                        event=post(db,room,f"Held descendant {i} {j}.",parent=held[room])
                        org_task_threads.bind(db,NOW,"owner",key,f"group:{room}",event)
                expected[key]=events[::-1]
            for event in held.values():
                org_personal.isolate(db,event,{})
            # The writer still follows the original per-task lookup path.
            first=view.overview(db,NOW+2,self.sam)
            second=view.overview(db,NOW+2,self.sam,before=first["before"])

        def check(db,before,prior,chain_limit,link_limit):
            self.assertTrue(db.repeatable_snapshot)
            with trace_statements() as sql:
                data=view.overview(db,NOW+2,self.sam,before=before)
            assert_read_only(sql)
            self.assertEqual(data,prior)
            self.assertLessEqual(sum("WITH RECURSIVE chain(event,reply_to)" in q for q in sql),chain_limit)
            self.assertEqual(sum("SELECT thread,event FROM org_task_threads" in q for q in sql),link_limit)
            return data

        with store.database(self.t.p.path) as db:
            recent=check(db,None,first,16,6)
            older=check(db,recent["before"],second,7,2)
            self.assertEqual((len(recent["tasks"]),len(older["tasks"])),(40,6))
            self.assertNotIn("before",older)
            for card in recent["tasks"]+older["tasks"]:
                self.assertEqual(card["links"],expected[card["key"]][:3])

        with self.t.p.db() as db:
            remove(db,other,self.sam)
            self.assertEqual(add(db,other),self.sam)
            fresh=post(db,other,"Only this new stay update.")
            key=f"peer:{ids[-1]}"
            org_task_threads.bind(db,NOW,"owner",key,other_thread,fresh)
            prior=view.overview(db,NOW+2,self.sam)
        with store.database(self.t.p.path) as db:
            recent=check(db,None,prior,10,6)
            for card in recent["tasks"]:
                wanted=[link for link in expected[card["key"]] if link["thread"]!=other_thread]
                if card["key"]==key:
                    wanted=[dict(thread=other_thread,id=fresh),*wanted]
                self.assertEqual(card["links"],wanted[:3])

    def test_task_cursor_breaks_same_second_ties_and_rechecks_visibility_after_closure(self):
        from tests.test_peer_records import need
        client = self.t.bob
        grant = client.sync()["grant"]
        def publish(n):
            return client.publish(dict(need(),title=f"Build {n}"),grant=grant,operation=f"board-{n}")["id"]
        def read(**query):
            with store.database(self.t.p.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                return view.overview(db,NOW+2,self.sam,**query)
        ids = [self.t.key]+[publish(n) for n in range(39)]
        exact = read()
        self.assertEqual(len(exact["tasks"]),40)
        self.assertNotIn("before",exact)
        ids.extend(publish(n) for n in range(39,82))
        first = read()
        self.assertEqual([t["key"] for t in first["tasks"]],[f"peer:{key}" for key in ids[-40:][::-1]])
        self.assertEqual(first["before"],f"{NOW}:{ids[-40]}")
        client.close(ids[-40],grant=grant,operation="close-boundary")
        self.t.p.now += 1
        newer = publish(82)
        self.assertEqual(read()["tasks"][0]["key"],f"peer:{newer}")
        second = read(before=first["before"])
        third = read(before=second["before"])
        self.assertEqual([len(page["tasks"]) for page in (first,second,third)],[40,40,3])
        self.assertNotIn("before",third)
        self.assertEqual([t["key"] for page in (first,second,third) for t in page["tasks"]],
                         [f"peer:{key}" for key in reversed(ids)])
        self.assertEqual([t["links"] for t in third["tasks"] if t["key"]==self.key],
                         [[dict(thread=self.thread,id=self.item)]])
        self.assertEqual(first["channels"],third["channels"])
        with self.t.p.db() as db:
            db.execute("INSERT INTO org_simulated_events VALUES(%s)",(self.item,))
        self.assertEqual(read(before=second["before"])["tasks"][-1]["links"],[])
        self.t.p.share(False)
        paused = read(before=first["before"])
        self.assertEqual(paused["tasks"],[])
        self.assertNotIn("before",paused)
        with self.t.p.db() as db:
            remove(db,self.g,self.sam)
        self.assertRaises(PermissionError,read,before=first["before"])

    def test_invalid_task_cursor_does_not_fall_back_to_the_first_page(self):
        with self.t.p.db() as db:
            for bad in (0,True,[],{},"","1","1:","-1:1","1:0","1:02","01:1","1:2:3",
                        "1:peer:2","9"*19+":1","1:"+"9"*19,"１:2","1:2\n"):
                with self.subTest(value=bad):
                    self.assertRaises(ValueError,view.overview,db,NOW,self.sam,before=bad)
