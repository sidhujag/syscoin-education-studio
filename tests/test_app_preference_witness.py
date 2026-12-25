"""Metadata-only personal preference decisions after same-scope grant reissue."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from studio import org_apps
from tests import test_studio_apps as fixture


class Local(TestCase):
    postgres = False

    def setUp(self):
        f = fixture.Apps()
        self.addCleanup(f.doCleanups)
        f.setUp()
        if self.postgres:
            f.p._large_chart_backend()
        self.p, self.client, self.entry, self.key, self.room = f.p, f.client, f.entry, f.key, f.room
        self.api, self.install = f.api, f.install
        self.transport, self.discovery = f.transport, f.discovery
        # Never connect to or enumerate a provider. Only current catalog
        # metadata and explicit personal preferences use the test harness.
        self.transport.side_effect=AssertionError("No provider invocation")
        self.discovery.side_effect=AssertionError("No provider discovery")

    def state(self):
        with self.p.db() as db:
            return [tuple(r) for r in db.execute("""SELECT actor,app,binding,epoch,enabled,pinned,subscribed,floor
                FROM org_app_preferences ORDER BY actor,app""")]

    def test_delayed_exact_enablement_should_require_current_grant_review(self):
        # All identities and app metadata are synthetic. Reissue the exact same
        # tool/subscribe mask; only the existing grant revision changes.
        original,=self.client.catalog()["items"]
        owner,=self.api(dict(action="catalog"))["items"]
        other,=self.api(dict(action="catalog"),"guest")["items"]
        self.api(dict(action="preferences",app=owner["id"],revision=owner["revision"],preference_stamp=owner["preference_stamp"],enabled=True,pinned=True,subscribed=True))
        self.api(dict(action="preferences",app=other["id"],revision=other["revision"],preference_stamp=other["preference_stamp"],enabled=True,pinned=True,subscribed=True),"guest")
        self.client.preferences(original,enabled=True)
        old=self.state()
        self.entry["access"][self.key]=dict(self.entry["access"][self.key],revision="synthetic-review-next")
        self.install()
        current,=self.client.catalog()["items"]
        self.assertEqual(current["permissions"],original["permissions"])
        self.assertFalse(current["enabled"] or current["pinned"] or current["subscribed"])
        self.assertEqual(self.state(),old)
        self.assertEqual(current["revision"],original["revision"])
        self.assertNotEqual(current["preference_stamp"],original["preference_stamp"])
        self.assertNotEqual(current["preference_stamp"],owner["preference_stamp"])
        self.assertNotEqual(current["preference_stamp"],other["preference_stamp"])
        for actor,prior in (("owner",owner),("guest",other)):
            item,=self.api(dict(action="catalog"),actor)["items"]
            self.assertTrue(item["enabled"] and item["pinned"] and item["subscribed"])
            self.assertEqual(item["preference_stamp"],prior["preference_stamp"])
        # Client retains the previous observed app metadata. Delayed request
        # is the old explicit enable/pin/follow choice, not a new review.
        self.transport.assert_not_called();self.discovery.assert_not_called()
        old_request={"app":original["id"],"revision":original["revision"],"enabled":True,"pinned":True,"subscribed":True}
        try:
            result=self.client.preferences(original,enabled=True,pinned=True,subscribed=True)
        except (PermissionError,ValueError):
            result=None
        after,=self.client.catalog()["items"]
        self.transport.assert_not_called();self.discovery.assert_not_called()
        self.assertIsNone(result,"A stale prior personal decision should not enable the reissued grant.")
        self.assertFalse(after["enabled"] or after["pinned"] or after["subscribed"])
        self.assertEqual(old,self.state())
        # A missing witness cannot positively enable a newly issued grant.
        self.assertRaisesRegex(ValueError,"Refresh Apps",self.client._send,"preferences",**old_request)
        self.assertRaises(ValueError,self.client.preferences,owner,enabled=True)
        found,=self.client.discover("Room finder",kinds=["app"])["items"]
        self.assertEqual(found["preference_stamp"],current["preference_stamp"])
        enabled=self.client.preferences(found,enabled=True)
        self.assertTrue(enabled["enabled"])
        self.assertEqual(enabled["preference_stamp"],current["preference_stamp"])
        # Same current grant, independent preferences remain compatible.
        pinned=self.client.preferences(found,pinned=True,subscribed=True)
        self.assertTrue(pinned["pinned"] and pinned["subscribed"])
        self.assertEqual(pinned["preference_stamp"],current["preference_stamp"])
        target = {"app": found["id"], "revision": found["revision"]}
        before = self.state()
        for kind in ("pinned", "subscribed", "enabled"):
            reduction = {kind: False}
            with self.subTest(actor="signed", kind=kind):
                self.assertRaisesRegex(ValueError,"Refresh Apps",self.client._send,"preferences",**target,**reduction)
                self.assertRaisesRegex(ValueError,"Refresh Apps",self.client.preferences,original,**reduction)
                self.assertRaisesRegex(ValueError,"Refresh Apps",self.client.preferences,owner,**reduction)
                self.assertEqual(before,self.state())
                reduced = self.client.preferences(found,**reduction)
                self.assertFalse(reduced[kind])
                self.assertEqual(reduced["preference_stamp"], current["preference_stamp"])
                before = self.state()
        self.assertFalse(reduced["enabled"] or reduced["pinned"] or reduced["subscribed"])
        self.transport.assert_not_called();self.discovery.assert_not_called()

    def test_first_owner_and_participant_enable_requires_current_personal_review(self):
        for token,actor in (("owner","owner"),("guest",self.room.actor)):
            prior,=self.api(dict(action="catalog"),token)["items"]
            self.assertFalse(prior["enabled"])
            self.entry["access"][actor]=dict(self.entry["access"][actor],revision="same-mask-reissue")
            self.install()
            current,=self.api(dict(action="catalog"),token)["items"]
            self.assertEqual(current["revision"],prior["revision"])
            self.assertNotEqual(current["preference_stamp"],prior["preference_stamp"])
            change=dict(action="preferences",app=prior["id"],revision=prior["revision"],enabled=True)
            self.assertRaisesRegex(ValueError,"Refresh Apps",self.api,change,token)
            self.assertRaises(ValueError,self.api,dict(change,preference_stamp=prior["preference_stamp"]),token)
            found,=self.api(dict(action="catalog",query=prior["name"]),token)["items"]
            self.assertEqual(found["preference_stamp"],current["preference_stamp"])
            result=self.api(dict(change,preference_stamp=found["preference_stamp"],pinned=True,subscribed=True),token)["item"]
            self.assertTrue(result["enabled"] and result["pinned"] and result["subscribed"])
            self.assertEqual(result["preference_stamp"],found["preference_stamp"])
            target = dict(action="preferences",app=found["id"],revision=found["revision"])
            before = self.state()
            for kind in ("pinned", "subscribed", "enabled"):
                reduction = dict(target, **{kind: False})
                with self.subTest(actor=token, kind=kind):
                    self.assertRaisesRegex(ValueError,"Refresh Apps",self.api,reduction,token)
                    self.assertRaisesRegex(ValueError,"Refresh Apps",self.api,
                                           dict(reduction,preference_stamp=prior["preference_stamp"]),token)
                    self.assertEqual(before,self.state())
                    result = self.api(dict(reduction,preference_stamp=found["preference_stamp"]),token)["item"]
                    self.assertFalse(result[kind])
                    self.assertEqual(result["preference_stamp"],found["preference_stamp"])
                    before = self.state()
            self.assertFalse(result["enabled"] or result["pinned"] or result["subscribed"])
        self.transport.assert_not_called();self.discovery.assert_not_called()

    def test_current_placement_and_installation_binding_remain_separate(self):
        old, = self.client.catalog()["items"]
        self.client.preferences(old, enabled=True)
        self.p.share(False)
        self.assertRaises((ValueError, PermissionError), self.client.catalog)
        self.p.share(True)
        current, = self.client.catalog()["items"]
        self.assertEqual(current["revision"], old["revision"])
        self.assertNotEqual(current["preference_stamp"], old["preference_stamp"])
        self.assertFalse(current["enabled"])
        self.assertRaises(ValueError, self.client.preferences, old, enabled=True)
        self.assertTrue(self.client.preferences(current, enabled=True)["enabled"])
        # A changed installation has its own global revision; no positive
        # preference from its old binding can start the replacement.
        self.entry["revision"] = "metadata-contract-next"
        self.install()
        replacement, = self.client.catalog()["items"]
        self.assertNotEqual(replacement["revision"], current["revision"])
        self.assertNotEqual(replacement["preference_stamp"], current["preference_stamp"])
        self.assertFalse(replacement["enabled"])
        self.assertRaises(ValueError, self.client.preferences, current, enabled=True)
        self.assertTrue(self.client.preferences(replacement, enabled=True)["enabled"])
        self.transport.assert_not_called()
        self.discovery.assert_not_called()

    def test_only_selected_catalog_and_find_apps_get_a_witness(self):
        extras = [dict(self.entry, id=f"room-{i:03d}", name=f"Room finder {i}")
                  for i in range(120)]
        self.install(*extras)
        original = org_apps.Access.preference_stamp.func
        calls = []

        def counted(access):
            calls.append(access.install.profile["id"])
            return original(access)

        with patch.object(org_apps.Access, "preference_stamp", property(counted)):
            for read in (lambda: self.client.catalog(),
                         lambda: self.client.catalog("Room finder"),
                         lambda: self.client.discover("Room finder", kinds=["app"])):
                calls.clear()
                page = read()
                ids = [item["id"] for item in page["items"]]
                self.assertGreater(len(ids), 0)
                self.assertLess(len(ids), 121)
                self.assertIsNotNone(page["next"])
                self.assertEqual(calls, ids)
                self.assertEqual(len({item["preference_stamp"] for item in page["items"]}), len(ids))
        self.transport.assert_not_called()
        self.discovery.assert_not_called()


    def test_catalog_witnesses_are_bounded_to_returned_items_and_pins(self):
        extras = [dict(self.entry, id=f"room-fixture-{i:03d}", name=f"Synthetic workspace finder {i:03d}")
                  for i in range(35)]
        self.install(*extras)
        items = []
        cursor = 0
        while True:
            page = self.client.catalog(cursor=cursor)
            items.extend(page["items"])
            cursor = page["next"]
            if cursor is None:
                break
        self.assertEqual(len(items), 36)
        expected = {item["id"]: item["preference_stamp"] for item in items}
        for app in items:
            pinned = self.client.preferences(app, enabled=True, pinned=True)
            self.assertTrue(pinned["enabled"] and pinned["pinned"])
            self.assertEqual(pinned["preference_stamp"], expected[app["id"]])
        original = org_apps.Access.preference_stamp.func
        calls = []

        def counted(access):
            calls.append(access.install.profile["id"])
            return original(access)

        with patch.object(org_apps.Access, "preference_stamp", property(counted)):
            cursor = 0
            for offset in range(0, len(items), 12):
                calls.clear()
                page = self.client.catalog(cursor=cursor, filter="pinned")
                page_ids = [row["id"] for row in page["items"]]
                pins = [row["id"] for row in page["pins"]]
                self.assertEqual(page_ids, [row["id"] for row in items[offset:offset+12]])
                self.assertEqual(pins, sorted(expected)[:12])
                self.assertEqual(calls, list(dict.fromkeys(page_ids + pins)))
                for row in (*page["items"], *page["pins"]):
                    self.assertTrue(row["enabled"] and row["pinned"])
                    self.assertFalse(row["subscribed"])
                    self.assertEqual(row["preference_stamp"], expected[row["id"]])
                cursor = page["next"]
            self.assertIsNone(cursor)
        self.transport.assert_not_called()
        self.discovery.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
class Postgres(Local):
    postgres = True
