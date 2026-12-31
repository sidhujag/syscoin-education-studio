"""Seek actual owner Apps pages on fresh transactions, without services or media."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_apps, app_meet, cloud_apps, cloud_identity, org_apps, org_attendance, org_roster
from studio import org_store as store, org_voice_access
from tests.native_signed_checks import measured
from tests import test_app_meet as fixture, test_independent_voice as independent


class Pages(TestCase):
    def setUp(self):
        self.voice = f = independent.IndependentVoice()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team = t = f.team
        self.user = cloud_identity.Principal("owner@example.org","owner",t.now+3600,t.now+300)
        t.service.identity = SimpleNamespace(validate=lambda token, **kw: self.user if token=="local" else None)
        t.service.pool=t.path.pool
        t.service.apps = org_apps.Hub(owner="owner@example.org", native=(app_meet.APP,))
        app, = self.owner(action="catalog")["items"]
        self.app = dict(app=app["id"], revision=app["revision"])
        self.tools = {item["name"]: item for item in self.owner(action="tools", **self.app)["items"]}

    def owner(self, **data):
        return cloud_apps.portal(self.team.service, "local", self.user, data)

    def call(self, tool="attendance", **args):
        return self.owner(action="call", **self.app, tool=tool, arguments=args,
                          version=self.tools[tool]["version"], request_id=uuid4().hex)["item"]

    def page(self, **args):
        return self.call(**args)["data"]

    def fill(self, count):
        now = self.team.now
        members = [(f"worker-{n:05}", ("Agent" if n % 2 else "agent") + f" {n:05}") for n in range(count)]
        with self.team.db() as db:
            db.executemany(org_roster._INSERT, ((member, "coordinator", "studio", "staff", name,
                            "Reviewer", "Global", "", "", now) for member, name in members))
            org_attendance._install(db)
            db.execute("""INSERT INTO org_attendance(actor,room,binding,expires,cleanup_until,checked,
                    state,ticket) SELECT id,'room',id,%s,%s,%s,'ready',id FROM org_members
                    WHERE id LIKE 'worker-%%'""", (now+600, now+660, now))
        return members

    def test_headless_owner_follows_next_and_targets_last_without_guessing(self):
        members = self.fill(81)
        tool = self.tools["attendance"]
        schema = self.owner(action="describe", **self.app, tool=tool["name"], version=tool["version"])["item"]
        self.assertEqual(schema["inputSchema"]["properties"]["cursor"]["title"], "Continue after")
        self.assertIn("Continue after", self.call()["summary"])
        items, page = [], self.page()
        while True:
            items.extend(page["items"])
            self.assertLessEqual(len(items), len(members))
            if not page.get("next"):
                break
            self.assertEqual(page["next"], items[-1]["name"])
            page = self.page(cursor=page["next"])
        self.assertEqual([(x["member"], x["name"]) for x in items], members)
        for value in members[-1]:
            self.assertEqual(self.page(member=value), {"items": items[-1:]})
        with self.assertRaises(ValueError):
            self.page(member=items[-1]["name"].upper())
        with self.assertRaises(ValueError):
            self.page(cursor=items[0]["name"], member=items[-1]["member"])
        for invalid in (0, "", "x"*101):
            with self.assertRaises(ValueError):
                self.page(cursor=invalid)

    def test_removed_cursor_stays_usable_and_later_ambiguous_or_stale_rows_are_skipped(self):
        members = self.fill(70)
        first = self.page()
        last = first["items"][-1]["member"]
        cut = len(first["items"])
        with self.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s", (self.team.now, last))
            db.execute("UPDATE org_attendance SET checked=0 WHERE actor=%s", (members[cut][0],))
            db.execute("""INSERT INTO org_attendance(actor,room,binding,expires,cleanup_until,checked,
                    state,ticket) SELECT actor,'other',binding,expires,cleanup_until,checked,
                    state,'other-'||ticket FROM org_attendance WHERE actor>=%s AND actor<%s""",
                       (members[cut+1][0], members[cut+21][0]))
        second = self.page(cursor=first["next"])
        self.assertEqual(second["items"][0]["member"], members[cut+21][0])
        self.assertEqual(self.page(member=members[cut+1][0]), {"items": []})
        self.assertEqual(len(second["items"]), cut)
        self.team.now += org_attendance.FRESH
        self.assertEqual(self.page(cursor=second["next"]), {"items": []})

    def test_multiple_empty_raw_pages_preserve_visible_cursor_and_exact_current_identity(self):
        members=self.fill(100)
        with self.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id>=%s AND id<%s",
                       (self.team.now,members[0][0],members[20][0]))
            db.execute("UPDATE org_attendance SET checked=0 WHERE actor>=%s AND actor<%s",
                       (members[20][0],members[40][0]))
            db.execute("""INSERT INTO org_attendance(actor,room,binding,expires,cleanup_until,checked,
                state,ticket) SELECT actor,'other',binding,expires,cleanup_until,checked,
                state,'other-'||ticket FROM org_attendance WHERE actor>=%s AND actor<%s""",
                       (members[40][0],members[60][0]))
        first=self.page()
        self.assertEqual([(x["member"],x["name"]) for x in first["items"]],members[60:76])
        self.assertEqual(first["next"],members[75][1])
        next_page=self.page(cursor=first["next"])
        self.assertEqual([(x["member"],x["name"]) for x in next_page["items"]],members[76:92])
        last=self.page(cursor=next_page["next"])
        self.assertEqual([(x["member"],x["name"]) for x in last["items"]],members[92:])
        self.assertNotIn("next",last)
        for index in (20,40):
            self.assertEqual(self.page(member=members[index][0]),{"items":[]})
        with self.assertRaises(ValueError):
            self.page(member=members[0][0])
        for value in members[-1]:
            self.assertEqual(self.page(member=value),{"items":last["items"][-1:]})

    def test_small_complete_page_and_exact_id_precedence(self):
        first, other = self.fill(2)
        with self.team.db() as db:
            db.execute("UPDATE org_members SET name=%s WHERE id=%s", (first[0], other[0]))
        page = self.page()
        self.assertEqual(set(page), {"items"})
        self.assertEqual(len(page["items"]), 2)
        self.assertEqual(self.page(member=first[0])["items"][0]["member"], first[0])

    def test_follow_tracks_connection_changes_and_ignores_ordinary_heartbeats(self):
        visit, _ = self.voice.admitted()
        self.owner(action="preferences", **self.app, subscribed=True)
        self.team.now += 5
        with self.team.db() as db:
            db.execute("UPDATE org_calls SET last_ping=%s WHERE ticket=%s", (self.team.now, visit.ticket))
            self.assertTrue(org_voice_access.permitted(db, visit.actor, self.team.service.config.deployment,
                                                       meeting=True))
        self.assertNotIn("actions",self.page()["items"][0])
        self.team.now += 40
        self.assertFalse(self.owner(action="changes")["items"])
        self.team.now += 1
        self.assertTrue(self.owner(action="changes")["items"])
        self.assertEqual(self.page()["items"][0]["state"], "connecting")

    def test_deep_visit_change_triggers_follow_and_rechecks_actions(self):
        self.fill(70)
        visit = self.voice.account()
        with self.team.db() as db:
            db.execute("UPDATE org_members SET name='Zara Vale' WHERE id=%s", (visit.actor,))
            org_attendance._register(db,visit,self.team.now,self.team.service.config.deployment)
            offered=org_attendance.view(db,visit.actor,self.team.now)
            self.assertTrue(org_attendance.request(db,visit.actor,self.team.now,offered["reference"],"join")["accepted"])
            org_attendance.claim(db,visit,self.team.now)
        self.voice.consent(True)
        self.owner(action="preferences", **self.app, subscribed=True)
        cursor = self.page()["next"]
        page = self.page(cursor=cursor)
        while page.get("next"):
            cursor = page["next"]
            page = self.page(cursor=cursor)
        worker = page["items"][-1]
        self.assertEqual(worker["member"], visit.actor)
        self.assertEqual(self.owner(action="changes")["items"], [])
        self.voice.consent(False)
        change, = self.owner(action="changes")["items"]
        now = self.page(cursor=cursor)["items"][-1]
        self.assertNotEqual(now["reference"], worker["reference"])
        self.assertNotIn("actions",now)
        self.assertEqual(now["state"], "staying out")
        self.assertEqual(self.page(member=visit.actor)["items"], [now])
        self.assertNotIn("attend",self.tools)
        self.assertNotIn("attend",{t["name"] for t in self.owner(action="tools",**self.app)["items"]})
        self.owner(action="acknowledge", **self.app, stamp=change["stamp"])
        self.assertEqual(self.owner(action="changes")["items"], [])
        signed = agent_apps.Client(self.team.agent, self.team.exchange)
        app, = signed.catalog()["items"]
        with self.assertRaises(ValueError):
            signed.call(app, self.tools["attendance"], {"cursor": cursor}, request_id=uuid4().hex)

    def test_large_seek_and_follow_do_not_expand_the_roster(self):
        members = self.fill(4096)
        with self.team.db() as db:
            ctx = fixture.owner(self.team.service, db, self.team.now)
            read = fixture.tools(ctx)["attendance"].handler
            for args in ({}, {"cursor": members[-18][1]}, {"member": members[-1][1]}):
                steps = []
                with measured(db,work=steps):
                    page = read(ctx, args).data
                self.assertLess(sum(steps), 800)
                self.assertEqual(len(page["items"]), 1 if "member" in args else 16)
            with patch.object(org_attendance, "view", side_effect=AssertionError("Expanded every visit")), \
                    patch.object(org_voice_access, "_grant", side_effect=AssertionError("Expanded every grant")):
                queries = []
                with measured(db,sql=queries):
                    before = app_meet.changes(ctx)
                self.assertLessEqual(len(queries), 3)
                db.execute("UPDATE org_attendance SET checked=checked+1")
                self.assertEqual(before, app_meet.changes(ctx))
                db.execute("UPDATE org_attendance SET expires=expires-1 WHERE actor=%s", (members[-1][0],))
                self.assertNotEqual(before, app_meet.changes(ctx))
