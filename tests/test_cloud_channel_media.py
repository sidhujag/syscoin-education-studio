"""Owner uploads and scoped participant previews through the disposable HTTP fixture."""
from base64 import b64encode
from hashlib import sha256
from unittest import TestCase
from uuid import uuid4

from tests import test_cloud_people as people


API = people.API
PREVIEW = API + "channel-preview"
JPEG = b"\xff\xd8\xffsynthetic poster\xff\xd9"
ORIGINAL = b"\x89PNG\r\n\x1a\noriginal attachment"
DIGEST = sha256(JPEG).hexdigest()


class ChannelMedia(TestCase):
    fixture = people.Channels
    setUp, open, cold, login = fixture.setUp, fixture.open, fixture.cold, fixture.login
    identity, ok, owner_post = fixture.identity, fixture.ok, fixture.owner_post
    create, grant, add = fixture.create, fixture.grant, fixture.add
    remove, sign_in = fixture.remove, fixture.sign_in

    def upload(self):
        key = str(uuid4())
        data = dict(id=key, part=0, mime="image/png", size=len(ORIGINAL),
                    data=b64encode(ORIGINAL).decode(), preview=b64encode(JPEG).decode())
        self.ok(self.client.post(API+"upload", json=data))
        return key

    def publish(self, revision, key, **options):
        sent = self.owner_post("group-message", group_id=self.room, revision=revision,
                               body="Review this image.", media=[key], **options)
        return dict(group_id=self.room, event=sent["event_id"], slot=0, preview=DIGEST)

    def test_matching_bytes_do_not_share_prejoin_or_unselected_attachments(self):
        self.assertTrue(self.ok(self.client.get(API+"session"))["channel_previews"])
        self.add(email="nadine@example.org", name="Nadine Winter")
        prior = self.publish(2, self.upload(), share_previews=True)
        self.add(revision=2)
        hidden = self.publish(3, self.upload())
        key = self.upload()
        shared = self.publish(3, key, share_previews=True)
        guest = self.cold(self.sign_in())
        page = self.ok(guest.get(people.CHANNEL+str(self.room)))
        plain, visible = page["items"]
        self.assertEqual([plain["id"], visible["id"]], [hidden["event"], shared["event"]])
        self.assertFalse(plain.get("previews"))
        self.assertEqual(visible["previews"], [dict(slot=0, mime="image/png", preview=DIGEST)])
        for value in (key, b64encode(JPEG).decode(), b64encode(ORIGINAL).decode()):
            self.assertNotIn(value, str(page))
        for stale in (prior, hidden, dict(shared, slot=1), dict(shared, preview="0"*64)):
            self.assertEqual(guest.post(PREVIEW, json=stale).status_code, 409)
        self.assertEqual(self.ok(guest.post(PREVIEW, json=shared)), {"data": b64encode(JPEG).decode()})
        original = dict(id=key, event_id=shared["event"], part=0)
        self.assertEqual(guest.post(API+"media", json=original).status_code, 403)
        self.assertEqual(self.ok(self.client.post(API+"media", json=original)),
                         {"data": b64encode(ORIGINAL).decode()})

    def test_retired_document_selectors_leave_current_channel_media_available(self):
        self.add()
        key = self.upload()
        event = self.publish(2, key)["event"]
        directory = API + f"thread_files&member=group:{self.room}&category="
        guest = self.sign_in()
        for url in (directory + "files", API + f"briefing&item=update:{event}"):
            self.assertEqual(self.client.get(url).status_code, 400)
            self.assertEqual(guest.get(url).status_code, 403)
        item, = self.ok(self.client.get(directory + "media"))["items"]
        self.assertEqual((item["id"], item["media"][0]["id"]), (event, key))
        self.assertEqual(self.ok(self.client.get(directory + "links"))["items"], [])
        self.assertEqual(guest.get(directory + "media").status_code, 403)

    def test_exact_owner_session_rechecked_before_attachment_disclosure(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from studio import cloud, cloud_media, cloud_thread_files
        key=self.upload()
        event=self.publish(1,key)["event"]
        media=dict(id=key,event_id=event,part=0)
        directory=API+"thread_files&member=group:"+str(self.room)+"&category=media"
        other=self.open()
        self.login(client=other)
        other_token=other.cookies[cloud.SESSION]
        for module, name, request, secret in (
                (cloud_media,"transfer",lambda c:c.post(API+"media",json=media),b64encode(ORIGINAL).decode()),
                (cloud_thread_files,"read",lambda c:c.get(directory),key)):
            original=getattr(module,name)
            for before in (True,False):
                with self.subTest(read=name,before=before):
                    client=self.open()
                    self.login(client=client)
                    token=client.cookies[cloud.SESSION]
                    def revoke():
                        def logout():
                            self.service.identity.logout(token)
                            # Check the committed revocation from a fresh transaction,
                            # not the original portal's pre-logout read snapshot.
                            self.assertIsNone(self.service.identity.validate(token))
                        with ThreadPoolExecutor(max_workers=1) as worker:
                            worker.submit(logout).result(timeout=5)
                    def delayed(*args,**kwargs):
                        if before:
                            revoke()
                        result=original(*args,**kwargs)
                        if not before:
                            revoke()
                        return result
                    with patch.object(module,name,side_effect=delayed):
                        result=request(client)
                    self.assertEqual(result.status_code,401)
                    self.assertNotIn(secret,result.text)
                    self.assertEqual(client.get(API+"session").status_code,401)
                    self.assertIsNotNone(self.service.identity.validate(other_token))
                    self.assertIn(secret,request(other).text)
        # Current owner reads never require the shorter mutation freshness.
        user=self.service.identity.validate(other_token)
        with patch.object(self.service.identity,"_clock",return_value=user.fresh_until):
            self.assertIsNone(self.service.identity.validate(other_token,fresh=True))
            self.assertEqual(self.ok(other.post(API+"media",json=media)),
                             {"data":b64encode(ORIGINAL).decode()})
            self.assertIn(key,other.get(directory).text)

    def test_removed_file_and_replaced_channel_grant_reject_old_preview(self):
        actor = self.add()
        other = self.create("Other room")
        self.assertEqual(self.add(room=other), actor)
        first = self.upload()
        removed = self.publish(2, first, share_previews=True)
        survivor = self.publish(2, self.upload(), share_previews=True)
        guest = self.sign_in()
        self.ok(guest.post(PREVIEW, json=removed))
        self.assertEqual(guest.post(PREVIEW, json=dict(survivor, group_id=other)).status_code, 409)
        removal = dict(id=first, event_id=removed["event"], confirm=True)
        self.ok(self.client.post(API+"remove-media", json=removal))
        cold = self.cold(guest)
        self.assertEqual(cold.post(PREVIEW, json=removed).status_code, 409)
        self.assertFalse(self.ok(cold.get(people.CHANNEL+str(self.room)))["items"][0].get("previews"))
        self.ok(cold.post(PREVIEW, json=survivor))
        self.remove(actor)
        self.assertEqual(cold.post(PREVIEW, json=survivor).status_code, 403)
        self.assertEqual(self.add(revision=3), actor)
        self.assertEqual(cold.post(PREVIEW, json=survivor).status_code, 409)
        self.assertEqual(self.ok(cold.get(people.CHANNEL+str(self.room)))["items"], [])
