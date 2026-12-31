"""Current owner attendance Follow uses signed Meet consent, not unrelated voice."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
import os

from studio import agent_apps, agent_arrival, app_meet, cloud_apps, cloud_meet, cloud_operator_live, cloud_voice
from studio import org_apps, org_attendance, org_voice_access
from studio.app_native import Context
from tests.native_signed_checks import measured
from tests.independent_fixtures import current as current_roles
from tests.meet_fixtures import event
from tests.peer_workspace import peer_workspace


class ConsentFollow(TestCase):
    def exercise(self, *, blocked=False, invalidation="", scale=False):
        with peer_workspace() as w:
            service = w.service
            agent, actor = w.agents[0], w.members[0]
            self.enterContext(patch("time.time", side_effect=lambda: w.now))
            self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1", STUDIO_LIVE_OPERATOR="synthetic"))
            route = self.enterContext(patch.object(cloud_operator_live, "route", return_value="synthetic-paired"))
            self.enterContext(patch.object(cloud_operator_live, "operator", return_value=agent_arrival.public_key(agent)))
            service.vault = SimpleNamespace(metadata=lambda: dict(configured=True, revision=1),
                read=Mock(side_effect=AssertionError("No hosted provider")))

            def consent(enabled, **kw):
                return agent_arrival.voice(agent, w.transport, enabled=enabled, **kw)

            self.assertTrue(consent(True)["enabled"])
            invite = event(actor, w.now)
            with w.db(write=True) as db:
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""", (actor, actor, invite.address, w.now))
            if blocked:
                # A preceding participant's departure remains unconfirmed.
                # Renewed consent must not restore entry until that changes.
                prior = invite
                from tests.meet_fixtures import choose_join
                choose_join(service,prior)
                cloud_voice.reserve(service, actor, prior.ticket, room=prior.room, expiry=prior.end, invitation=prior)
                cloud_meet._name(service, prior)
                cloud_meet._bot(service, prior.ticket, "local_fixture_bot")
                cloud_voice.end(service, prior.ticket, failed=True, departed=False)
                with w.db(write=True) as db:
                    org_attendance.sync(db, {actor: replace(prior, end=w.now+60)}, w.now)
                w.now += 63
                invite = replace(prior, room="replacement", start=w.now-3)
            with w.db(write=True) as db:
                current = org_attendance.sync(db, {actor: invite}, w.now)
                self.assertNotIn(actor,current)
            user = SimpleNamespace(role="owner", expires_at=w.now+3600)
            service.identity = SimpleNamespace(validate=lambda token, **kw: user)
            service.apps = org_apps.Hub(owner="owner@example.org", native=(app_meet.APP,))

            def owner(**data):
                return cloud_apps.portal(service, "offline-owner", user, data)

            profile, = owner(action="catalog")["items"]
            app = dict(app=profile["id"], revision=profile["revision"])
            tool = next(r for r in owner(action="tools", **app)["items"] if r["name"] == "attendance")

            def page():
                return owner(action="call", **app, tool="attendance", version=tool["version"],
                             arguments=dict(member=actor), request_id=uuid4().hex)["item"]["data"]["items"]

            def changes():
                with patch.object(org_attendance, "view", side_effect=AssertionError("Expanded every visit")), \
                     patch.object(org_voice_access, "_grant", side_effect=AssertionError("Expanded every grant")):
                    return owner(action="changes")["items"]

            def state():
                with w.db() as db:
                    return tuple(db.execute("SELECT state,revision,checked,expires FROM org_attendance WHERE ticket=%s",
                                            (invite.ticket,)).fetchone())

            def acknowledge():
                update, = changes()
                owner(action="acknowledge", **app, stamp=update["stamp"])
                self.assertEqual(changes(), [])

            def own_actions():
                with w.db() as db:
                    view=org_voice_access.meet_view(db,actor,w.now,service.config.deployment,own=True)
                    return view["actions"] if view else []
            before, = page()
            self.assertNotIn("actions",before)
            self.assertEqual(own_actions(),["leave"] if blocked else ["leave","join"])
            owner(action="preferences", **app, subscribed=True)
            self.assertEqual(changes(), [])
            if scale:
                def measure():
                    with w.db() as db:
                        self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
                        ctx = Context(db, w.now, "owner", service=service, deployment=service.config.deployment)
                        ticks = []
                        with measured(db,work=ticks):
                            stamp = app_meet._attendance_stamp(ctx)
                        return stamp, sum(ticks)
                old_grant = consent(None)
                stamp, small = measure()
                with w.db(write=True) as db:
                    db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                        personality,interests,active,created_at,retired_at)
                        VALUES(%s,'coordinator','studio','staff',%s,'Former role','Global','','',0,1,2)""",
                        ((f"retired-position-{i}", f"Former member {i}") for i in range(12000)))
                    db.execute("""INSERT INTO org_peer_positions SELECT id,1 FROM org_members
                        WHERE id LIKE 'retired-position-%'""")
                current_stamp, large = measure()
                print("MEET_CONSENT_POSITION_WORK", "native", small, large)
                self.assertEqual(current_stamp, stamp)
                self.assertEqual(consent(None), old_grant)
                self.assertEqual(page(), [before])
                self.assertEqual(changes(), [])
                self.assertLessEqual(large, small+30)
                return
            if invalidation:
                initial = state()
                if invalidation == "role":
                    chart = w.founder.work.placements()
                    roles = current_roles(chart["packet"])
                    roles[w.names[0]].update(role="Release compatibility")
                    self.assertEqual(w.founder.work.place(chart, dict(placements=list(roles.values())),
                                                        operation="new-role")["changed"], 1)
                else:
                    route.return_value = "different-synthetic-paired"
                self.assertEqual(page(), [before])
                self.assertNotIn("join",own_actions())
                self.assertEqual(state(), initial)
                # Owner has only observation, so grant-only changes that
                # leave visible data identical do not change its subscription.
                self.assertEqual(changes(),[])
                if invalidation == "role":
                    # Returning to the former label is not renewed consent.
                    chart = w.founder.work.placements()
                    roles = current_roles(chart["packet"])
                    roles[w.names[0]].update(role="Build verification")
                    self.assertEqual(w.founder.work.place(chart, dict(placements=list(roles.values())),
                                                        operation="restore-role-label")["changed"], 1)
                    self.assertEqual(page(), [before])
                    self.assertNotIn("join",own_actions())
                    self.assertEqual(changes(), [])
                else:
                    route.return_value = "synthetic-paired"
                    self.assertEqual(page(), [before])
                    self.assertEqual(own_actions(),["leave","join"])
                    self.assertEqual(changes(),[])
                service.vault.read.assert_not_called()
                service.swarm.org_api_request.assert_not_called()
                return
            # The owner projection is status only. Inspect the actual signed
            # actor catalog too, not just its local domain action projection.
            client=agent_apps.Client(agent,w.transport)
            native,=client.catalog()["items"]
            def signed_tools():
                return {tool["name"]:tool for tool in client.tools(native)["items"]}
            self.assertIn("attend",signed_tools())
            self.assertFalse(consent(False)["enabled"])
            self.assertNotIn("attend",signed_tools())
            paused, = page()
            # Revoking consent does not fabricate a voluntary stay-out.
            # The unanswered current offer still has no entry authority.
            offered = "prior departure unconfirmed" if blocked else "offered"
            self.assertEqual(paused["state"],offered)
            self.assertNotIn("actions",paused)
            self.assertEqual(own_actions(),["leave"])
            acknowledge()
            old = state()
            # Another current signed member without a visit is not a witness.
            self.assertTrue(agent_arrival.voice(w.agents[1], w.transport, enabled=True, approver=agent)["enabled"])
            self.assertEqual(changes(), [])
            self.assertEqual(page(), [paused])
            # Strictly private voice is not Meet consent.
            self.assertTrue(consent(True, worker=True, meet=False)["enabled"])
            self.assertNotIn("attend",signed_tools())
            self.assertEqual((page(), state()), ([paused], old))
            self.assertEqual(changes(), [])
            self.assertFalse(consent(False)["enabled"])
            self.assertNotIn("attend",signed_tools())
            paused, = page()
            self.assertEqual(paused["state"],offered)
            self.assertNotIn("actions",paused)
            self.assertEqual(own_actions(),["leave"])
            acknowledge()
            old = state()
            self.assertTrue(consent(True)["enabled"])
            self.assertIn("attend",signed_tools())
            self.assertEqual(state(), old)
            if blocked:
                self.assertEqual(page(), [paused])
                self.assertEqual(changes(), [])
                with w.db(write=True) as db:
                    org_attendance.cleared(db, prior.ticket, w.now)
            allowed = dict(paused, state="offered")
            self.assertEqual(page(), [allowed])
            self.assertEqual(own_actions(),["leave","join"])
            current=client.call(native,signed_tools()["my_visit"],{},request_id=uuid4().hex)
            self.assertEqual(current["data"]["meet"]["reference"],allowed["reference"])
            self.assertEqual({a["arguments"]["intent"] for a in current["actions"]},{"leave","join"})
            self.assertEqual(state(), old)
            if blocked:
                acknowledge()  # The actual unresolved departure disappeared.
            else:
                self.assertEqual(changes(),[])  # Owner status did not change.
            w.now += 1
            with w.db(write=True) as db:
                self.assertFalse(org_attendance.sync(db, {actor: invite}, w.now))
                self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE actor=%s AND status IN ('opening','live')",
                                            (actor,)).fetchone())
            self.assertEqual(page(), [allowed])
            self.assertEqual(changes(), [])
            service.vault.read.assert_not_called()
            service.swarm.org_api_request.assert_not_called()

    def test_current_consent_follow(self):
        self.exercise()


    def test_prior_departure(self):
        self.exercise(blocked=True)


    def test_role_invalidation(self):
        self.exercise(invalidation="role")


    def test_route_invalidation(self):
        self.exercise(invalidation="route")


    def test_retired_positions(self):
        self.exercise(scale=True)
