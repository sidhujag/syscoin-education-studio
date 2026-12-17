"""Synthetic media, no provider, no browser, no remote storage."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET

from studio import (cloud_briefing,org_briefs,org_coordination,org_delivery,org_projects,
                    org_store as store,org_storyboard as media,org_work)


NOW=1700000000
SOURCE={"title":"Source","url":"https://syscoin.org"}
RELEASE={"title":"Release","url":"https://github.com/syscoin/syscoin/releases/tag/v0.0.1"}
LEGACY={"frames":[dict(scene="studio",caption="First"),dict(scene="outdoors",caption="Second")]}


def lesson():
    return {"language":"en","rights":"original",
            "frames":[dict(scene="studio",caption="A proposal is a plan. What changes for users?",
                           stage="proposed",source=1,member_ids=["coordinator"]),
                      dict(scene="workshop",caption="Check the proposal against a test case.",
                           stage="educational",source=1),
                      dict(scene="outdoors",caption="A test result is evidence for that setup only.",
                           stage="educational",source=1)],
            "subtitles":{"es":["Una propuesta es un plan. ¿Qué cambia para los usuarios?",
                               "Compara la propuesta con un caso de prueba.",
                               "El resultado solo respalda esa configuración."]}}


class Board(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.swarm=SimpleNamespace(db_path=Path(tmp.name)/"studio.db")
        store.init(self.swarm.db_path,NOW)
        self.project=None
        self.work=0

    def db(self):
        return store.database(self.swarm.db_path,write=True)

    def save(self,story=None,links=None,*,attach=True,title="Teach setup"):
        spec=dict(kind="storyboard",title=title,body="Two scenes",revision_of=self.work,
                  code="PRIVATE_PROGRAM",fixture=json.dumps(story or lesson(),ensure_ascii=False))
        with self.db() as db:
            self.work=org_work.save(db,NOW+3,store.member(db,"marketing"),
                                     org_work.prepare(spec,{}),[SOURCE] if links is None else links,
                                     reader="PRIVATE_READER")
            if self.project is None:
                self.project=db.execute("""INSERT INTO org_projects
                     (proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at,work_id)
                     VALUES('coordinator','coordinator','marketing','Campaign','Storyboard','active',?,?,?)""",
                     (NOW+1,NOW+3,self.work)).lastrowid
            elif attach:
                db.execute("UPDATE org_projects SET work_id=? WHERE id=?",(self.work,self.project))

    def details(self):
        return cloud_briefing.details(self.swarm,f"project:{self.project}",NOW+12)

    def args(self):
        info=self.details()["work"]["media"]
        return {k:info[k] for k in ("project_id","work_id","pin","review_id")}

    def action(self,fields,action="export",**extra):
        return media.action(self.swarm,dict(fields,action=action,**extra),NOW+14)

    def approve(self,fields):
        return self.action(fields,"approve",rights=True,claims=True)

    def attach(self):
        with self.db() as db:
            action=dict(action="update",id=self.project,title="",status="",lead_id="",
                        body="Attached for review.")
            org_projects.apply(db,store.member(db,"marketing"),NOW+4,action,self.work)

    def manager(self,inspect=True,actor="coordinator",without_excerpts=False):
        with self.db() as db:
            project=dict(action="update",id=self.project,title="",status="done",
                         lead_id="",body=f"Approve media #{self.work}\nI checked the captions against each source.")
            packet={"inspect":org_delivery._item(db,actor,self.work)} if inspect else {}
            if without_excerpts:
                packet["inspect"].pop("media_evidence",None)
            org_projects.apply(db,store.member(db,actor),NOW+9,project,
                               context={"my_work":packet,"projects":[{"id":self.project}]})

    def publish(self,fields,manager=False):
        with self.db() as db:
            return media.export(db,NOW+15,self.project,fields["work_id"],fields["pin"],
                                for_publication=True,allow_manager=manager)

    def test_storyboard(self):
        self.save(LEGACY)
        work=self.details()["work"]
        self.assertEqual(work["id"],self.work)
        self.assertEqual(work["kind"],"storyboard")
        self.assertEqual(work["sources"],[SOURCE])
        self.assertEqual([f["caption"] for f in work["story"]["frames"]],["First","Second"])
        self.assertNotIn("PRIVATE_",json.dumps(work))
        packet=self.action(self.args(),language="und")
        self.assertEqual(len(packet["frames"]),2)
        self.assertIn("First",packet["vtt"])
        self.assertTrue(work["media"]["issues"])
        self.assertRaises(store.Conflict,self.approve,self.args())

    def test_autonomous_save_and_portability(self):
        self.save()
        with self.db() as db:
            self.assertEqual([x[0] for x in db.execute("SELECT language FROM org_story_renders "
                                                       "WHERE work=? ORDER BY language",(self.work,))],["en","es"])
        fields=self.args()
        en=self.action(fields,language="en")
        es=self.action(fields,language="es")
        self.assertEqual(en["duration_ms"],es["duration_ms"])
        self.assertEqual(en["source"],es["source"])
        self.assertNotIn("member_ids",str(en))
        self.assertNotIn("Two scenes",str(en))
        self.assertNotIn("PRIVATE_",str(en))
        self.assertNotIn("coordinator",str(en))
        self.assertIn("¿Qué",es["vtt"])
        self.assertIn("configuración",es["svg"])
        self.assertNotIn("¿Qué",en["vtt"])
        self.assertNotEqual(es["frames"][0]["svg"],es["frames"][1]["svg"])
        for packet in [en,es]:
            self.assertIn('repeatCount="indefinite"',packet["svg"])
            for data in [packet,*packet["frames"]]:
                self.assertNotIn("href",data["svg"])
                ET.fromstring(data["svg"])
        self.assertRaises(ValueError,self.action,fields,language="de")
        self.assertEqual(self.action(fields,language="es"),es)
        with self.db() as db:
            db.execute("DELETE FROM org_story_renders WHERE work=?",(self.work,))
        self.assertEqual(self.action(fields,language="es"),es)

    def test_subtitle_and_svg_are_text(self):
        data=lesson()
        data["subtitles"]["de"]=["<script> & -->\n Test","Zwei","Ende"]
        self.save(data)
        out=self.action(self.args(),language="de")
        for key in ["vtt","svg"]:
            self.assertIn("&lt;script&gt; &amp; --&gt; Test",out[key])
            self.assertNotIn("<script>",out[key])
        self.assertEqual(out["vtt"].count("-->"),3)

    def test_owner_review_holds_and_stale_receipts(self):
        self.save()
        old=self.args()
        self.assertRaises(store.Conflict,self.publish,old)
        self.assertRaises(store.Conflict,self.action,old,"approve",rights=True,claims=False)
        self.assertTrue(self.approve(old)["ready"])
        self.assertEqual(self.publish(old)["pin"],old["pin"])
        self.assertRaises(store.Conflict,self.action,old,language="en")
        current=self.args()
        self.assertFalse(self.action(current,"hold")["ready"])
        self.assertRaises(store.Conflict,self.publish,current,True)
        self.assertRaises(store.Conflict,self.approve,current)
        self.assertRaises(ValueError,self.manager)
        self.assertFalse(self.details()["work"]["media"]["issues"])

    def test_hold_follows_work_and_release_requires_a_new_review_in_each_project(self):
        self.save(links=org_briefs.marketing(None,NOW)["sources"])
        self.attach()
        first=self.project
        self.approve(self.args())
        with self.db() as db:
            second=org_projects.apply(db,store.member(db,"coordinator"),NOW+3,
                dict(action="create",id=0,title="Training",lead_id="marketing",status="active",
                     body="Also use the lesson in the training guide."))
        self.project=second
        self.attach()
        self.manager()
        green=self.args()
        self.publish(green,True)
        self.project=first
        self.action(self.args(),"hold")
        held=self.args()
        self.assertRaises(store.Conflict,self.approve,held)
        self.project=second
        self.assertEqual(self.details()["work"]["media"]["review"],"held")
        self.assertRaises(store.Conflict,self.publish,green,True)
        self.assertRaises(store.Conflict,self.action,green,"release")
        self.assertRaises(ValueError,self.manager)
        with self.db() as db:
            self.assertEqual(org_delivery._item(db,"coordinator",self.work)["media_review"],"held")
        cleared=self.action(self.args(),"release")
        self.assertEqual((cleared["review"],cleared["ready"]),("pending",False))
        self.assertRaises(store.Conflict,self.publish,self.args(),True)
        self.assertRaises(store.Conflict,self.action,self.args(),"release")
        self.assertTrue(self.approve(self.args())["ready"])
        self.project=first
        self.assertRaises(store.Conflict,self.action,held,"release")
        self.assertEqual(self.details()["work"]["media"]["review"],"pending")
        self.assertRaises(store.Conflict,self.publish,self.args(),True)
        self.manager()
        self.publish(self.args(),True)
        self.project=second
        self.assertEqual(self.details()["work"]["media"]["review"],"owner")

    def test_review_packet_predating_hold_cannot_sign_off_after_clearance(self):
        self.save(links=org_briefs.marketing(None,NOW)["sources"])
        self.attach()
        with self.db() as db:
            prior=org_delivery._item(db,"coordinator",self.work)
        self.action(self.args(),"hold")
        self.action(self.args(),"release")
        with self.assertRaisesRegex(ValueError,"current storyboard"),self.db() as db:
            decision=dict(action="update",id=self.project,title="",lead_id="",status="done",
                          body=f"Approve media #{self.work}\nI checked the guide.")
            org_projects.apply(db,store.member(db,"coordinator"),NOW+17,decision,
                               context={"my_work":{"inspect":prior}})
        self.assertEqual(self.details()["status"],"active")
        self.manager()

    def test_manager_requires_actual_current_direct_report_and_separate_scope(self):
        self.save(links=org_briefs.marketing(None,NOW)["sources"])
        self.assertRaises(ValueError,self.manager)  # unconfirmed legacy attachment
        self.attach()
        self.assertRaises(ValueError,self.manager,True,"coordinator",True)
        self.assertRaises(ValueError,self.manager,False)
        self.assertRaises(ValueError,self.manager,True,"marketing")
        self.manager()
        current=self.args()
        self.assertEqual(self.details()["work"]["media"]["review"],"manager")
        self.assertRaises(store.Conflict,self.publish,current)
        self.assertEqual(self.publish(current,True)["pin"],current["pin"])

    def test_licensed_or_released_requires_owner(self):
        self.save(dict(lesson(),rights="licensed",license_source=1))
        self.assertRaises(store.Conflict,self.approve,self.args())
        self.save(dict(lesson(),rights="licensed",license_source=2),links=[
            SOURCE,dict(title="Illustration license",url="https://example.org/license")])
        self.assertRaises(ValueError,self.manager)
        self.assertTrue(self.approve(self.args())["ready"])
        data=lesson()
        data["frames"][0].update(stage="released",caption="Version 0.0.1 shipped.")
        self.save(data)
        self.assertRaises(store.Conflict,self.approve,self.args())
        self.save(data,[RELEASE])
        self.assertRaises(ValueError,self.manager)
        self.assertTrue(self.approve(self.args())["ready"])

    def test_source_stage_and_translation(self):
        data=lesson()
        data["subtitles"]["es"][1]="Se lanzó hoy."
        for story,links in ((data,[SOURCE]),(lesson(),[]),(lesson(),[dict(SOURCE,url="file:///private")]),
                            (dict(lesson(),rights="unknown"),[SOURCE])):
            self.save(story,links)
            self.assertRaises(store.Conflict,self.approve,self.args())
        self.save(links=[dict(SOURCE,url="https://example.org/")])
        self.assertRaises(ValueError,self.manager)
        self.assertTrue(self.approve(self.args())["ready"])

    def test_new_revision_retires_old_even_before_attachment(self):
        self.save()
        self.approve(self.args())
        prior=self.args()
        self.save(attach=False)
        self.assertNotIn("work",self.details())
        self.assertRaises(store.Conflict,self.publish,prior)
        self.assertRaises(store.Conflict,self.action,prior,language="en")
        with self.db() as db:
            db.execute("UPDATE org_projects SET work_id=? WHERE id=?",(self.work,self.project))
        info=self.details()["work"]["media"]
        self.assertEqual((info["supersedes"],info["review"]),(prior["work_id"],"pending"))
        self.assertNotEqual(info["pin"],prior["pin"])
        self.assertRaises(store.Conflict,self.publish,self.args())
        self.assertEqual(self.args()["pin"],self.approve(self.args())["pin"])

    def test_simulation_or_withdrawal_blocks_every_revision(self):
        self.save()
        initial=self.work
        self.save()
        self.approve(self.args())
        old=self.args()
        with self.db() as db:
            db.execute("INSERT INTO org_simulated_work VALUES(?)",(initial,))
        self.assertNotIn("work",self.details())
        self.assertRaises(store.Conflict,self.publish,old)
        with self.db() as db:
            db.execute("DELETE FROM org_simulated_work WHERE id=?",(initial,))
            key=org_coordination.create(db,NOW+3,dict(track="engineering",title="Held brief",
                                                   body="Private instructions."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('work',?,?)",(initial,key))
            org_coordination.owner_review(db,NOW+4,dict(project_id=key,
                revision=org_coordination.brief(db,key)["revision"],decision="archive"))
        self.assertNotIn("work",self.details())
        self.assertRaises(store.Conflict,self.publish,old)
        self.assertRaises(store.Conflict,self.action,old,language="es")

    def test_same_second_revision_and_receipt_invalidation(self):
        self.save()
        prior=self.args()
        card=cloud_briefing.read(self.swarm,NOW+5)["items"][0]
        self.assertEqual(card["media_revision"],[prior["pin"],0])
        self.approve(prior)
        self.assertNotEqual(card["media_revision"],cloud_briefing.read(self.swarm,NOW+5)["items"][0]["media_revision"])
        with self.db() as db:
            db.execute("UPDATE org_work SET sources=? WHERE id=?",(json.dumps([RELEASE]),self.work))
        self.assertRaises(store.Conflict,self.publish,prior)
        self.assertEqual(self.details()["work"]["media"]["review"],"pending")


    def test_testnet_and_activation_are_distinct_from_release(self):
        story=lesson()
        story["frames"][0]["caption"]="Run the sample on testnet."
        self.save(story)
        self.assertRaises(store.Conflict,self.approve,self.args())
        story["frames"][0]["stage"]="testnet"
        self.save(story)
        self.assertRaises(ValueError,self.manager)
        self.assertTrue(self.approve(self.args())["ready"])
        story["frames"][0].update(stage="released",caption="Now live on mainnet.")
        self.save(story,[RELEASE])
        self.assertRaises(store.Conflict,self.approve,self.args())

    def test_corrupt_receipt_or_invalid_track_fails_closed(self):
        self.save()
        with self.db() as db:
            db.execute("UPDATE org_story_renders SET packet=x'01' WHERE work=?",(self.work,))
        self.assertRaises(store.Conflict,self.action,self.args(),language="en")
        for tracks in ({"en":["one","two","three"]},{"es":["one"]},{"x":[]}):
            self.assertRaises(ValueError,self.save,dict(lesson(),subtitles=tracks))

    def test_broken_second_language_cannot_earn_review(self):
        self.save(links=org_briefs.marketing(None,NOW)["sources"])
        self.attach()
        with self.db() as db:
            db.execute("UPDATE org_story_renders SET packet=x'01' WHERE work=? AND language='es'",(self.work,))
        self.action(self.args(),language="en")
        self.assertRaises(store.Conflict,self.approve,self.args())
        self.assertRaises(store.Conflict,self.manager)
        self.assertEqual(self.details()["status"],"active")
        self.assertEqual(self.details()["work"]["media"]["review"],"pending")

    def test_owner_only_and_fresh_confirmation_required(self):
        from studio import cloud
        self.save()
        user=SimpleNamespace(role="viewer")
        service=object.__new__(cloud.Service)
        service.swarm=self.swarm
        service.identity=SimpleNamespace(validate=lambda _,fresh=False:None if fresh else user)
        request=dict(self.args(),action="approve",rights=True,claims=True)
        def post():
            return service.handle("storyboard",request,None,None,"")
        self.assertEqual(post().status_code,403)
        user.role="owner"
        self.assertEqual(post().status_code,428)
        service.identity.validate=lambda _,fresh=False:user
        self.assertTrue(json.loads(post().body)["ready"])
        self.assertRaises(store.Conflict,post)
        self.action(self.args(),"hold")
        request=dict(self.args(),action="release")
        service.identity.validate=lambda _,fresh=False:None if fresh else user
        self.assertEqual(post().status_code,428)
        user.role="viewer"
        self.assertEqual(post().status_code,403)
        self.assertEqual(self.details()["work"]["media"]["review"],"held")
        user.role="owner"
        service.identity.validate=lambda _,fresh=False:user
        self.assertEqual(json.loads(post().body)["review"],"pending")


class Corrections(unittest.TestCase):
    """Drive actor selection, actual work saves, project updates and cold owner reads."""
    def setUp(self):
        from tests import test_org_runtime as runtime
        self.t=t=runtime.OrganizationRuntime()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.update("UPDATE org_minds SET next_at=?,review_at=0",t.now+2*store.DAY)
        self.turn("engineering-team","Assign an installer guide to RPC.",
                  project=dict(action="create",id=0,title="Installer guide",lead_id="rpc",
                               status="active",body="Prepare a bilingual illustrated guide."))
        self.turn("rpc",read="media")

    def turn(self,actor,body="",**answer):
        t=self.t
        if body:
            t.owner_action("message",member_id=actor,body=body)
        self.assertTrue(t.tick(after=5,**answer))
        self.assertEqual(t.sent[-1]["you"]["id"],actor)
        t.restart()
        return t.sent[-1]

    def update(self,**changes):
        return dict(dict(action="update",id=1,title="",lead_id="",status="",
                         body="Checked the installer.",attach_work=-1),**changes)

    def draft(self,previous=0,**changes):
        story=dict(lesson(),**changes)
        story["subtitles"]["es"][0]="Elige el instalador correcto."
        return dict(kind="storyboard",title="First steps",body="Installing offline.",revision_of=previous,
                    code="Private planning only.",fixture=json.dumps(story))

    def current(self):
        return cloud_briefing.details(self.t.swarm,"project:1",self.t.now)

    def submit(self,read=""):
        self.turn("rpc","Attach the storyboard to Project #1.",project=self.update(),
                  deliverable=self.draft(),read=read)
        return self.current()["work"]

    def test_source_numbers_stay_pinned_until_explicit_switch(self):
        first=self.submit(read="developers")
        packet=self.turn("rpc","Correct Work #1 in Project #1.",project=self.update(),read="developers",
                         deliverable=self.draft(1))
        revised=self.current()["work"]
        self.assertNotEqual(first["sources"],packet["last_read"]["sources"])
        self.assertEqual(revised["sources"],first["sources"])
        with store.database(self.t.path) as db:
            output=media.export(db,self.t.now,1,2,revised["media"]["pin"],"es")
        self.assertEqual(output["source"]["sources"],first["sources"])
        packet=self.turn("rpc","Use the new guide for Work #2 on Project #1.",
                         project=self.update(),deliverable=self.draft(2,citation_source="last_read"))
        changed=self.current()["work"]
        self.assertEqual(changed["sources"],packet["last_read"]["sources"])
        self.assertNotEqual(changed["sources"],first["sources"])
        self.assertNotIn("citation_source",changed["story"])

    def test_unavailable_replacement_preserves_reviewed_preview_and_render(self):
        first=self.submit(read="activity")
        fields={k:first["media"][k] for k in ("project_id","work_id","pin","review_id")}
        media.action(self.t.swarm,dict(fields,action="approve",rights=True,claims=True),self.t.now)
        before=self.current()
        self.turn("rpc","Replace sources on Work #1 in Project #1.",project=self.update(),
                  deliverable=self.draft(1,citation_source="last_read"))
        self.assertEqual(self.current(),before)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_work")[0],1)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_story_renders")[0],2)
        self.assertIn("replacement sources",self.t.one(
            "SELECT body FROM org_events WHERE kind='blocked' ORDER BY id DESC LIMIT 1")[0])

    def test_reassignment_failed_old_writer_then_successful_new_lead(self):
        first=self.submit()
        self.turn("engineering-team","Transfer Project #1 to operations.",
                  project=self.update(lead_id="operations",attach_work=0))
        before=self.current()
        self.turn("rpc","Correct Work #1 in Project #1.",project=self.update(),deliverable=self.draft(1),
                  report="The correction was attached.",memory="I attached a correction.",
                  messages=[dict(to="engineering-team",subject="Corrected",body="Replacement.",attach_work=-1)])
        self.assertEqual(self.current(),before)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_work")[0],1)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_story_renders")[0],2)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_events WHERE title='Corrected'")[0],0)
        self.assertIn("Project change not applied",self.t.one(
            "SELECT body FROM org_events WHERE kind='blocked' ORDER BY id DESC LIMIT 1")[0])
        packet=self.turn("operations","Create your own corrected storyboard from Work #1 in Project #1.",
                         project=self.update(),deliverable=self.draft())
        self.assertNotIn("Private planning only.",json.dumps(packet))
        fresh=self.current()["work"]
        self.assertEqual((fresh["id"],fresh["version"],fresh["media"]["author"]),(2,1,"operations"))
        self.assertIsNone(fresh["media"]["supersedes"])
        self.assertEqual(fresh["sources"],first["sources"])
        self.assertEqual(fresh["media"]["review"],"pending")

    def test_stale_submission_cannot_earn_signoff_until_attached(self):
        self.submit()
        self.turn("rpc","Save a private correction to Work #1.",deliverable=self.draft(1))
        self.assertIn("out of date",self.current()["work_notice"])
        for body in ("Reviewed the installer.","Approve media #1\nEvery claim checked."):
            packet=self.turn("engineering-team","Review Project #1.",
                             project=self.update(body=body,status="done",attach_work=0))
            self.assertTrue(packet["projects"][0]["stale_media"])
            seen=packet["my_work"]["inspect"]
            self.assertTrue(seen["stale_media"])
            self.assertNotIn("current_for",seen)
            self.assertEqual(seen["historical_for"],[1])
            self.assertNotIn("Private planning only.",json.dumps(packet))
            self.assertEqual(self.current()["status"],"active")
            self.assertFalse(self.t.rows("SELECT id FROM org_milestones WHERE kind IN ('accepted','review')"))
        self.turn("rpc","Submit Work #2 to Project #1.",project=self.update(attach_work=2))
        self.turn("engineering-team","Review Project #1 again.",project=self.update(
            status="done",body="Approve media #2\nI checked both languages.",attach_work=0))
        self.assertEqual(self.current()["status"],"done")
        self.assertEqual(self.current()["work"]["media"]["review"],"manager")
        approvals=self.t.rows("SELECT kind,work_id FROM org_milestones WHERE kind IN ('accepted','review')")
        self.assertCountEqual([tuple(row) for row in approvals],[("accepted",2),("review",2)])

    def test_hold_during_review_fences_that_turn_even_after_clearance(self):
        self.submit()
        def decide(action):
            view=self.current()["work"]["media"]
            fields={k:view[k] for k in ("project_id","work_id","pin","review_id")}
            media.action(self.t.swarm,dict(fields,action=action),self.t.now)
        def review(during=None):
            return self.turn("engineering-team","Check Work #1 on Project #1.",during=during,
                             project=self.update(body="I checked the captions.",status="done",attach_work=0))
        seen=review(lambda:decide("hold"))
        self.assertNotIn("media_review",seen["my_work"]["inspect"])
        self.assertEqual(self.current()["work"]["media"]["review"],"held")
        self.assertEqual(self.current()["status"],"active")
        held=review(lambda:decide("release"))
        self.assertEqual(held["my_work"]["inspect"]["media_review"],"held")
        self.assertEqual(self.current()["work"]["media"]["review"],"pending")
        self.assertEqual(self.current()["status"],"active")
        review(lambda:(decide("hold"),decide("release")))
        self.assertEqual(self.current()["status"],"active")
        self.assertFalse(self.t.rows("SELECT id FROM org_milestones WHERE kind IN ('accepted','review')"))
        review()
        self.assertEqual(self.current()["status"],"done")
        # Internal completion never grants publication clearance.
        self.assertEqual(self.current()["work"]["media"]["review"],"pending")


class Hosted(unittest.TestCase):
    def test_zero_message_receipt_with_restart(self):
        """Normal scheduling. Only the decisions are scripted. No owner input or browser."""
        from tests import test_org_runtime as runtime
        t=runtime.OrganizationRuntime()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.tick(project=dict(action="create",id=0,title="Batch data",lead_id="marketing",status="active",
                            body="Teach the batch size example in English and Spanish."))
        t.tick(after=5,read="media",messages=[runtime.mail("coordinator","Two languages?")])
        t.tick(after=5,messages=[runtime.mail("marketing","Yes, both please.")])
        t.restart()
        story=lesson()
        for frame,text in zip(story["frames"],["Example with 5 MiB of data.",
                "The encoder adds 31 bytes and makes three blobs.",
                "Three 32-byte identifiers take 96 bytes, before other costs."]):
            frame.update(caption=text,stage="educational")
        story["subtitles"]={"es":["Ejemplo con 5 MiB de datos.",
             "El codificador añade 31 bytes y forma tres blobs.",
             "Tres identificadores de 32 bytes ocupan 96 bytes, sin otros costes."]}
        t.tick(after=5,project=dict(action="update",id=1,title="",lead_id="",status="",body="Primer ready.",attach_work=-1),
            messages=[dict(runtime.mail("coordinator","Please check all three frames."),attach_work=-1)],
            deliverable=dict(kind="storyboard",title="Batch data",body="One example.",fixture=json.dumps(story)))
        self.assertEqual(t.one("SELECT count(*) FROM org_story_renders")[0],2)
        t.restart()
        def respond(name,model,context,*args,**kwargs):
            if context["you"]["id"]=="coordinator":
                t.answer["project"]=dict(action="update",id=1,title="",lead_id="",status="done",
                    body="Approve media #1\nThe identifiers take 96 bytes in both tracks. Other overhead is separate.")
            return t.provider(name,model,context,*args,**kwargs)
        t.request.side_effect=respond
        for _ in range(10):
            t.tick(after=305)
            if t.sent[-1]["you"]["id"]=="coordinator":
                break
        received=t.sent[-1]["my_work"]["inspect"]
        self.assertIn("96 bytes",received["media_evidence"][0])
        self.assertEqual(received["story"]["subtitles"],story["subtitles"])
        self.assertEqual(t.one("SELECT count(*) FROM org_events WHERE member_id='owner'")[0],0)
        t.restart()
        work=cloud_briefing.details(t.swarm,"project:1",t.now)["work"]
        info=work["media"]
        self.assertEqual(info["review"],"manager")
        with store.database(t.path) as db:
            args=(db,t.now,1,1,info["pin"])
            self.assertFalse(media.readiness(*args)["ready"])
            self.assertTrue(media.readiness(*args,allow_manager=True)["ready"])
            packet=media.export(*args,"es",for_publication=True,allow_manager=True)
            self.assertIn("96 bytes",packet["vtt"])
            self.assertIn("EDUCACIÓN",packet["svg"])
