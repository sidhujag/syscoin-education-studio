"""Owner-facing group threads via the real in-process portal and local workspace."""
from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace
from uuid import uuid4
from tests import historical_hosted_receipts as archived
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if (not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx","httpx2"))):
    raise SkipTest("Requires the hosted API and test client dependencies.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_chat, org_chat_cleanup, org_coordination, org_discussions
from studio import org_groups, org_store as store
from studio.org_discussions import Discussions
from tests.neutral_portal_fixture import Projection
from tests.borrowed_fixture import setup_fixture
from tests.native_signed_checks import drop_discussion_triggers, measured, assert_read_only, schema, stored_text

ORIGIN = "https://studio.example.invalid"
TOKEN = "b"*43
PEOPLE = ["coordinator","community","engineering","protocol"]


class Discussion(TestCase):
    def setUp(self):
        fixture = setup_fixture(self, Projection())
        self.now,self.path,self.service=fixture.now,fixture.path,fixture.s
        self.enterContext(patch("time.time",return_value=self.now))
        self.service.config=SimpleNamespace(origin=ORIGIN,alias="",model="",workers=2,deployment="fixture")
        self.user=cloud_identity.Principal("owner@example.invalid","owner",self.now+900,0)
        self.service.identity=Mock()
        self.service.identity.validate.side_effect=lambda token:self.user if token==TOKEN else None
        self.client=self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN))
        self.headers={"Origin":ORIGIN,"Cookie":cloud.SESSION+"="+TOKEN,"X-Studio-Request":"1"}
        self.room=self.create("Build")
        self.thread=f"group:{self.room}"

    def create(self, title):
        with store.database(self.path,write=True) as db:
            return org_chat.change(db,self.now,dict(action="create_group",title=title,
                                                      members=PEOPLE))["group_id"]

    def post(self, actor, body, reply=None, *, room=None, stamp=None, subject=None):
        with store.database(self.path,write=True) as db:
            data=dict(group_id=room or self.room,revision=1,body=body)
            if reply:
                data["reply_to"]=reply
            return org_chat.post(db,stamp or self.now,data,actor=actor,answer=True,
                                 subject=subject)["event_id"]

    def read(self, status=200, *, member=None, **extra):
        params=dict(op="conversation",member=member or self.thread,**extra)
        result=self.client.get("/api/studio",params=params,headers=self.headers)
        self.assertEqual(result.status_code,status,result.text)
        return result.json()

    def owner_post(self, text, target=None, *, dm=False, **extra):
        fields = dict(member_id="protocol") if dm else dict(group_id=self.room,revision=1)
        if target:
            fields.update(supersedes=target,reply_to=target)
        data = dict(fields,version=1,request_id=uuid4().hex,body=text,**extra)
        url = "/api/studio?op="+("message" if dm else "group-message")
        saved = self.client.post(url,json=data,headers=self.headers)
        self.assertEqual(saved.status_code,200,saved.text)
        if target:
            self.assertEqual(self.client.post(url,json=data,headers=self.headers).json(),saved.json())
        return saved.json()["event_id"]

    def test_owner_edit_direct_message_versions_and_exact_receipt(self):
        original = self.owner_post("First.",dm=True)
        second = self.owner_post("Second.",original,dm=True)
        latest = self.owner_post("Third.",second,dm=True)
        edit = dict(original=original,current=latest,body="Third.",created_at=self.now,previous=second)
        for op,member in (("messages","protocol"),("conversation","dm:protocol")):
            def read(**query):
                result = self.client.get("/api/studio",params=dict(op=op,member=member,**query),headers=self.headers)
                self.assertEqual(result.status_code,200,result.text)
                return result.json()["items"]
            rows = read()
            self.assertEqual([(r["id"],r["body"]) for r in rows],
                             [(original,"First."),(second,"Second."),(latest,"Third.")])
            self.assertEqual([r["edit"] for r in rows],[edit]*3)
            self.assertEqual(rows[0]["superseded_by"],second)
            self.assertEqual(rows[1]["supersedes"],original)
            self.assertEqual(rows[1]["superseded_by"],latest)
            self.assertEqual(rows[2]["supersedes"],second)
            self.assertEqual(read(before=original+1),rows[:1])
            self.assertEqual(read(before=second+1),rows[:2])
        with store.database(self.path) as db:
            raw = org_chat.history(db,self.now,"dm:protocol",owner=True)
            self.assertTrue(all("edit" not in r for r in raw["items"]))

    def test_owner_edit_channel_root_and_reply_across_pages(self):
        original = self.owner_post("Check Friday.")
        first = self.owner_post("Check Monday.",original)
        latest = self.owner_post("Check next Friday.",first)
        edit = dict(original=original,current=latest,body="Check next Friday.",created_at=self.now,previous=first)
        for row in self.read()["items"]:
            self.assertEqual(row["edit"],edit)
            self.assertNotIn("discussion",row)
        self.assertEqual(self.read(root=first)["root"]["edit"],edit)
        reply = self.owner_post("Reply one.",reply_to=latest)
        reply_edit = self.owner_post("Reply two.",reply)
        with store.database(self.path,write=True) as db:
            for i in range(org_chat.PAGE):
                org_chat.post(db,self.now,dict(group_id=self.room,revision=1,body=str(i),reply_to=original),
                              actor="community",answer=True)
        last = self.owner_post("Reply three.",reply_edit)
        new = dict(original=reply,current=last,body="Reply three.",created_at=self.now,previous=reply_edit)
        page = self.read()
        self.assertNotIn(original,[r["id"] for r in page["items"]])
        self.assertEqual(page["items"][-1]["edit"],new)
        info = page["items"][-1]["discussion"]
        self.assertEqual(info["count"],org_chat.PAGE+1)
        self.assertEqual(info["body"],edit["body"])
        self.assertEqual(info["root"],original)
        older = self.read(root=last,before=reply+1)
        self.assertEqual(older["root"]["edit"],edit)
        self.assertEqual(older["root"]["discussion"],info)
        self.assertEqual(older["items"][-1]["edit"],new)
        self.assertEqual(older["items"][-1]["body"],"Reply one.")
        self.assertEqual(self.read(root=original,before=first)["root"]["discussion"],info)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_discussion_rooms SET dirty=1 WHERE thread=%s",(self.thread,))
        self.assertEqual(self.read(root=last,before=reply+1),older)

    def test_owner_edit_keeps_the_pending_responder_without_assigning_again(self):
        def responders(event):
            with store.database(self.path) as db:
                return [r[0] for r in db.execute(
                    "SELECT member FROM org_chat_routes WHERE event=%s ORDER BY member",(event,))]

        question = self.post("protocol","Can you confirm the schedule?")
        original = self.owner_post("Please check Friday.",reply_to=question)
        self.assertEqual(responders(original),["protocol"])
        revised = self.owner_post("Please check Saturday.",original)
        self.assertEqual(responders(revised),["protocol"])
        answer = self.post("protocol","Confirmed.",reply=revised)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_chat_routes SET answer=%s WHERE event=%s",(answer,revised))
        final = self.owner_post("Please check Saturday morning.",revised)
        self.assertEqual(responders(final),[])
        redirected = self.owner_post("Please check again.",final,mentions=["engineering"])
        self.assertEqual(responders(redirected),["engineering"])

    def test_owner_edit_preserves_selected_identity_and_never_reopens_a_tag(self):
        from studio import org_lineage, org_replies

        def pending():
            with store.database(self.path) as db:
                return sorted((r["event"],r["member"]) for r in org_replies.pending(
                    db,self.now,rooms={self.room},include_waiting=True))

        with store.database(self.path,write=True) as db:
            for key,name in (("engineering","Sam"),("protocol","Sam May"),("community","Sam Reed")):
                db.execute("UPDATE org_members SET name=%s WHERE id=%s",(name,key))
        # Both a selected short name followed by a verb, and an explicit
        # selection of the full name, have the same text on the wire.
        body="@Sam May I see the Friday draft?"
        first=self.owner_post(body,mentions=["engineering"])
        second=self.owner_post(body,mentions=["protocol"])
        short=self.owner_post(body.replace("Friday","Saturday"),first)
        long=self.owner_post(body.replace("Friday","Sunday"),second)
        self.assertEqual(pending(),[(short,"engineering"),(long,"protocol")])
        reply=self.post("protocol","Ready.",reply=long)
        with store.database(self.path,write=True) as db:
            org_replies.settle_group(db,self.now,"protocol",{"group_request":{"posts":[long]}},reply)
        with patch.object(org_lineage,"remember_wake",wraps=org_lineage.remember_wake) as wake:
            fixed=self.owner_post("@Sam May I see the Sunday drafts?",long)
            self.assertEqual(pending(),[(short,"engineering")])
            wake.assert_not_called()
        # An explicit, current selection still works, including after an answer.
        chosen=self.owner_post("@Sam Reed Please verify the notes.",fixed,mentions=["community"])
        self.assertEqual(pending(),[(short,"engineering"),(chosen,"community")])

    def test_owner_edit_retains_only_the_unanswered_part_of_a_request(self):
        from studio import org_replies

        first=self.owner_post("Can you check?",mentions=["engineering","protocol"])
        answer=self.post("engineering","Yes.",reply=first)
        with store.database(self.path,write=True) as db:
            org_replies.settle_group(db,self.now,"engineering",{"group_request":{"posts":[first]}},answer)
        current=self.owner_post("Can you check the @community report?",first)
        with store.database(self.path) as db:
            routes=org_replies.pending(db,self.now,rooms={self.room},include_waiting=True)
            self.assertEqual([(r["event"],r["member"]) for r in routes],[(current,"protocol")])

    def test_owner_edit_incomplete_or_unrelated_source_stays_separate(self):
        ordinary = self.owner_post("Separate original.")
        self.owner_post("Unthreaded amendment.",supersedes=ordinary)
        previous = self.owner_post("Before.")
        middle = self.owner_post("Middle.",previous)
        latest = self.owner_post("After.",middle)
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(middle,self.now+60))
        rows = {r["id"]:r for r in self.read()["items"]}
        self.assertFalse(any("edit" in r for r in rows.values()))
        self.assertTrue(rows[previous]["superseded"])
        self.assertNotIn("superseded_by",rows[previous])
        self.assertNotIn("supersedes",rows[latest])
        self.assertEqual(rows[ordinary]["body"],"Separate original.")
        self.assertIn("superseded_by",rows[ordinary])
        self.assertNotIn("After.",str(self.read(before=previous+1)))

    def test_owner_edit_withdrawn_successor_cannot_supply_preview_or_current_body(self):
        root = self.owner_post("Original note.")
        first = self.owner_post("Earlier edit.",root)
        last = self.owner_post("Private version.",first)
        with store.database(self.path,write=True) as db:
            project = archived.brief(db,self.now,dict(track="engineering",title="Private",
                                     body="Pending review."))["project_id"]
            db.execute("INSERT INTO org_brief_links(family,ref,project_id) VALUES('event',%s,%s)",(last,project))
            org_coordination.owner_review(db,self.now+1,dict(project_id=project,
                revision=org_coordination.brief(db,project)["revision"],decision="archive"))
        for data in (self.read(),self.read(root=root,before=last),self.read(before=first)):
            self.assertNotIn("Private version.",str(data))
            original = data.get("root",data["items"][0])
            self.assertNotIn("edit",original)
            self.assertEqual(original["discussion"]["body"],"Original note.")
        previous = self.read(before=last)["items"][-1]
        self.assertTrue(previous["superseded"])
        self.assertNotIn("superseded_by",previous)
        self.assertNotIn("edit",previous)

    def test_owner_edit_only_complete_plain_text_chains_are_combined(self):
        file = self.owner_post("Attached.")
        self.owner_post("New caption.",file)
        inferred = self.owner_post("Legacy.")
        self.owner_post("Inferred successor.",inferred)
        simulated = self.owner_post("Exercise.")
        self.owner_post("Exercise successor.",simulated)
        other = self.owner_post("Separate reply.")
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                VALUES(%s,'image/png',45,%s,%s,0)""",(uuid4(),b"private",file))
            db.execute("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",(inferred,))
            db.execute("INSERT INTO org_simulated_events(id) VALUES(%s)",(simulated,))
        rows = {r["id"]:r for r in self.read()["items"]}
        self.assertTrue(rows[inferred]["inferred"])
        self.assertNotIn("inferred",rows[other])
        self.assertIn("media",rows[file])
        self.assertFalse(any("edit" in r for r in rows.values()))

    def test_owner_edit_removing_last_attachment_keeps_original_nontext(self):
        root = self.owner_post("Caption.")
        reply = self.owner_post("Follow-up.",reply_to=root)
        key = uuid4()
        with self.service.pool.connection() as pg:
            pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                VALUES(%s,'image/png',45,%s,%s,0)""",(key,b"private",root))
        self.assertTrue(self.read(root=root)["root"]["media"])
        removed = self.client.post("/api/studio?op=remove-media",headers=self.headers,
                                   json=dict(id=str(key),event_id=root,confirm=True))
        self.assertEqual(removed.status_code,200,removed.text)
        for row in (self.read()["items"][0],self.read(root=reply)["root"]):
            self.assertNotIn("media",row)
            self.assertNotIn(str(key),str(row))
            self.assertIs(row.get("editable"),False)
        self.assertNotIn("editable",self.read(root=root)["items"][0])

    def test_owner_edit_historical_source_marker_is_not_inferred_from_text(self):
        from studio import org_knowledge, org_voice_followup
        with store.database(self.path,write=True) as db:
            note = org_knowledge.remember(db,sector="engineering",member_id="protocol",kind="note",
                title="Earlier call",body="An archived question.",source="Call",now=self.now)
            old,plain = [store.event(db,self.now,"owner","message",org_voice_followup.SUBJECT,
                                     "Same question.",peer="protocol") for _ in range(2)]
            db.execute("""CREATE TABLE org_voice_followups(note BIGINT PRIMARY KEY REFERENCES org_notes(id),
                       message BIGINT NOT NULL REFERENCES org_events(id), "grant" TEXT NOT NULL,
                       answer BIGINT REFERENCES org_events(id))""")
            db.execute("INSERT INTO org_voice_followups VALUES(%s,%s,'past',NULL)",(note,old))
        for op,member in (("messages","protocol"),("conversation","dm:protocol")):
            response = self.client.get("/api/studio",params=dict(op=op,member=member),headers=self.headers)
            self.assertEqual(response.status_code,200,response.text)
            rows = {row["id"]:row for row in response.json()["items"]}
            self.assertIs(rows[old].get("editable"),False)
            self.assertNotIn("editable",rows[plain])
        with store.database(self.path) as db:
            raw = org_chat.history(db,self.now,"dm:protocol",owner=True)
            self.assertTrue(all("editable" not in row for row in raw["items"]))

    def test_owner_edit_bounds_do_not_present_a_partial_chain_as_current(self):
        first = self.owner_post("One.",dm=True)
        second = self.owner_post("Two.",first,dm=True)
        self.owner_post("Three.",second,dm=True)
        with patch("studio.cloud_chat_edits._MAX_LINKS",1):
            row = self.read(member="dm:protocol",before=second)["items"][0]
            self.assertNotIn("edit",row)
            self.assertEqual(row["superseded_by"],second)
            self.assertEqual(row["body"],"One.")

    def test_owner_edit_versions_are_checked_in_batches(self):
        from studio import cloud_chat_edits
        with store.database(self.path,write=True) as db:
            ends = []
            for i in range(12):
                fields = dict(group_id=self.room,revision=1)
                key = org_chat.post(db,self.now,dict(fields,body=f"Start {i}"),answer=True)["event_id"]
                edited = dict(fields,body=f"Final {i}",reply_to=key,supersedes=key)
                ends.append(org_chat.post(db,self.now,edited,answer=True)["event_id"])
        with store.database(self.path) as db:
            sizes = []
            for count in (1,len(ends)):
                sql = []
                with measured(db,sql=sql):
                    page = org_chat.history(db,self.now,self.thread,before=ends[count-1]+1,
                                            owner=True,owner_display=cloud_chat_edits.annotate)
                self.assertEqual([r["edit"]["current"] for r in page["items"]], [e for e in ends[:count] for _ in range(2)])
                assert_read_only(sql)
                sizes.append(len(sql))
            self.assertEqual(sizes[0],sizes[1])

    def test_flat_and_normalized_views_share_projection(self):
        text="Check the latest version. "*20
        root=self.post("engineering",text,subject="Release")
        other=self.post("coordinator","Independent note.")
        first=self.post("community","Which version?",root)
        second=self.post("owner","The last one.",first)
        third=self.post("protocol","I checked the changes.",first)
        last=self.post("community","Looks good.",root,stamp=self.now+1)
        page=self.read()
        flat={i["id"]:i for i in page["items"]}
        self.assertEqual(list(flat),[root,other,first,second,third,last])
        self.assertNotIn("root",page)
        self.assertNotIn("discussion",flat[other])
        summary=dict(root=root,body=text[:150],member_id="engineering",latest=last,
                     updated_at=self.now+1,count=4,participants=["community","protocol","owner"])
        for key in (root,first,second,third,last):
            self.assertEqual(flat[key]["discussion"],summary)
        self.assertEqual(flat[second]["reply"]["id"],first)
        detail=self.read(root=second)
        self.assertEqual(detail,self.read(root=root))
        self.assertEqual(detail["root"],flat[root])
        self.assertEqual(detail["root"]["subject"],"Release")
        self.assertEqual(detail["root"]["body"],text.strip())
        self.assertEqual(detail["items"],[flat[k] for k in (first,second,third,last)])
        self.assertEqual(detail["group"]["members"],page["group"]["members"])
        self.assertEqual(detail["group"]["changes"],[])
        self.assertIsNone(detail["before"])

    def test_standalone_post_becomes_a_thread_without_a_separate_write(self):
        key=self.post("protocol","Which build?")
        branch=self.read(root=key)
        self.assertEqual(branch["root"],self.read()["items"][0])
        self.assertNotIn("discussion",branch["root"])
        self.assertEqual(branch["items"],[])
        post=dict(group_id=self.room,revision=1,reply_to=key,body="Today's candidate.",
                  request_id="build-reply",version=1)
        url="/api/studio?op=group-message"
        response=self.client.post(url,json=post,headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.client.post(url,json=post,headers=self.headers).json(),response.json())
        branch=self.read(root=key)
        self.assertEqual(branch["root"]["discussion"]["count"],1)
        self.assertEqual([i["id"] for i in branch["items"]],[response.json()["event_id"]])

    def test_deep_interleaved_chain_exclusive_paging_and_global_summary(self):
        root=self.post("owner","The original question.")
        other=self.post("protocol","Another question.")
        keys=[]
        with store.database(self.path,write=True) as db:
            parent=root
            for i in range(1701):
                key=db.execute("""INSERT INTO org_events(member_id,kind,title,body,created_at,reply_to)
                       VALUES('engineering','group','Build',%s,%s,%s) RETURNING id""",
                       (f"Reply {i}",self.now,other if i%3==0 else parent)).fetchone()[0]
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(key,self.thread))
                if i%3:
                    keys.append(key)
                    parent=key
        recent=self.read()
        self.assertEqual(len(recent["items"]),org_chat.PAGE)
        self.assertEqual(recent["items"][-1]["discussion"]["root"],root)
        self.assertEqual(recent["items"][-1]["discussion"]["count"],len(keys))
        self.assertNotIn(root,[m["id"] for m in recent["items"]])
        page=self.read(root=keys[-1])
        actual=[]
        while True:
            self.assertEqual(page["root"]["id"],root)
            self.assertEqual(page["root"]["discussion"],recent["items"][-1]["discussion"])
            self.assertLessEqual(len(page["items"]),org_chat.PAGE)
            actual=[i["id"] for i in page["items"]]+actual
            if page["before"] is None:
                break
            self.assertEqual(page["before"],actual[0])
            self.assertLessEqual(len(actual),len(keys))
            page=self.read(root=keys[4],before=page["before"])
        self.assertEqual(actual,keys)
        empty=self.read(root=keys[-1],before=keys[0])
        self.assertEqual(empty["items"],[])
        self.assertEqual(empty["root"],page["root"])

    def test_held_source_masks_root_quote_and_related_media_in_both_views(self):
        root=self.post("owner","Restricted attachment.",subject="Restricted subject")
        reply=self.post("community","Checking it.",root)
        attachments={event:uuid4() for event in (root,reply)}
        with self.service.pool.connection() as pg:
            for event, key in attachments.items():
                pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                    VALUES(%s,'image/png',45,%s,%s,0)""",(key,b"synthetic-private-preview",event))
        before=self.read(root=reply)
        self.assertEqual(before["root"]["media"][0],dict(id=str(attachments[root]),mime="image/png",size=45))
        self.assertEqual(before["items"][0]["reply"]["body"],"Restricted attachment.")
        with store.database(self.path,write=True) as db:
            key=archived.brief(db,self.now,dict(track="engineering",title="Held brief",
                                                   body="Check the release."))["project_id"]
            db.execute("INSERT INTO org_brief_links(family,ref,project_id) VALUES('event',%s,%s)",(root,key))
            org_coordination.owner_review(db,self.now+1,dict(project_id=key,
                revision=org_coordination.brief(db,key)["revision"],decision="archive"))
        for data in (self.read(),self.read(root=reply)):
            self.assertNotIn("Restricted",str(data))
            self.assertNotIn(str(attachments[root]),str(data))
            self.assertNotIn("synthetic-private-preview",str(data))
            head=data.get("root") or data["items"][0]
            self.assertTrue(head["held"])
            self.assertNotIn("media",head)
            self.assertNotIn("reply",data["items"][-1])
            self.assertEqual(data["items"][-1]["discussion"]["body"],head["body"])
            self.assertEqual(data["items"][-1]["media"][0],dict(id=str(attachments[reply]),mime="image/png",size=45))

    def test_missing_and_cross_conversation_anchors_do_not_disclose_content(self):
        foreign=self.post("community","Hidden group body.",room=self.create("Private review"))
        with store.database(self.path,write=True) as db:
            dm=store.event(db,self.now,"owner","message","Private","Private message.",peer="protocol")
            pair=store.event(db,self.now,"coordinator","handoff","Review","Private handoff.",peer="engineering")
        root=self.post("engineering","Ordinary question.")
        for bad in (foreign,dm,pair,999999):
            self.assertEqual(self.read(409,root=bad),self.read(409,root=999999))
        for member in ("dm:protocol","pair:coordinator:engineering"):
            self.read(400,member=member,root=root)
        self.user=replace(self.user,role="viewer")
        self.read(403,root=root)
        self.read(403)

    def test_malformed_query_is_rejected_before_paging(self):
        root=self.post("owner","Check the parameters.")
        for value in ("0","-1","","01","1x","1.1","9"*19):
            self.read(400,root=value)
            self.read(400,root=root,before=value)
        query=[("op","conversation"),("member",self.thread),("root",root),("root",root)]
        self.assertEqual(self.client.get("/api/studio",params=query,headers=self.headers).status_code,400)
        self.assertEqual(self.client.get("/api/studio",params=dict(op="messages",member="protocol",
                                           root=root),headers=self.headers).status_code,400)

    def test_unconfirmed_or_broken_ancestry_never_creates_a_branch(self):
        remote=self.post("owner","Elsewhere.",room=self.create("Elsewhere"))
        root=self.post("engineering","Original.")
        bad=self.post("coordinator","Detached.",root)
        later=self.post("community","Depends on detached.",bad)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_events SET reply_to=%s WHERE id=%s",(remote,bad))
        for key in (bad,later):
            self.read(409,root=key)
        self.assertNotIn("Elsewhere",str(self.read()))
        for mutation in ("UPDATE org_events SET reply_to=999999 WHERE id=%s",
                         f"UPDATE org_events SET reply_to={later} WHERE id=%s",
                         f"UPDATE org_events SET reply_to={root} WHERE id=%s",
                         "UPDATE org_chat_log SET inferred=1 WHERE event_id=%s",
                         "INSERT INTO org_simulated_events(id) VALUES(%s)"):
            with store.database(self.path,write=True) as db:
                db.execute(mutation,(bad,))
            if mutation.startswith(f"UPDATE org_events SET reply_to={root} "):
                self.assertEqual(self.read(root=root)["root"]["discussion"]["count"],2)
                continue
            self.assertNotIn("discussion",str(self.read()["items"]))
            self.read(409,root=later)

    def test_default_member_view_unchanged_and_visible_ancestor_filter(self):
        old=self.post("owner","Before joining.")
        later=self.post("engineering","Reply after joining.",old)
        root=self.post("community","A visible thread.")
        excluded=self.post("protocol","Source withheld.",root)
        hidden=self.post("owner","Depends on withheld.",excluded)
        visible=self.post("coordinator","Independent response.",root)
        with store.database(self.path) as db:
            self.assertTrue(all("discussion" not in row
                            for row in org_chat.history(db,self.now,self.thread)["items"]))
            with self.assertRaises(ValueError):
                org_chat.history(db,self.now,self.thread,root=root)
            view=Discussions(db,self.thread,after=old,exclude={excluded})
            self.assertEqual(view.visible([old,later,root,excluded,hidden,visible]),{root,visible})
            self.assertEqual(view.attach([{"id":visible}]),{root})
            self.assertEqual(view.info[root]["count"],1)
            for key in (old,later,excluded,hidden):
                with self.assertRaises(store.Conflict):
                    view.page(key,None,40)

    def test_read_only_legacy_and_ordered_backfill_have_identical_outputs(self):
        root=self.post("owner","Compare release artifacts.")
        first=self.post("protocol","First check.",root,stamp=self.now+4)
        third=self.post("community","Second check.",first,stamp=self.now+1)
        self.post("protocol","Both verified.",third)
        def snapshot(db):
            group=org_groups.groups(db,self.now,[self.room])[self.room]
            return group,org_chat.history(db,self.now,self.thread,owner=True,root=third)
        with store.database(self.path,write=True) as db:
            expected=snapshot(db)
            self.assertEqual(expected[0]["created_at"],self.now+4)
            drop_discussion_triggers(db)
            db.execute("DROP TABLE org_discussion_posts")
            db.execute("DROP TABLE org_discussion_rooms")
        with store.database(self.path) as db:
            self.assertFalse(org_discussions.indexed(db))
            sql=[]
            with measured(db,sql=sql):
                self.assertEqual(snapshot(db),expected)
            assert_read_only(sql)
        with store.database(self.path,write=True) as db:
            db.execute("SAVEPOINT interrupted")
            org_discussions.upgrade(db)
            self.assertTrue(org_discussions.indexed(db))
            self.assertEqual(snapshot(db),expected)
            db.execute("ROLLBACK TO interrupted")
            self.assertFalse(org_discussions.indexed(db))
            db.execute("RELEASE interrupted")
            org_discussions.upgrade(db)
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            rebuilt=schema(db),stored_text(db)
            # Explicit native installation may issue idempotent DDL; no
            # derived schema or data may change once rebuilt.
            org_discussions.upgrade(db)
            self.assertEqual((schema(db),stored_text(db)),rebuilt)
        with store.database(self.path) as db:
            sql=[]
            with measured(db,sql=sql):
                self.assertEqual(snapshot(db),expected)
            assert_read_only(sql)
        self.post("owner","Thanks.",third)
        self.assertEqual(self.read(root=root)["root"]["discussion"]["count"],4)

    def test_trash_restore_and_rollback_reuse_the_original_branch(self):
        root=self.post("engineering","First.")
        reply=self.post("community","Second.",root)
        original=self.read(root=root)
        with store.database(self.path,write=True) as db:
            org_chat_cleanup._trash(db,self.now,"receipt",[self.room],[root,reply],{})
            self.assertFalse(org_discussions.indexed(db,self.thread))
            self.assertFalse(Discussions(db,self.thread).visible([root,reply]))
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            org_discussions.upgrade(db)
            self.assertFalse(Discussions(db,self.thread).visible([root,reply]))
        self.read(409,root=root)
        with store.database(self.path,write=True) as db:
            org_chat_cleanup._restore(db,"receipt")
            self.assertFalse(org_discussions.indexed(db,self.thread))
            self.assertEqual(Discussions(db,self.thread).visible([root,reply]),{root,reply})
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            org_discussions.upgrade(db)
            newer=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(self.room,)).fetchone()[0]
            db.execute("SAVEPOINT discarded")
            org_chat.post(db,self.now,dict(group_id=self.room,revision=newer,body="Extra.",reply_to=reply))
            self.assertEqual(org_chat.history(db,self.now,self.thread,owner=True,
                                           root=root)["root"]["discussion"]["count"],2)
            db.execute("ROLLBACK TO discarded")
        reopened=self.read(root=reply)
        self.assertEqual(reopened["items"],original["items"])
        self.assertEqual(reopened["root"],original["root"])

    def test_indexed_history_and_selected_room_avoid_full_room_scans(self):
        root=self.post("engineering","Busy branch.")
        short=self.post("owner","A separate question.")
        answer=self.post("protocol","A single answer.",short)
        with store.database(self.path,write=True) as db:
            for i in range(12000):
                key=db.execute("""INSERT INTO org_events(member_id,kind,title,body,created_at,reply_to)
                    VALUES('coordinator','group','Build',%s,%s,%s) RETURNING id""",
                    (str(i),self.now,root if i%2 else None)).fetchone()[0]
                db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",(key,self.thread))
            self.assertTrue(org_discussions.indexed(db))
        with store.database(self.path) as db:
            for anchor in (None,key,answer):
                # Native executor scanned-row allowance catches full-history
                # scans independently of machine speed.
                steps=[]
                with measured(db,work=steps):
                    page=org_chat.history(db,self.now,self.thread,owner=True,root=anchor)
                self.assertLess(sum(steps),600,(anchor,sum(steps)))
                self.assertEqual(len(page["items"]),1 if anchor==answer else org_chat.PAGE)
                self.assertEqual(page["items"][-1]["discussion"]["count"],1 if anchor==answer else 6000)
            checked=[]
            def deny(keys):
                checked.extend(keys)
                return set()
            filtered=Discussions(db,self.thread,exclude=deny)
            self.assertEqual(filtered.visible([key]),{key})
            self.assertEqual(checked,[root,key])
            checked.clear()
            self.assertEqual(filtered.page(answer,None,40)[0],short)
            self.assertEqual(checked,[short,answer])
