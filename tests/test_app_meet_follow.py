"""Follow a current replacement visit through a prior departure receipt."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
import os

from studio import agent_arrival, app_meet, cloud_apps, cloud_meet, cloud_operator_live, cloud_voice
from studio import org_apps, org_attendance, org_voice_access
from tests.meet_fixtures import event
from tests.peer_workspace import peer_workspace


class DepartureFollow(TestCase):
    def exercise(self):
        with peer_workspace() as w:
            service = w.service
            agent, actor = w.agents[0], w.members[0]
            self.enterContext(patch("time.time", side_effect=lambda: w.now))
            self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1", STUDIO_LIVE_OPERATOR="synthetic"))
            self.enterContext(patch.object(cloud_operator_live, "route", return_value="synthetic-paired"))
            self.enterContext(patch.object(cloud_operator_live, "operator", return_value=agent_arrival.public_key(agent)))
            service.vault = SimpleNamespace(metadata=lambda: dict(configured=True, revision=1),
                read=Mock(side_effect=AssertionError("No hosted provider")))
            self.assertTrue(agent_arrival.voice(agent, w.transport, enabled=True)["enabled"])
            invite = event(actor, w.now)
            with w.db(write=True) as db:
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""", (actor, actor, invite.address, w.now))

            def unresolved(visit):
                # A named participant was admitted, but its departure was not
                # confirmed before the Calendar authorization ended.
                from tests.meet_fixtures import choose_join
                choose_join(service,visit)
                cloud_voice.reserve(service, actor, visit.ticket, room=visit.room, expiry=visit.end, invitation=visit)
                cloud_meet._name(service, visit)
                cloud_meet._bot(service, visit.ticket, "local_fixture_bot")
                cloud_voice.end(service, visit.ticket, failed=True, departed=False)
                with w.db(write=True) as db:
                    org_attendance.sync(db, {actor: replace(visit, end=w.now+60)}, w.now)
                w.now += 63

            unrelated = replace(invite, room="unrelated-prior", link="https://meet.google.com/qrs-tuvw-xyz")
            unresolved(unrelated)
            old = event(actor, w.now)
            unresolved(old)
            current = replace(old, room="replacement", start=w.now-3)
            with w.db(write=True) as db:
                self.assertNotIn(actor, org_attendance.sync(db, {actor: current}, w.now))
            user = SimpleNamespace(role="owner", expires_at=w.now+3600)
            service.identity = SimpleNamespace(validate=lambda token, **kw: user)
            service.apps = org_apps.Hub(owner="owner@example.org", native=(app_meet.APP,))

            def owner(**data):
                return cloud_apps.portal(service, "offline-owner", user, data)

            profile, = owner(action="catalog")["items"]
            app = dict(app=profile["id"], revision=profile["revision"])
            tool = next(r for r in owner(action="tools", **app)["items"] if r["name"]=="attendance")

            def page():
                return owner(action="call", **app, tool="attendance", version=tool["version"],
                             arguments=dict(member=actor), request_id=uuid4().hex)["item"]["data"]["items"]

            def changes():
                with patch.object(org_attendance, "view", side_effect=AssertionError("Expanded every visit")), \
                     patch.object(org_voice_access, "_grant", side_effect=AssertionError("Expanded every grant")):
                    return owner(action="changes")["items"]

            before, = page()
            self.assertEqual(before["state"],"prior departure unconfirmed")
            self.assertNotIn("actions",before)
            with w.db() as db:
                self.assertEqual(org_voice_access.meet_view(db,actor,w.now,service.config.deployment,own=True)["actions"],["leave"])
            owner(action="preferences", **app, subscribed=True)
            self.assertEqual(changes(), [])
            with w.db(write=True) as db:
                org_attendance.cleared(db, unrelated.ticket, w.now)
            self.assertEqual(changes(), [])
            self.assertEqual(page(), [before])
            with w.db(write=True) as db:
                prior = dict(db.execute("SELECT * FROM org_attendance WHERE ticket=%s", (current.ticket,)).fetchone())
                old_row = db.execute("SELECT expires,bot FROM org_attendance WHERE ticket=%s", (old.ticket,)).fetchone()
                self.assertLess(old_row["expires"], w.now)
                self.assertTrue(old_row["bot"])
                org_attendance.cleared(db, old.ticket, w.now)
                self.assertEqual(dict(db.execute("SELECT * FROM org_attendance WHERE ticket=%s", (current.ticket,)).fetchone()), prior)
            after, = page()
            self.assertEqual(after["reference"], before["reference"])
            self.assertEqual(after["state"],"offered")
            self.assertNotIn("actions",after)
            with w.db() as db:
                self.assertEqual(org_voice_access.meet_view(db,actor,w.now,service.config.deployment,own=True)["actions"],["leave","join"])
            update, = changes()
            owner(action="acknowledge", **app, stamp=update["stamp"])
            self.assertEqual(changes(), [])
            w.now += 1
            with w.db(write=True) as db:
                org_attendance.sync(db, {actor: current}, w.now)
            self.assertEqual(page(), [after])
            self.assertEqual(changes(), [])
            w.now += org_attendance.FRESH
            self.assertEqual(page(), [])
            self.assertEqual(len(changes()), 1)
            service.vault.read.assert_not_called()
            service.swarm.org_api_request.assert_not_called()

    def test_current_departure_follow(self):
        self.exercise()
