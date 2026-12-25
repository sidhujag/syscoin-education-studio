"""The author's label stays with a human post, never the right to read it."""
from unittest import TestCase

from studio import cloud_view, org_chat, org_people_chat, org_people_view, org_shared_work, org_store
from tests import test_org_people_view as room, test_worklog


class PeopleAndTasks(TestCase):
    def setUp(self):
        self.w = w = test_worklog.Worklog()
        self.addCleanup(w.doCleanups)
        w.setUp()
        self.now = w.p.now
        with w.p.db() as db:
            self.channel = ch = room.create(db, "Packaging", [w.person, w.other])
            self.thread = "group:" + str(ch)
            self.lee = room.add(db, ch, "Lee Jordan")
            self.post = org_people_chat.post(db,self.now,self.lee,dict(
                group_id=ch,revision=2,body="The installer needs the Pine bundle.",request_id="initial"))["event_id"]
            self.ren = room.add(db, ch, "Ren Lane")
            self.reply = org_people_chat.post(db,self.now,self.lee,dict(group_id=ch,revision=3,reply_to=self.post,
                body="Please check the Spruce installer too.",request_id="extra"))["event_id"]

    def connect(self, event, *, link=True):
        w = self.w
        card = w.owner(item=w.key)["card"]
        request = dict(op="task-link",key=w.key,thread=self.thread,event=event,stamp=card["stamp"],
                       operation=f"choose-{event}-{int(link)}",link=link)
        self.assertEqual(w.owner(**request)["linked"],link)
        self.assertTrue(w.owner(**request)["replay"])

    def test_post_and_reply_roundtrip_under_each_readers_own_grant(self):
        w = self.w
        for event in (self.post,self.reply):
            self.connect(event)
        page = w.owner(item=w.key)
        self.assertEqual([v["id"] for v in page["links"]["items"]],[self.reply,self.post])
        self.assertEqual(page["names"][self.lee],"Lee Jordan")
        self.assertNotIn("@example.org",str(page))
        self.assertEqual(w.bob.worklog(item=w.key)["links"],page["links"])
        self.assertEqual(w.cam.worklog(item=w.key)["links"]["items"],[])
        self.assertEqual([x["name"] for x in w.bob.conversations(thread="task:"+w.key)["items"]],
                         ["Lee Jordan","Lee Jordan"])
        with w.p.db() as db:
            def ids(actor):
                return [v["id"] for v in org_people_view.overview(db,self.now,actor)["tasks"][0]["links"]]
            self.assertEqual(ids(self.lee),[self.reply,self.post])
            self.assertEqual(ids(self.ren),[])  # joined after the root, before the reply
        self.connect(self.reply,link=False)
        self.assertEqual([v["id"] for v in w.owner(item=w.key)["links"]["items"]],[self.post])

    def test_history_and_coordinator_resolve_only_a_channel_author(self):
        w = self.w
        def read(agent, **kwargs):
            return agent.agent.history("installer",transport=w.p.exchange,**kwargs)["studio"]["items"]
        rows = read(w.bob,group="Packaging",person="Lee Jordan")
        self.assertEqual([r["id"] for r in rows],[self.reply,self.post])
        self.assertEqual([r["name"] for r in rows],["Lee Jordan","Lee Jordan"])
        self.assertEqual(read(w.cam,group="Packaging"),[])
        self.assertEqual(read(w.bob,person="Lee Jordan"),[])
        self.assertEqual(read(w.aster,group="Packaging"),[])
        items = w.aster.conversations(thread=self.thread)["items"]
        self.assertEqual([m["sender"] for m in items],[self.lee,self.lee])

    def test_human_author_leaves_and_agent_rejoins(self):
        w = self.w
        self.connect(self.reply)
        with w.p.db() as db:
            room.remove(db,self.channel,self.lee)
            for action in ("remove_group","add_group"):
                org_chat.change(db,self.now,dict(action=action,group_id=self.channel,
                    revision=room.version(db,self.channel),members=[w.person]))
        self.assertEqual(w.bob.worklog(item=w.key)["links"]["items"],[])
        self.assertEqual(w.dan.worklog(item=w.key)["names"][self.lee],"Lee Jordan")
        self.assertNotIn(self.lee,[m["id"] for m in cloud_view.snapshot(w.p.service.swarm,self.now,owner=True)["members"]])
        self.connect(self.reply,link=False)

    def test_only_the_owner_sees_whether_independent_mail_is_paused(self):
        w = self.w
        with w.p.db() as db:
            initial = org_store.settings(db)["goal"]
            org_shared_work.change(db,self.now,initial,False)
            paused_revision=org_shared_work.access(db)["revision"]
        def read(owner):
            return cloud_view.snapshot(w.p.service.swarm,self.now,owner=owner)
        self.assertEqual(read(True)["shared_work"],{"enabled":False,"goal":initial,"revision":paused_revision})
        self.assertNotIn("shared_work",read(False))
        with w.p.db() as db:
            next_goal="Review the latest release candidate"
            org_shared_work.change(db,self.now+1,next_goal,True)
            revision=org_shared_work.access(db)["revision"]
        self.assertEqual(read(True)["shared_work"],{"enabled":True,"goal":next_goal,"revision":revision})
        self.assertGreater(revision,paused_revision)
        self.assertNotIn("shared_work",read(False))
        self.assertNotIn(next_goal,str(read(False)))
