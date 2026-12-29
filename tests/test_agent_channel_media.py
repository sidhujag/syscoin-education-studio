"""Signed, addressed room previews. No actual network, models or recordings."""
from base64 import b64decode
import json
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from studio import agent_arrival, cloud_media, org_arrival_media, organization
from studio import org_meet_chat, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as owner, test_arrival_media as uploads
from tests import test_agent_mail_media as worker


def post(f, room, text, *, parent=None, revision=1):
    """Exercise the owner action, substituting only upload validation."""
    with f.p.db() as db:
        version = store.settings(db)["version"]
    data = dict(action="group_message", version=version, request_id=uuid4().hex, group_id=room,
                revision=revision, body=text, media=[str(uuid4())], share_previews=True)
    if parent:
        data["reply_to"] = parent
    return organization.act(f.p.service.swarm, data, now=f.p.now, validate_previews=lambda ids: None)


class Channel(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,owner.Context())
        self.files = self.enterContext(uploads.Files(lambda:f.p.path))
        self.room = f.owner("create_group", title="Build", members=[f.b,f.d])["group_id"]
        for actor in (f.bob,f.dan,f.ada):
            f.call(actor,"poll",dict(media_previews=True))

    def share(self, text="@Bob Check the label.", **options):
        event = post(self.f, self.room, text, **options)["event_id"]
        self.files.add(event, uploads.JPEG)
        return event

    def source(self, **options):
        return self.f.request(self.f.bob,self.share(**options))

    def stale(self, source):
        f = self.f
        for action, item in (("poll",dict(preview=0)),("poll",dict(preview_check=True)),
                             ("deliver",dict(body="Old answer."))):
            self.assertRaises(ValueError,f.call,f.bob,action,dict(source,**item))

    def test_tag_only_no_implicit_responder_or_history_or_private_owner_tools(self):
        f = self.f
        root = self.share()
        for body in ("FYI", "What do you think?", "Bob, can you check this?"):
            self.assertFalse(post(f,self.room,body,parent=root).get("responders"))
        source = f.request(f.bob,root)
        msg, = f.call(f.bob,"poll",{})["messages"]
        self.assertEqual((msg["kind"],msg["id"]),("group",root))
        self.assertNotIn("reply",msg)
        for actor in (f.dan,f.ada):
            self.assertFalse(f.call(actor,"poll",{})["messages"])
            self.assertRaises(ValueError,f.call,actor,"poll",dict(source,preview=0))
        for data in (dict(recall=[root]),dict(lookup=owner.WORK),dict(preview_check=1)):
            self.assertRaises(ValueError,f.call,f.bob,"poll",dict(source,**data))
        view = f.call(f.bob,"poll",dict(source,preview=0))
        self.assertEqual(b64decode(view["preview"],validate=True),uploads.JPEG)
        self.assertEqual(set(view),{"slot","event","size","mime","preview"})
        sent = f.call(f.bob,"deliver",dict(source,body="Checked."))["event"]
        self.assertRaises(ValueError,f.call,f.bob,"poll",dict(source,preview=0))
        with f.p.db() as db:
            self.assertFalse(org_arrival_media.attached(db,sent))

    def test_digest_changes_after_replacement_removal_and_opt_out(self):
        f = self.f
        source = self.source()
        event = source["event"]
        f.call(f.bob,"poll",dict(source,preview=0))
        self.files.add(event,worker._VIDEO,mime="video/webm")
        self.stale(source)
        source = f.request(f.bob,event)
        disabled, = f.call(f.bob,"poll",dict(media_previews=False))["messages"]
        self.assertNotIn("media",disabled)
        self.stale(source)
        f.call(f.bob,"poll",dict(media_previews=True))
        source = f.request(f.bob,event)
        self.files.remove(event)
        self.stale(source)
        fresh = f.request(f.bob,event)
        self.assertRaises(ValueError,f.call,f.bob,"poll",dict(fresh,preview=0))

    def test_each_of_two_tags_is_independent_and_voice_use_blocks_both(self):
        f = self.f
        event = self.share("@Bob and @Dan, compare this.")
        first = f.request(f.bob,event)
        second = f.request(f.dan,event)
        self.assertNotEqual(first["source"],second["source"])
        self.assertRaises(ValueError,f.call,f.dan,"poll",dict(first,preview=0))
        f.call(f.bob,"poll",dict(first,preview=0))
        f.call(f.dan,"poll",dict(second,preview=0))
        with f.p.db() as db:
            org_meet_chat.queue(db,f.p.now,f.b,event,"a"*20)
        self.stale(first)
        self.assertRaises(ValueError,f.call,f.dan,"poll",dict(second,preview=0))

    def test_hidden_ancestor_invalidates_earlier_read(self):
        f = self.f
        first = self.share("First.")
        second = self.share("Second.",parent=first)
        source = self.source(parent=second)
        f.call(f.bob,"poll",dict(source,preview=0))
        with f.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(first,f.p.now+5))
        self.stale(source)
        self.assertFalse(any(item.get("media") for item in f.call(f.bob,"poll",{})["messages"]))

    def test_leave_rejoin_never_inherits_a_prior_tag_or_parent(self):
        f = self.f
        source = self.source()
        f.owner("remove_group",group_id=self.room,revision=1,members=[f.b])
        f.owner("add_group",group_id=self.room,revision=2,members=[f.b])
        self.stale(source)
        with self.assertRaisesRegex(store.Conflict,"new channel post"):
            self.share(parent=source["event"],revision=3)
        new = self.share(revision=3)
        messages = f.call(f.bob,"poll",{})["messages"]
        self.assertEqual([m["id"] for m in messages if m.get("media")],[new])
        self.assertNotIn(source["event"],[m["id"] for m in messages])
        self.assertEqual([m["id"] for m in messages],[new])

    def test_unavailable_for_blind_assignment_and_current_recheck(self):
        f = self.f
        source = self.source()
        with f.p.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(f.b,))
        self.stale(source)
        with f.p.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(f.b,))
        fresh=f.request(f.bob,source["event"])
        self.assertTrue(f.call(f.bob,"poll",dict(fresh,preview=0))["preview"])

    def test_hosted_unread_context_requires_tag_even_without_explicit_db(self):
        f = self.f
        public = self.share("For people.")
        tagged = self.share()
        legacy = f.owner("group_message",group_id=self.room,revision=1,body="Historical.")["event_id"]
        path = f.p.path
        self.files.add(legacy,uploads.JPEG,mark=False)
        posts = [dict(id=e,body="Current.") for e in (public,tagged,legacy)]
        def preview(actor,db=None):
            context = dict(messages=[],group_chats=[dict(posts=posts)],you=dict(id=actor))
            return [p.event for p in cloud_media.previews(path,context,db,now=f.p.now)]
        self.assertEqual(preview(f.b),[tagged,legacy])
        self.assertEqual(preview(f.d),[legacy])
        with f.p.db() as db:
            self.assertEqual(preview(f.b,db),[tagged,legacy])
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(tagged,f.p.now+5))
            self.assertEqual(preview(f.b,db),[legacy])


