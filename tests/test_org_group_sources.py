"""Historical group source pins and current owner/history/audience projections."""
from unittest import TestCase
from tests import archived_review_fixture

from tests import historical_delivery_fixture
from studio import org_chat, org_groups, org_group_sources, org_knowledge, org_review_links, org_store as store
from tests import org_quality_fixture as q, test_org_review_memory as memory

PEER="auxpow"
TITLE="Result — "+memory.FACT
QUOTE="The heading says «"+memory.FACT+"»"
OPEN="Check the heading for the demo. No reply needed."
AGENDA="The release agenda has moved to Thursday."


def room(title=TITLE,body=OPEN,member=PEER):
    return dict(action="create_group",title=title,body=body,members=[member],teams=[])


class GroupSources(TestCase):
    def setUp(self):
        self.t=archived_review_fixture.ArchivedReview()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f,self.boss=self.t.f,self.t.boss
        self.job,self.source=self.t.result()

    def _context(self, db, actor):
        who=store.member(db,actor)
        messages,work,projects=historical_delivery_fixture.packet(db,actor,now=self.f.now)
        contacts=[dict(id=key) for key in {who["parent_id"],*(m.get("sender") for m in messages)} if key]
        context=dict(you=dict(id=actor),contacts=contacts,messages=messages,my_work=work,projects=projects)
        org_chat.prepare(db,who,context,now=self.f.now)
        return context

    def launch(self,*posts):
        # Explicit earlier reviewed head and opening/coalesced subject. The
        # shared history readers must keep exactly these old source links.
        context=self.t.reviewed(self.job)
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,self.boss)
            for index,post in enumerate(posts):
                packet=self._context(db,self.boss)
                packet.update({k:v for k,v in context.items() if k not in ("contacts","group_chats")})
                # Seed retained historical subjects explicitly. Current signed
                # speech chooses an exact channel and has no body classifier.
                if index == 0:
                    room_id=org_chat.change(db,self.f.now,post,actor=self.boss)["group_id"]
                receipt=org_chat.post(db,self.f.now,dict(group_id=room_id,revision=1,body=post["body"]),
                                      actor=self.boss,passive=True,subject=post["title"])
                if index == 0:
                    receipt["created_room"]=room_id
                org_group_sources.bind(db,packet,receipt,post)
            store.event(db,self.f.now,self.boss,"handoff","Agenda",AGENDA,peer=PEER)

    def history(self,thread="group:1"):
        with store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now+2,thread)

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,now=self.f.now+1,title="Correction",
                                    body="Red v12 failed verification.",source="Second trial")

    def join(self):
        self.launch(room(member=q.AUTHOR))
        self.f.owner_action("add_group",group_id=1,revision=1,members=[PEER])

    def watch(self):
        with store.database(self.f.path) as db:
            return org_group_sources.mask(db,{1:{"title":TITLE}})

    def quote(self, actor, context):
        """Historical downstream export admits a link only from an actually shown source."""
        with store.database(self.f.path,write=True) as db:
            key=store.event(db,self.f.now,actor,"handoff","Quote",QUOTE,peer=self.boss)
            jobs=org_review_links.dependencies(db,context,dict(to=self.boss,body=QUOTE),prior=True)
            org_review_links.bind(db,key,jobs)
            return key

    def test_exact_participant_room_preserves_held_heading_and_complete_grants(self):
        from studio import org_people
        self.join()
        with store.database(self.f.path,write=True) as db:
            actor=org_people.change(db,self.f.now,dict(action="add",group_id=1,revision=2,
                name="Sam Miller",email="sam@example.org"),owner="owner@example.org")["id"]
        with store.database(self.f.path) as db:
            before=org_people.channels(db,actor)
            self.assertEqual(org_people.channels(db,actor,room=1),before)
            self.assertEqual(before[0]["title"],TITLE)
        self.correct()
        with store.database(self.f.path) as db:
            current=org_people.channels(db,actor)
            self.assertEqual(org_people.channels(db,actor,room=1),current)
            self.assertEqual(current[0]["title"],"Group #1 · source on hold")
            self.assertEqual(org_people.channels(db,actor,room=2),[])
            self.assertEqual(current[0]["joined_after"],before[0]["joined_after"])

    def test_title_after_membership_change_survives_paging_but_not_correction(self):
        self.join()
        with store.database(self.f.path) as db:
            context=self._context(db,PEER)
            chat,=context["group_chats"]
            self.assertEqual((chat["revision"],chat["title"],chat["earlier"],chat["posts"]),(2,TITLE,[],[]))
            self.assertNotIn(memory.FACT,str(context["messages"]))
        self.quote(PEER,context)
        self.correct()
        self.f.restart()
        self.assertNotIn(memory.FACT,str(self.history()))
        pair=self.history(org_chat.pair(self.boss,PEER))
        self.assertEqual(pair["items"][0]["body"],AGENDA)
        self.assertTrue(pair["items"][1]["held"])
        self.assertEqual(self.f.one("SELECT title FROM org_chat_groups")[0],TITLE)
        with store.database(self.f.path) as db:
            self.assertNotIn(memory.FACT,str(self._context(db,PEER)["group_chats"]))

    def test_withdrawn_coalesced_subject_does_not_replace_or_hide_room_name(self):
        self.launch(room("Weekly updates","For reference only. Week one."),room())
        with store.database(self.f.path) as db:
            packet=self._context(db,PEER)
            self.assertEqual(packet["group_chats"][0]["posts"][1]["subject"],TITLE)
        self.quote(PEER,packet)
        self.t.withdraw(self.source)
        self.assertTrue(self.history(org_chat.pair(self.boss,PEER))["items"][-1]["held"])
        page=self.history()
        self.assertEqual(page["group"]["title"],"Weekly updates")
        self.assertTrue(page["items"][1]["held"])
        self.assertNotIn(memory.FACT,str(page))

    def test_coalesced_subject_inside_visible_quoted_post_is_a_source_too(self):
        self.launch(room("Weekly updates","For reference only. Week one."),room())
        with store.database(self.f.path,write=True) as db:
            packet=self._context(db,PEER)
            post=packet["group_chats"][0]["posts"][1]
            org_chat.mark_received(db,PEER,packet)
            for i in range(4):
                org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body=f"Agenda {i}."),actor=self.boss)
            org_chat.mark_received(db,PEER,self._context(db,PEER))
            org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body="A related update.",
                          reply_to=post["id"]),actor=self.boss)
            context=self._context(db,PEER)
            self.assertEqual(context["group_chats"][0]["posts"][0]["reply"]["subject"],TITLE)
        self.quote(PEER,context)
        self.correct()
        self.assertTrue(self.history(org_chat.pair(self.boss,PEER))["items"][-1]["held"])

    def test_later_independent_post_keeps_its_body_without_replaying_the_opening_title(self):
        self.launch(room())
        update="The agenda now includes a spelling check. No reply needed."
        with store.database(self.f.path,write=True) as db:
            org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body=update),actor=self.boss)
        self.correct()
        self.f.restart()
        self.assertNotIn(memory.FACT,str(self.history()))
        self.assertIn(update,str(self.history()))

    def test_independent_group_reply_mention_and_owner_history_keep_their_own_text(self):
        self.launch(room())
        question=self.f.owner_action("group_message",group_id=1,revision=1,body="@Bina Voss When is the review?")["event_id"]
        text="@owner "+AGENDA
        from studio import org_arrival_mail
        with store.database(self.f.path,write=True) as db:
            org_arrival_mail._deliver(db,self.f.now,PEER,
                dict(id=question,kind="group",group_id=1,revision=1,can_reply=True),text)
        self.correct()
        page=self.history()
        self.assertTrue(page["items"][0]["held"])
        self.assertEqual(page["items"][-1]["body"],text)
        self.assertNotIn(memory.FACT,str(page))
        with store.database(self.f.path) as db:
            inbox=org_chat.inbox(db,self.f.now+2)
            self.assertEqual(inbox["latest"][0]["thread"],"group:1")
            for shown in (inbox,org_chat.index(db,self.f.now+2)):
                self.assertIn("Group #1",str(shown))
                self.assertNotIn(memory.FACT,str(shown))

    def test_body_and_heading_can_depend_on_different_tasks(self):
        other,source=self.t.result(PEER)
        self.t.reviewed(other)
        self.launch(room(body=f"Check task #{other}. No reply needed."))
        self.t.withdraw(source)
        page=self.history()
        self.assertTrue(page["items"][0]["held"])
        self.assertEqual(page["group"]["title"],TITLE)
        self.correct()
        self.assertNotIn(memory.FACT,str(self.history()))

    def test_withdrawal_expires_a_group_vote_but_does_not_close_the_room(self):
        self.launch(room())
        with store.database(self.f.path) as db:
            packet=self._context(db,PEER)
            self.assertTrue(packet["group_chats"][0]["status"]["can_agree"])
        self.correct()
        with store.database(self.f.path,write=True) as db:
            with self.assertRaises(store.Conflict):
                org_groups.dispatch(db,self.f.now,store.member(db,PEER),
                    dict(action="conclude_group",group_id=1),packet)
            fresh=self._context(db,PEER)["group_chats"][0]
            self.assertFalse(fresh.get("status",{}).get("can_agree"))
            org_chat.post(db,self.f.now,dict(group_id=1,revision=1,body=AGENDA),actor=self.boss)
            current=self._context(db,PEER)["group_chats"][0]
            self.assertTrue(current["status"]["can_agree"])
            self.assertIn(AGENDA,str(current["posts"]))
            self.assertNotIn(memory.FACT,str(current))

    def test_exact_title_watch_invalidated_only_by_its_own_source_or_proof(self):
        _,other=self.t.result("engineering")
        self.join()
        watch=self.watch()
        self.assertTrue(watch)
        self.t.withdraw(other)
        with store.database(self.f.path) as db:
            self.assertTrue(org_group_sources.current(db,watch))
        # An immutable archived invalidation marker is already on record.
        # The current read path must hold this exact title even without an
        # old quality writer/trigger or an ordinary note withdrawal.
        with store.database(self.f.path,write=True) as db:
            db.execute("""CREATE TABLE org_task_provenance(
                job BIGINT PRIMARY KEY REFERENCES org_task_tests(job), declared BIGINT NOT NULL,
                observed TEXT NOT NULL DEFAULT '{}', credit TEXT NOT NULL DEFAULT '',
                trial_rule TEXT NOT NULL DEFAULT '{}')""")
            db.execute("""CREATE TABLE org_task_runs(
                job BIGINT NOT NULL REFERENCES org_task_tests(job), request BIGINT NOT NULL,
                execution BIGINT NOT NULL, source_note BIGINT NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(job,request), UNIQUE(job,execution))""")
            db.execute("INSERT INTO org_task_provenance(job,declared) VALUES(%s,%s)",
                       (self.job,self.f.now))
            db.execute("INSERT INTO org_task_runs VALUES(%s,%s,%s,%s,'')",
                       (self.job,1,1,self.source))
            self.assertIsNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=%s",
                                         (self.source,)).fetchone()[0])
        with store.database(self.f.path) as db:
            self.assertFalse(org_group_sources.current(db,watch))
        self.assertNotIn(memory.FACT,str(self.history()))
