"""Room-scoped, owner-managed participation. No Google credentials or external calls."""
from hashlib import sha256
from unittest import TestCase

from studio import org_chat, org_chat_cleanup as trash, org_clean_start as clean
from studio import org_groups, org_people as api, org_store as store, pg_workspace
from tests import test_org_group_sources as sources


NOW = 1_800_000_000
OWNER = "Host@example.org"
EMAIL = "Sam+design@Example.org"
NAME = "Sam Millér"
ADDRESS = sha256(EMAIL.lower().encode()).hexdigest()


class People(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = pg_workspace._bootstrap(None)

    def open(self, image):
        self.db = store.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.deserialize(image)
        self.db.execute("PRAGMA foreign_keys=ON")

    def setUp(self):
        self.open(self.image)
        self.first = self.room("Workshop")
        self.second = self.room("Roadmap")

    def reopen(self):
        self.db.commit()
        self.open(self.db.serialize())

    def room(self, title, *, actor="owner"):
        return org_chat.change(self.db, NOW, dict(action="create_group", title=title,
            members=["engineering", "developers"]), actor=actor)["group_id"]

    def revision(self, room):
        return org_chat._group(self.db, room)["revision"]

    def add(self, room, email=EMAIL, name=NAME, revision=None):
        data = dict(action="add", group_id=room, email=email, name=name,
                    revision=self.revision(room) if revision is None else revision)
        return api.change(self.db, NOW, data, owner=OWNER)["id"]

    def remove(self, room, actor, revision=None):
        data = dict(action="remove", group_id=room, id=actor,
                    revision=self.revision(room) if revision is None else revision)
        return api.change(self.db, NOW, data, owner=OWNER)

    def say(self, room, body="For the workshop.", **options):
        return org_chat.post(self.db, NOW, dict(group_id=room, body=body,
            revision=self.revision(room)), **options)["event_id"]

    def archive(self, room, *, restore=False):
        group = org_groups.groups(self.db, NOW, [room])[room]
        return org_groups.owner(self.db, NOW, dict(action="restore_group" if restore else "archive_group",
            group_id=room, checkpoint=group["status"]["checkpoint"]))

    def test_read_only_legacy_workspace_has_no_implicit_grants(self):
        self.db.execute("PRAGMA query_only=ON")
        self.assertIsNone(api.identity(self.db, ADDRESS))
        self.assertEqual(api.channels(self.db, "human-" + "1"*32), [])
        self.assertEqual(api.people(self.db, self.first), [])
        self.assertEqual(api.names(self.db, ["owner", "coordinator"]), {})

    def test_only_digest_and_room_grant_no_member_or_private_chat(self):
        db = self.db
        first = self.say(self.first)
        other = self.say(self.second)
        count = db.execute("SELECT count(*) FROM org_members").fetchone()[0]
        actor = self.add(self.first)
        self.assertRegex(actor, r"^human-[0-9a-f]{32}$")
        self.assertEqual(self.revision(self.first), 2)
        self.assertEqual(api.identity(db, ADDRESS), actor)
        for unknown in (EMAIL, ADDRESS.upper(), sha256(b"sam@example.org").hexdigest(), actor, None):
            self.assertIsNone(api.identity(db, unknown))
        self.assertEqual(api.people(db, self.first), [dict(id=actor, name=NAME)])
        self.assertEqual(api.people(db, self.second), [])
        self.assertEqual(api.channels(db, actor), [
            dict(id=self.first, title="Workshop", revision=2, joined_after=other)])
        for user in ("owner", "engineering", None, ADDRESS):
            self.assertEqual(api.channels(db, user), [])
        self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], count)
        with self.assertRaises(ValueError):
            store.member(db, actor)
        with self.assertRaises(ValueError):
            org_chat.history(db, NOW, "dm:" + actor)
        with self.assertRaises(ValueError):
            self.say(self.first, actor=actor)
        page = org_chat.history(db, NOW, f"group:{self.first}")
        added = page["group"]["changes"][-1]
        self.assertEqual((added["after_event"], added["actor"], added["members"]), (first, "owner", [actor]))
        self.assertNotIn(ADDRESS, str(page))
        self.assertNotIn(EMAIL.lower().encode(), db.serialize().lower())
        self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_same_person_in_two_rooms_and_new_identity_after_last_removal(self):
        a, b = self.first, self.second
        who = self.add(a)
        self.assertEqual(self.add(b, EMAIL.lower()), who)
        self.reopen()
        db = self.db
        self.assertEqual([r["id"] for r in api.channels(db, who)], [a, b])
        self.assertEqual(self.remove(a, who), dict(id=who, group_id=a, revision=3))
        self.assertEqual(api.identity(db, ADDRESS), who)
        self.assertEqual([r["id"] for r in api.channels(db, who)], [b])
        missed = self.say(a)
        self.assertEqual(self.add(a), who)
        self.assertEqual(api.channels(db, who)[0]["joined_after"], missed)
        self.remove(b, who)
        self.remove(a, who)
        self.assertIsNone(api.identity(db, ADDRESS))
        self.assertEqual(api.names(db, [who]), {who: NAME})
        another = self.say(a)
        fresh = self.add(a)
        self.assertNotEqual(who, fresh)
        self.assertEqual(api.identity(db, ADDRESS), fresh)
        self.assertEqual(api.channels(db, who), [])
        self.assertEqual(api.channels(db, fresh)[0]["joined_after"], another)
        self.assertEqual(api.names(db, [who, fresh, "owner"]), {who: NAME, fresh: NAME})
        with self.assertRaises(store.Conflict):
            self.remove(a, who)

    def test_rejects_duplicate_or_changed_participants_and_stale_group(self):
        key = self.first
        actor = self.add(key)
        with self.assertRaises(ValueError):
            self.add(key, EMAIL.upper())
        with self.assertRaises(ValueError):
            self.add(self.second, name="Someone else")
        with self.assertRaises(store.Conflict):
            self.remove(key, actor, revision=1)
        with self.assertRaises(store.Conflict):
            self.remove(self.second, actor)
        with self.assertRaises(store.Conflict):
            self.add(key, "tess@example.org", "Tess Smith", revision=1)
        with self.assertRaises(store.Conflict):
            org_chat.post(self.db, NOW, dict(group_id=key, revision=1, body="Before Sam joined."))
        self.assertEqual(self.revision(key), 2)
        self.assertEqual(self.revision(self.second), 1)
        self.assertEqual(api.identity(self.db, ADDRESS), actor)

    def test_only_exact_room_and_identity_data_is_accepted(self):
        original = dict(action="add", group_id=self.first, revision=1, name=NAME, email=EMAIL)
        errors = [dict(action="admin"), dict(email=OWNER.lower()), dict(email=" x@example.org"),
                  dict(email="bad"), dict(email="☃@example.org"), dict(email=None),
                  dict(role="owner"), dict(member_id="engineering"), dict(id="owner"),
                  dict(revision=True), dict(group_id=True), dict(group_id="dm:coordinator"),
                  dict(group_id=2048), dict(revision=0), dict(group_id=[])]
        for fields in errors:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                api.change(self.db, NOW, {**original, **fields}, owner=OWNER)
        with self.assertRaises(ValueError):
            api.change(self.db, NOW, original, owner="")
        self.assertEqual(self.revision(self.first), 1)
        self.assertIsNone(api.identity(self.db, ADDRESS))

    def test_reserved_labels_and_historical_names_cannot_be_borrowed(self):
        for name in ("", " . ", "ＹＯＵ", "ÓwNeR", "O.w.n.e.r", "Studio", "host", "Aster", "aster venn", "engineering",
                     "human-" + "f"*32, "Person 555 555 5555",
                     "Aster\u200b", "Sam <example>", "Sam@example.org", "https://example.org", "Name"*16):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.add(self.first, name=name)
        who = self.add(self.first)
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.add(self.second, "someone@example.org", "SAM MILLER")
            with self.assertRaises(ValueError):
                store.hire(self.db, NOW, store.member(self.db, "engineering"), "staff", name="Sam Miller")
            if api.identity(self.db, ADDRESS):
                self.remove(self.first, who)

    def test_human_names_can_use_local_scripts_and_short_distinguishers(self):
        for index, name in enumerate(("चन्द्र", "张晓 2", "Raúl O’Brian")):
            with self.subTest(name=name):
                actor = self.add(self.first, f"person{index}@example.org", name)
                self.assertEqual(api.names(self.db, [actor]), {actor: name})

    def test_archive_removes_only_that_room_restore_does_not_grant_access(self):
        key = self.first
        self.say(key)
        who = self.add(key)
        other = self.add(key, "lin@example.org", "Lin Su")
        self.add(self.second)
        self.assertTrue(self.archive(key)["archived"])
        self.reopen()
        self.assertEqual(self.revision(key), 4)
        self.assertEqual(api.people(self.db, key), [])
        self.assertEqual(api.channels(self.db, other), [])
        self.assertEqual(api.identity(self.db, ADDRESS), who)
        self.assertIsNone(api.identity(self.db, sha256(b"lin@example.org").hexdigest()))
        with self.assertRaises(store.Conflict):
            self.add(key)
        self.assertFalse(self.archive(key, restore=True)["archived"])
        self.assertEqual(api.people(self.db, key), [])
        self.assertEqual(api.channels(self.db, other), [])
        with self.assertRaises(store.Conflict):
            self.add(key, revision=3)
        latest = self.say(key)
        self.assertEqual(self.add(key), who)
        self.assertEqual(api.channels(self.db, who)[0]["joined_after"], latest)

    def test_trash_and_restore_do_not_copy_human_grants(self):
        key = self.first
        who = self.add(key)
        trash._trash(self.db, NOW, "removed", [key], [], {})
        self.assertIsNone(api.identity(self.db, ADDRESS))
        self.assertEqual(api.channels(self.db, who), [])
        with self.assertRaises(store.Conflict):
            self.add(key, revision=3)
        self.assertEqual(trash.move(self.db, NOW, dict(restore="removed")), dict(restored=True))
        self.assertIsNone(api.identity(self.db, ADDRESS))
        self.assertEqual(api.people(self.db, key), [])
        self.assertNotEqual(self.add(key), who)

    def test_clean_start_invalidates_old_grants_and_approval_and_releases_reserved_names(self):
        key = self.first
        before = clean.activity(self.db)
        who = self.add(key)
        after = clean.activity(self.db)
        self.assertNotEqual(before, after)
        self.add(self.second)
        self.assertNotEqual(after, clean.activity(self.db))
        other = self.add(key, "lin@example.org", "Lin Su")
        self.remove(key, other)
        image = clean.build(self.db, NOW)
        for item in (who, other, ADDRESS, "sam miller"):
            self.assertNotIn(item.encode(), image)
        self.open(image)
        self.assertEqual(api.names(self.db, [who, other]), {})
        self.assertIsNone(api.identity(self.db, ADDRESS))
        self.assertEqual(api.channels(self.db, who), [])
        new = self.room("Workshop")
        self.assertGreater(new, self.second)
        with self.assertRaises(store.Conflict):
            self.add(key, revision=4)
        fresh = self.add(new)
        self.assertNotEqual(fresh, who)
        self.assertIsNone(self.db.execute("PRAGMA foreign_key_check").fetchone())


class Title(TestCase):
    def test_room_grant_never_unmasks_a_withdrawn_title(self):
        run = sources.GroupSources()
        self.addCleanup(run.doCleanups)
        run.setUp()
        run.join()
        with store.database(run.f.path, write=True) as db:
            actor = api.change(db, run.f.now, dict(action="add", group_id=1, revision=2,
                email=EMAIL, name=NAME), owner=OWNER)["id"]
            self.assertEqual(api.channels(db, actor)[0]["title"], sources.TITLE)
        run.correct()
        with store.database(run.f.path) as db:
            self.assertEqual(api.channels(db, actor)[0]["title"], "Group #1 · source on hold")