class Worker(TestCase):
    def setUp(self):
        self.w = w = setup_fixture(self,worker.Worker())
        self.f = f = w.f
        self.room = f.owner("create_group",title="Build",members=["coordinator",f.member])["group_id"]

    def share(self, body="@Leo Grey Read the compiler label."):
        event = post(self.f,self.room,body)["event_id"]
        self.w.files.add(event,worker._JPEG)
        return event

    def test_one_answer_in_group_uses_private_mind_without_private_actions_or_original_upload(self):
        w, f = self.w, self.f
        agent_arrival.call(f.a,"status",{},f.p.exchange)
        note = f.a.remember("The compiler uses the private core Violet.")
        f.a.memory(enabled=True,profile="A careful reviewer.",core=[note])
        self.share("Original private detail Cinnamon.")
        event = self.share()
        w.files.add(event,worker._VIDEO,slot=2,mime="video/webm")
        self.assertEqual(w.wake(resources=True),"completed")
        self.assertEqual(w.wake(resources=True),"idle")
        self.assertEqual([r["preview"] for r in w.previews()],[0,2])
        self.assertFalse(any("recall" in r or "lookup" in r for r in w.requests()))
        packet, = w.payloads()
        request = json.dumps(packet)
        self.assertFalse(packet["store"])
        self.assertIn("silent video stills",request)
        self.assertIn("Everyone in this channel",request)
        self.assertNotIn("Cinnamon",request)
        self.assertIn("Violet",request)
        self.assertIn("agent_private",request)
        self.assertNotIn("Violet",str(w.requests("deliver")))
        fields = packet["text"]["format"]["schema"]["properties"]
        self.assertEqual(set(fields),{"action","text"})
        # A history action can open only its local memory. No shared tool or
        # original media access was granted; read still acknowledges silently.
        self.assertEqual(fields["action"]["enum"],["answer","history","read"])
        sent, = w.requests("deliver")
        self.assertEqual(set(sent),{"event","source","body"})
        self.assertEqual(sent["event"],event)
        self.assertEqual(f.history("group:"+str(self.room))[-1]["reply_to"],event)
        self.assertEqual(len(f.runs()),1)
        with f.a.store() as db:
            saved = db.serialize()
        for jpeg in (worker._JPEG,worker._VIDEO):
            self.assertEqual(request.count(worker.encoded(jpeg)),1)
            self.assertNotIn(worker.encoded(jpeg).encode(),saved)
            self.assertNotIn(jpeg,saved)

    def test_untagged_question_is_not_an_automatic_turn(self):
        self.share("Anyone recognize this?")
        self.assertEqual(self.w.wake(),"idle")
        self.assertFalse(self.w.previews())
        self.assertFalse(self.w.payloads())

    def test_plain_mail_remains_text_only_even_after_advertising(self):
        w = self.w
        self.assertEqual(w.wake(),"idle")
        self.share()
        self.assertEqual(w.wake(tools=False),"completed")
        self.assertFalse(w.available())
        self.assertFalse(w.previews())
        packet, = w.payloads()
        self.assertIn("No attachment was supplied",packet["input"])
        self.assertNotIn("image_url",str(packet))

    def test_text_grant_cannot_fetch_or_forward_the_file(self):
        w = self.w
        w.grant(approved=False)
        self.share()
        self.assertEqual(w.wake(),"completed")
        self.assertFalse(w.previews())
        self.assertNotIn("image_url",str(w.payloads()))

    def test_last_file_removed_before_dispatch(self):
        event = self.share()
        def withdraw(request):
            reply = self.f.p.exchange(request)
            if "preview" in request["data"]:
                self.w.files.remove(event)
            return reply
        self.assertEqual(self.w.wake(send=withdraw),"held")
        self.assertEqual(self.w.wake(),"held")
        self.assertFalse(self.w.payloads())
        self.assertFalse(self.w.requests("deliver"))

    def test_removed_after_provider_connect_before_post_never_discloses_preview(self):
        event = self.share()
        self.w.http.connect.side_effect = lambda: self.w.files.remove(event)
        self.assertEqual(self.w.wake(),"failed")
        self.assertFalse(self.w.payloads())
        self.assertFalse(self.w.requests("deliver"))
        run, = self.f.runs()
        self.assertEqual((run["state"],run["inputs"],run["outputs"],run["cost"]),("failed",0,0,0))
        self.assertEqual(self.w.wake(),"held")
        self.assertFalse(self.w.payloads())

    def test_removal_after_dispatch_does_not_send_a_stale_answer(self):
        event = self.share()
        def remove():
            self.w.files.remove(event)
            return worker.response()
        self.w.http.getresponse.side_effect = remove
        self.assertEqual(self.w.wake(),"held")
        self.assertEqual(self.w.wake(),"held")
        self.assertEqual(len(self.w.payloads()),1)
        self.assertFalse(self.w.requests("deliver"))

    def test_private_question_arriving_during_fetch_does_not_enter_the_channel(self):
        self.share()
        added = []
        def during(request):
            reply = self.f.p.exchange(request)
            if "preview" in request["data"]:
                added.append(self.f.owner(body="Private note Marigold.")["event_id"])
            return reply
        self.assertEqual(self.w.wake(send=during,resources=True),"completed")
        self.assertNotIn("Marigold",str(self.w.payloads()))
        self.assertEqual(len(self.w.requests("deliver")),1)
        poll = agent_arrival.call(self.f.a,"poll",{},self.f.p.exchange)["result"]
        self.assertEqual([m["id"] for m in poll["messages"]],added)

    def test_revoked_grant_while_fetching_prevents_model_and_delivery(self):
        self.share()
        def revoke(request):
            reply = self.f.p.exchange(request)
            if "preview" in request["data"]:
                self.w.grant(approved=False)
            return reply
        self.assertEqual(self.w.wake(send=revoke),"held")
        self.assertEqual(self.w.wake(),"held")
        self.assertFalse(self.w.payloads())
        self.assertFalse(self.w.requests("deliver"))

    def test_lost_delivery_receipt_never_repeats_the_turn(self):
        self.share()
        def drop(request):
            reply = self.f.p.exchange(request)
            if request["action"]=="deliver":
                raise TimeoutError
            return reply
        self.assertEqual(self.w.wake(send=drop),"check slot")
        self.assertEqual(self.w.wake(),"idle")
        self.assertEqual(len(self.w.payloads()),1)
        self.assertEqual(len(self.w.previews()),1)
        self.assertEqual(len(self.w.requests("deliver")),1)
        self.assertEqual(len(self.f.history("group:"+str(self.room))),2)

    def test_unknown_model_receipt_does_not_reopen_a_file(self):
        self.share()
        self.w.http.getresponse.side_effect = TimeoutError
        self.assertEqual(self.w.wake(),"unknown")
        self.assertEqual(self.w.wake(),"unknown")
        self.assertEqual(len(self.w.payloads()),1)
        self.assertEqual(len(self.w.previews()),1)
        self.assertFalse(self.w.requests("deliver"))
