"""A bounded pinned-app projection without any provider or workspace access."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace

from studio import agent_store, org_apps


class PinnedCatalog(TestCase):
    def test_first_twelve_current_pins_only(self):
        identity = ("owner", "fictional owner")
        items, active, prefs, expected = {}, {}, {}, []
        for i in range(200):
            key = f"parcel-{i:03}"
            profile = dict(id=key, revision="fictional-revision", name=f"Parcel {i}",
                           provider="Example", description="Public parcel catalogue.")
            grant = dict(invoke=["lookup"], present=[], subscribe=False)
            items[key] = org_apps.Installation(profile, {}, {"owner": grant} if i % 17 else {})
            if i % 11:
                active[key] = items[key]

        # Retain exact preference order, distinct from directory ordering.
        for i in reversed(range(200)):
            key = f"parcel-{i:03}"
            item = items[key]
            grant = item.access.get("owner", dict(invoke=["lookup"], present=[], subscribe=False))
            binding = agent_store.digest((identity, item.profile["revision"], grant))
            current = i % 9 != 0
            pinned = i % 13 != 0
            prefs[key] = dict(binding=binding if current else "retired", epoch=i,
                              enabled=1, pinned=int(pinned), subscribed=0, floor=0)
            if key in active and "owner" in item.access and current and pinned:
                expected.append((key, agent_store.digest(["app-preferences-v1", binding])))

        visible = [key for key, item in items.items() if "owner" in item.access]
        available = [key for key in visible if key in active]
        hub = org_apps.Directory("fictional owner", items, {"owner": visible}, "fictional")
        # A synthetic already-resolved owner snapshot. Access/profile checks
        # below remain the actual directory methods. Nothing queries a provider.
        hub._principals["owner"] = (identity, prefs)
        hub._installations = SimpleNamespace(active=active, stamp="")
        original = org_apps.Access.profile
        calls = []

        def observed(access, *args, **kwargs):
            calls.append(access.install.profile["id"])
            return original(access, *args, **kwargs)

        with patch.object(org_apps.Access, "profile", observed):
            page = hub.catalog(None, 0, "owner", {"action": "catalog"})
        self.assertEqual([(p["id"], p["preference_stamp"]) for p in page["pins"]], expected[:12])
        self.assertEqual([p["id"] for p in page["items"]], available[:12])
        # The default directory uses twelve rows plus one lookahead.
        # The separate pin strip must project only its twelve valid rows.
        self.assertLessEqual(len(calls), 25)

        second = hub.catalog(None, 0, "owner", {"action": "catalog", "cursor": page["next"]})
        self.assertEqual([p["id"] for p in second["items"]], available[12:24])
        self.assertEqual(second["pins"], page["pins"])

        pinned = hub.catalog(None, 0, "owner", {"action": "catalog", "filter": "pinned"})
        self.assertEqual([p["id"] for p in pinned["pins"]], [key for key, _ in expected[:12]])
        self.assertEqual([p["id"] for p in pinned["items"]], sorted(key for key, _ in expected)[:12])

        # Fewer than twelve *current* pins are not filled using stale rows.
        for key, _ in expected[7:]:
            prefs[key]["binding"] = "retired"
        small = hub.catalog(None, 0, "owner", {"action": "catalog"})
        self.assertEqual([(p["id"], p["preference_stamp"]) for p in small["pins"]], expected[:7])
        for key, _ in expected[:7]:
            prefs[key]["binding"] = "retired"
        self.assertEqual(hub.catalog(None, 0, "owner", {"action": "catalog"})["pins"], [])
