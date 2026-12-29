"""Synthetic media, no provider, no browser, no remote storage."""
from tests import historical_delivery_fixture as historical_delivery
from tests import historical_hosted_receipts as archived
import json
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET

from studio import (cloud_briefing,org_coordination,org_delivery,org_projects,
                    org_store as store,org_storyboard as media,org_work)
from tests import seeded_roster


NOW=1700000000
SOURCE={"title":"Source","url":"https://example.org/reference"}
RELEASE={"title":"Release","url":"https://example.org/release/0.0.1"}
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
        self.swarm=SimpleNamespace(db_path=seeded_roster.init(self,NOW))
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
                     VALUES('coordinator','coordinator','marketing','Campaign','Storyboard','active',%s,%s,%s) RETURNING id""",
                     (NOW+1,NOW+3,self.work)).fetchone()[0]
            elif attach:
                db.execute("UPDATE org_projects SET work_id=%s WHERE id=%s",(self.work,self.project))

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

    def manager(self,inspect=True,actor="coordinator",without_sources=False):
        with self.db() as db:
            project=dict(action="update",id=self.project,title="",status="done",
                         lead_id="",body=f"Approve media #{self.work}\nI checked the captions against each source.")
            packet={"inspect":org_delivery._item(db,actor,self.work)} if inspect else {}
            if without_sources:
                packet["inspect"].pop("sources",None)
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
                                                       "WHERE work=%s ORDER BY language",(self.work,))],["en","es"])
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
            db.execute("DELETE FROM org_story_renders WHERE work=%s",(self.work,))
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
        self.save(links=[SOURCE])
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
        self.save(links=[SOURCE])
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
        self.save(links=[SOURCE])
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
        self.save(data,[])
        self.assertRaises(store.Conflict,self.approve,self.args())
        self.save(data,[RELEASE])
        self.assertRaises(ValueError,self.manager)
        self.assertTrue(self.approve(self.args())["ready"])

    def test_release_needs_public_evidence_before_owner_approval(self):
        story=lesson()
        story["frames"][0].update(stage="released",caption="Version 0.0.1 shipped.")
        self.save(story,[dict(RELEASE,url="https://localhost/staging")])
        draft=self.args()
        self.assertRaises(store.Conflict,self.approve,draft)
        self.assertRaises(store.Conflict,self.publish,draft)
        self.save(story,[dict(RELEASE,url="https://research.example.org:443/releases?id=1")])
        self.assertRaises(store.Conflict,self.approve,draft)
        self.assertTrue(self.approve(self.args())["ready"])

    def test_private_citation_stays_numbered_but_blocks_manager_review_until_corrected(self):
        story=lesson()
        story["frames"][1]["source"]=2
        links=[SOURCE,dict(SOURCE,url="https://notes.internal/review")]
        self.save(story,links)
        self.attach()
        work=self.details()["work"]
        self.assertEqual(work["sources"],links)
        self.assertFalse(work["media"]["routine"])
        self.assertIn("Source 2 needs a public HTTPS link.",work["media"]["issues"])
        self.assertRaises(ValueError,self.manager)
        self.assertRaises(store.Conflict,self.approve,self.args())
        self.assertRaises(store.Conflict,self.publish,self.args(),True)
        self.save(story,[SOURCE,dict(SOURCE,url="https://research.example.org/wetlands")])
        self.attach()
        self.manager()
        current=self.args()
        self.assertEqual(self.publish(current,True)["pin"],current["pin"])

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
            db.execute("UPDATE org_projects SET work_id=%s WHERE id=%s",(self.work,self.project))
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
            db.execute("INSERT INTO org_simulated_work VALUES(%s)",(initial,))
        self.assertNotIn("work",self.details())
        self.assertRaises(store.Conflict,self.publish,old)
        with self.db() as db:
            db.execute("DELETE FROM org_simulated_work WHERE id=%s",(initial,))
            key=archived.brief(db,NOW+3,dict(track="engineering",title="Held brief",
                                                   body="Private instructions."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('work',%s,%s)",(initial,key))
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
            db.execute("UPDATE org_work SET sources=%s WHERE id=%s",(json.dumps([RELEASE]),self.work))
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
            db.execute("UPDATE org_story_renders SET packet=decode('01','hex') WHERE work=%s",(self.work,))
        self.assertRaises(store.Conflict,self.action,self.args(),language="en")
        for tracks in ({"en":["one","two","three"]},{"es":["one"]},{"x":[]}):
            self.assertRaises(ValueError,self.save,dict(lesson(),subtitles=tracks))

    def test_broken_second_language_cannot_earn_review(self):
        self.save(links=[SOURCE])
        self.attach()
        with self.db() as db:
            db.execute("UPDATE org_story_renders SET packet=decode('01','hex') WHERE work=%s AND language='es'",(self.work,))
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
    """Historical project revisions use the retained atomic source/read and review rules."""
    def setUp(self):
        from tests.historical_workspace_fixture import History
        self.t=t=History()
        self.addCleanup(t.doCleanups)
        t.setUp()
        with self.db(True) as db:
            self.assertEqual(org_projects.apply(db,store.member(db,"engineering-team"),t.now,
                dict(action="create",id=0,title="Installer guide",lead_id="rpc",
                     status="active",body="Prepare a bilingual illustrated guide.")),1)

    def db(self,write=False):
        return store.database(self.t.path,write=write)

    def packet(self,actor):
        with self.db() as db:
            messages,work,projects=historical_delivery.packet(db,actor,now=self.t.now)
            return dict(you={"id":actor},messages=messages,my_work=work,projects=projects)

    def update(self,**changes):
        return dict(dict(action="update",id=1,title="",lead_id="",status="",
                         body="Checked the installer."),**changes)

    def draft(self,previous=0,**changes):
        story=dict(lesson(),**changes)
        story["subtitles"]["es"][0]="Elige el instalador correcto."
        return dict(kind="storyboard",title="First steps",body="Installing offline.",revision_of=previous,
                    code="Private planning only.",fixture=json.dumps(story))

    def current(self):
        return cloud_briefing.details(self.t.swarm,"project:1",self.t.now)

    def apply(self,actor,*,project=None,deliverable=None,links=(),attach=None,context=None):
        # Populate an explicitly identified historical work/review record by the
        # actual retained pure writers, in one transaction. No provider/turn.
        from studio import org_signoffs
        self.t.now+=5
        if context is None:
            context=self.packet(actor)
        with self.db(True) as db:
            who=store.member(db,actor)
            work=None
            if deliverable:
                spec=org_work.prepare(deliverable,{})
                links=org_work.story_sources(db,actor,spec,context,project or {},
                                              -1 if attach==-1 else 0,list(links))
                work=org_work.save(db,self.t.now,who,spec,links)
            if project:
                key=org_projects.apply(db,who,self.t.now,project,
                                       work if attach==-1 else attach,context=context)
                org_signoffs.capture(db,who,self.t.now,key)
        self.t.restart()

    def submit(self):
        sources=[SOURCE]
        self.apply("rpc",project=self.update(),deliverable=self.draft(),links=sources,attach=-1)
        return self.current()["work"]

    def test_source_numbers_stay_pinned_until_explicit_switch(self):
        first=self.submit()
        self.apply("rpc",project=self.update(),deliverable=self.draft(1),links=[RELEASE],attach=-1)
        revised=self.current()["work"]
        self.assertNotEqual(first["sources"],[RELEASE])
        self.assertEqual(revised["sources"],first["sources"])
        with self.db() as db:
            output=media.export(db,self.t.now,1,2,revised["media"]["pin"],"es")
        self.assertEqual(output["source"]["sources"],first["sources"])
        self.apply("rpc",project=self.update(),deliverable=self.draft(2,citation_source="last_read"),
                   links=[RELEASE],attach=-1)
        changed=self.current()["work"]
        self.assertEqual(changed["sources"],[RELEASE])
        self.assertNotEqual(changed["sources"],first["sources"])
        self.assertNotIn("citation_source",changed["story"])

    def test_unavailable_replacement_preserves_reviewed_preview_and_render(self):
        first=self.submit()
        fields={k:first["media"][k] for k in ("project_id","work_id","pin","review_id")}
        media.action(self.t.swarm,dict(fields,action="approve",rights=True,claims=True),self.t.now)
        before=self.current()
        with self.assertRaisesRegex(ValueError,"replacement sources"):
            self.apply("rpc",project=self.update(),deliverable=self.draft(1,citation_source="last_read"),attach=-1)
        self.assertEqual(self.current(),before)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_work")[0],1)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_story_renders")[0],2)

    def test_reassignment_failed_old_writer_then_successful_new_lead(self):
        first=self.submit()
        self.apply("engineering-team",project=self.update(lead_id="operations"))
        before=self.current()
        def committed():
            with self.db() as db:
                return tuple(tuple(tuple(row) for row in db.execute(query)) for query in (
                    "SELECT * FROM org_work ORDER BY id",
                    "SELECT * FROM org_story_renders ORDER BY work,language",
                    "SELECT * FROM org_events WHERE work_id IS NOT NULL ORDER BY id"))
        prior=committed()
        with self.assertRaisesRegex(ValueError,"project you manage or lead"):
            self.apply("rpc",project=self.update(),deliverable=self.draft(1),attach=-1)
        self.assertEqual(self.current(),before)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_work")[0],1)
        self.assertEqual(self.t.one("SELECT count(*) FROM org_story_renders")[0],2)
        self.assertEqual(committed(),prior)
        # A native identity may have been consumed by the rolled-back write.
        # It was never a committed work/receipt and must not be reused.
        rejected=self.t.one("SELECT pg_sequence_last_value(pg_get_serial_sequence('org_work','id')::regclass)")[0]
        self.assertGreater(rejected,first["id"])
        packet=self.packet("operations")
        self.assertNotIn("Private planning only.",json.dumps(packet))
        self.apply("operations",project=self.update(),deliverable=self.draft(),attach=-1,context=packet)
        fresh=self.current()["work"]
        self.assertGreater(fresh["id"],rejected)
        self.assertEqual((fresh["version"],fresh["media"]["author"]),(1,"operations"))
        with self.db() as db:
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT id,root,version,member_id FROM org_work ORDER BY id")],
                [(first["id"],first["id"],1,"rpc"),(fresh["id"],fresh["id"],1,"operations")])
            self.assertEqual(db.execute("SELECT work_id FROM org_projects WHERE id=1").fetchone()[0],fresh["id"])
        self.assertEqual(committed()[0][0],prior[0][0])
        self.assertEqual(committed()[1][:2],prior[1])
        self.assertIsNone(fresh["media"]["supersedes"])
        self.assertEqual(fresh["sources"],first["sources"])
        self.assertEqual(fresh["media"]["review"],"pending")

    def test_stale_submission_cannot_earn_signoff_until_attached(self):
        self.submit()
        self.apply("rpc",deliverable=self.draft(1))
        self.assertIn("out of date",self.current()["work_notice"])
        for body in ("Reviewed the installer.","Approve media #1\nEvery claim checked."):
            packet=self.packet("engineering-team")
            self.assertTrue(packet["projects"][0]["stale_media"])
            seen=packet["my_work"]["inspect"]
            self.assertTrue(seen["stale_media"])
            self.assertNotIn("current_for",seen)
            self.assertEqual(seen["historical_for"],[1])
            self.assertNotIn("Private planning only.",json.dumps(packet))
            with self.assertRaises(ValueError):
                self.apply("engineering-team",project=self.update(body=body,status="done"),context=packet)
            self.assertEqual(self.current()["status"],"active")
            self.assertFalse(self.t.rows("SELECT id FROM org_milestones WHERE kind IN ('accepted','review')"))
        self.apply("rpc",project=self.update(),attach=2)
        self.apply("engineering-team",project=self.update(
            status="done",body="Approve media #2\nI checked both languages."))
        self.assertEqual(self.current()["status"],"done")
        self.assertEqual(self.current()["work"]["media"]["review"],"manager")
        approvals=self.t.rows("SELECT kind,work_id FROM org_milestones WHERE kind IN ('accepted','review')")
        self.assertCountEqual([tuple(row) for row in approvals],[("accepted",2),("review",2)])

    def test_hold_during_review_fences_that_snapshot_even_after_clearance(self):
        self.submit()
        def decide(action):
            view=self.current()["work"]["media"]
            fields={k:view[k] for k in ("project_id","work_id","pin","review_id")}
            media.action(self.t.swarm,dict(fields,action=action),self.t.now)
        def review(packet):
            self.apply("engineering-team",project=self.update(body="I checked the captions.",status="done"),
                       context=packet)
        seen=self.packet("engineering-team")
        decide("hold")
        with self.assertRaises(ValueError):
            review(seen)
        self.assertNotIn("media_review",seen["my_work"]["inspect"])
        self.assertEqual(self.current()["work"]["media"]["review"],"held")
        self.assertEqual(self.current()["status"],"active")
        held=self.packet("engineering-team")
        self.assertEqual(held["my_work"]["inspect"]["media_review"],"held")
        decide("release")
        with self.assertRaises(ValueError):
            review(held)
        self.assertEqual(self.current()["work"]["media"]["review"],"pending")
        self.assertEqual(self.current()["status"],"active")
        seen=self.packet("engineering-team")
        decide("hold")
        decide("release")
        with self.assertRaises(ValueError):
            review(seen)
        self.assertEqual(self.current()["status"],"active")
        self.assertFalse(self.t.rows("SELECT id FROM org_milestones WHERE kind IN ('accepted','review')"))
        review(self.packet("engineering-team"))
        self.assertEqual(self.current()["status"],"done")
        self.assertEqual(self.current()["work"]["media"]["review"],"pending")
        self.assertFalse(self.t.rows("SELECT id FROM org_turns"))
