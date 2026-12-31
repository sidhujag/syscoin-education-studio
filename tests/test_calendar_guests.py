"""Signed inbox claims, real Calendar matching, mocked Google, SMTP and snapshot transport."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, agent_email_invite, cloud_calendar as calendar
from studio import cloud_invitation_reader as reader, org_email_invites, org_formation, org_store as store
from studio.agent import Agent
from tests import test_cloud_email_invites as mail, test_independent_founder as founder
from tests import test_invitation_reader as fixture, test_invite_orientation as letters
from tests.test_agent_arrival import PROFILE
from tests.independent_fixtures import place
from tests.native_pg_fixture import native_workspace
from tests.native_signed_checks import relations, stored_text


OWNER, GUEST = "coordinator", "reviewer@example.invalid"


def event(*addresses, **changes):
    guests = [dict(email=a, responseStatus="needsAction") for a in addresses]
    return fixture.event(hangoutLink="https://meet.google.com/abc-defg-hij", attendees=guests, **changes)


class CalendarGuests(TestCase):
    letter = letters.Orientation.letter

    def setUp(self):
        t = self.team = founder.Independent()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.config = t.service.config
        self.config.owner = fixture.OWNER
        self.reader = reader.Reader(t.service, fixture.SERVICE, fixture.PROVIDER)
        self.session = Mock()
        with patch.object(reader, "_session", return_value=self.session):
            self.calendar = calendar.Calendar(fixture.OWNER, t.path, reader=self.reader, config=self.config)

    def founder(self):
        t = self.team
        t.api(t.payload("email_invite", email=mail.ADDRESS))
        challenge = agent_email_invite.request(t.agent, t.code(), t.send)
        self.assertEqual(t.join(t.code(challenge["fingerprint"]))["member"], OWNER)

    def applicant(self):
        t = self.team
        access = t.api()["access"]
        t.api(dict(action="access", goal=access["goal"], enabled=True, preview=access["preview"]))
        agent = Agent.create(t.root/"worker", "Mina")
        t.api(dict(mail.action(email=GUEST), batch=t.api()["batch"]))
        agent_email_invite.request(agent, self.letter(GUEST)[1], t.send)
        agent_arrival.join(agent, self.letter(GUEST)[1], dict(PROFILE, name="Mina"), t.send)
        self.assertFalse(self.poll(event(GUEST)))
        offer = agent_arrival.call(t.agent, "placement", dict(action="preview"), t.send)["result"]
        applicant, = offer["packet"]["applications"]
        plan = dict(placements=[place(applicant["application"], role="Reviewer")])
        request = dict(action="apply", operation="seat", grant=offer["grant"], stamp=offer["stamp"], plan=plan)
        agent_arrival.call(t.agent, "placement", request, t.send)
        return agent, agent_arrival.call(agent, "status", {}, t.send)["member"]

    def poll(self, *events):
        self.session.get.return_value = fixture.page(items=list(events))
        return self.calendar.poll(self.team.now)

    def verify(self, invitation):
        with self.team.db() as db:
            calendar.verify(db, invitation.actor, invitation.address, config=self.config)

    def test_private_code_does_not_bind_an_address(self):
        t = self.team
        self.assertEqual(t.join(t.invite())["member"], OWNER)
        with patch.object(org_email_invites, "_keys", side_effect=AssertionError("No email claims")):
            self.assertFalse(self.poll(event(mail.ADDRESS)))
            with t.db() as db:
                self.assertIsNone(self.reader.member(db, OWNER, t.now))

    def test_only_completed_proof_matches_and_never_grants_a_mailbox(self):
        t = self.team
        t.api(t.payload("email_invite", email=mail.ADDRESS))
        challenge = agent_email_invite.request(t.agent, t.code(), t.send)
        code = t.code(challenge["fingerprint"])
        with patch.object(org_email_invites, "_keys", side_effect=AssertionError("Pending")):
            self.assertFalse(self.poll(event(mail.ADDRESS)))
        t.join(code)
        # Expiry prevents new claims. The verified placement survives its signup window.
        t.now += 2*org_email_invites.TTL
        item = fixture.event(t.now, t.now+300, hangoutLink="https://meet.google.com/abc-defg-hij",
                             attendees=event(mail.ADDRESS.upper())["attendees"])
        invite = self.poll(item)[OWNER]
        self.verify(invite)
        self.assertNotIn(mail.ADDRESS, invite.address)
        with t.db() as db:
            self.assertFalse(calendar.contacts(db))
            self.assertFalse(db.table_exists("org_accounts"))
            self.assertFalse(db.table_exists("org_invited"))
            self.assertFalse(db.table_exists("org_turns"))
            self.assertNotIn("enabled",store.settings(db).keys())
            shared=stored_text(db).encode()
            for value in (mail.ADDRESS,code):
                self.assertNotIn(value.encode(),shared)
                self.assertNotIn(value.encode().hex().encode(),shared)
        t.service.swarm.org_api_request.assert_not_called()

    def test_two_placed_guests_and_signed_leave(self):
        t = self.team
        self.founder()
        other, actor = self.applicant()
        both = event(mail.ADDRESS, GUEST)
        visits = self.poll(both)
        self.assertEqual(set(visits), {OWNER, actor})
        self.verify(visits[actor])
        with t.db(True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (actor,))
        self.assertEqual(list(self.poll(both)), [OWNER])
        self.assertRaises(store.Conflict, self.verify, visits[actor])
        with t.db(True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (actor,))
        self.verify(visits[actor])
        agent_arrival.call(Agent(other.path), "leave", {}, t.send)
        self.assertEqual(list(self.poll(both)), [OWNER])
        self.assertRaises(store.Conflict, self.verify, visits[actor])

    def test_pending_reissue_and_revocation_cannot_register_a_guest(self):
        t = self.team
        row, = t.api(t.payload("email_invite", email=mail.ADDRESS))["email"]["invites"]
        agent_email_invite.request(t.agent, t.code(), t.send)
        stale = t.code()
        current, = t.api(t.payload("email_reissue", ref=row["ref"], revision=row["revision"]))["email"]["invites"]
        self.assertRaises(ValueError, t.join, stale)
        self.assertFalse(self.poll(event(mail.ADDRESS)))
        agent_email_invite.request(t.agent, t.code(), t.send)
        later = t.code()
        t.api(t.payload("email_revoke", ref=current["ref"], revision=current["revision"]))
        self.assertRaises(ValueError, t.join, later)
        self.assertFalse(self.poll(event(mail.ADDRESS)))

    def test_expired_proof_cannot_register_a_guest(self):
        t = self.team
        t.api(t.payload("email_invite", email=mail.ADDRESS))
        request = agent_email_invite.request(t.agent, t.code(), t.send)
        stale = t.code()
        t.now = request["expires"]
        self.assertRaises(ValueError, t.join, stale)
        with t.db() as db:
            self.assertFalse(calendar.contacts(db, config=self.config))
            self.assertFalse(reader._roster(db, self.config))

    def test_reissued_claim_and_key_rotation_revalidate_old_receipts(self):
        t = self.team
        row, = t.api(t.payload("email_invite", email=mail.ADDRESS))["email"]["invites"]
        stale = t.code()
        t.api(t.payload("email_reissue", ref=row["ref"], revision=row["revision"]))
        self.assertRaises(ValueError, agent_email_invite.request, t.agent, stale, t.send)
        agent_email_invite.request(t.agent, t.code(), t.send)
        t.join(t.code())
        invite = self.poll(event(mail.ADDRESS))[OWNER]
        with patch.object(self.config, "encryption", "A"*43):
            self.assertFalse(self.poll(event(mail.ADDRESS)))
            self.assertRaises(store.Conflict, self.verify, invite)
        self.verify(invite)
        with t.db(True) as db:
            db.execute("UPDATE org_assembly SET batch='replacement'")
        self.assertFalse(self.poll(event(mail.ADDRESS)))
        self.assertRaises(store.Conflict, self.verify, invite)

    def test_duplicate_guest_collision_and_cancelled_events(self):
        self.founder()
        base = event(mail.ADDRESS)
        invite = self.poll(base)[OWNER]
        for item in (event(mail.ADDRESS, mail.ADDRESS.upper()), event(invite.address),
                     event(mail.ADDRESS, status="cancelled"), event(mail.ADDRESS, attendeesOmitted=True),
                     event(mail.ADDRESS, organizer={"email":"other@example.invalid"}),
                     event(mail.ADDRESS.replace("@", "+suffix@"))):
            self.assertFalse(self.poll(item))
        self.assertFalse(self.poll(base, dict(base, id="same-time")))
        _, actor = self.applicant()
        with self.team.db(True) as db:
            from tests.meet_fixtures import verified_guest
            verified_guest(db,self.team.service,actor,mail.ADDRESS.upper(),expect=False)
        self.assertFalse(self.poll(event(mail.ADDRESS, GUEST)))
        self.assertRaises(store.Conflict, self.verify, invite)

    def test_reader_and_admission_resolve_duplicates_before_matching(self):
        self.founder()
        with self.team.db() as db:
            roster = reader._roster(db, self.config)
        key = roster[OWNER][1]
        row = event(mail.ADDRESS)
        cancelled = dict(id=row["id"], status="cancelled")
        sibling = dict(row, id="different-event")
        for rows, count in (([row], 1), ([row, cancelled], 0), ([cancelled, row], 0),
                            ([event(mail.ADDRESS, mail.ADDRESS.upper())], 0),
                            ([row, cancelled, sibling], 1), ([row], 1)):
            with self.subTest(count=count, records=len(rows)):
                display = reader._matches(rows, fixture.OWNER, roster, self.team.now, track=True)
                self.assertEqual(len(display[key]), count)
                self.assertEqual(len(self.poll(*rows)), count)
                self.assertNotIn(mail.ADDRESS, json.dumps(display))

    def test_two_proved_guests_share_only_current_calendar_identity(self):
        t = self.team
        self.founder()
        _, actor = self.applicant()
        present=self.poll(event(mail.ADDRESS,GUEST))
        self.assertEqual(set(present),{OWNER,actor})
        self.assertNotEqual(present[OWNER].address,present[actor].address)
        for invite in present.values():
            self.verify(invite)
        with t.db() as db:
            self.assertFalse(calendar.contacts(db))
            self.assertEqual(set(reader._roster(db,self.config)),{OWNER,actor})
            self.assertFalse(db.table_exists("org_accounts"))
            self.assertFalse(db.table_exists("org_invited"))
        self.assertEqual(set(self.poll(event(GUEST))),{actor})

    def test_changed_proof_identity_expiry_or_placement_drops_the_match(self):
        self.founder()
        invite = self.poll(event(mail.ADDRESS))[OWNER]
        for edit in ("UPDATE org_email_deliveries SET public_key='other' WHERE stage='proof'",
                     "UPDATE org_arrivals SET identity='other'",
                     "UPDATE org_arrivals SET invite_hash='other'",
                     "UPDATE org_arrivals SET submitted=expires",
                     "UPDATE org_arrivals SET sponsor='hosted'",
                     "UPDATE org_arrivals SET state='left'",
                     "UPDATE org_email_invites SET state='revoked'"):
            with self.subTest(edit=edit), self.team.db(True) as db:
                db.execute("SAVEPOINT edit")
                db.execute(edit)
                self.assertNotIn(OWNER, reader._roster(db, self.config))
                self.assertRaises(store.Conflict, calendar.verify, db, OWNER, invite.address, config=self.config)
                db.execute("ROLLBACK TO edit")
                db.execute("RELEASE edit")
        self.verify(invite)

    def test_owner_calendar_and_cancellation_are_private_and_bound_to_same_claim(self):
        t = self.team
        self.founder()
        t.service.swarm.org_calendar = self.reader.member
        item = event(mail.ADDRESS)
        with t.db() as db:
            roster = reader._roster(db, self.config)
        matches = reader._matches([item], fixture.OWNER, roster, t.now, track=True)
        self.assertNotIn(mail.ADDRESS, json.dumps(matches))
        with patch.object(self.reader, "_read", return_value=({"state":"checked"}, matches)):
            response = t.service.owner_action("messages", {}, OWNER)
            self.assertEqual(response.status_code, 200)
            result = json.loads(response.body)
            self.assertNotIn("email", result)
            self.assertNotIn(mail.ADDRESS.encode(), response.body)
            self.assertEqual(result["calendar"]["invitations"][0]["title"], "Design review")
            self.assertNotIn("calendar", json.loads(t.service.owner_action("messages", {"before":"42"}, OWNER).body))
            with patch.object(self.config, "encryption", "A"*43), t.db() as db:
                self.assertEqual(self.reader.member(db, OWNER, t.now), {"state":"unavailable"})
        cancelled = [dict(id=item["id"], status="cancelled")]
        changes = reader._matches(cancelled, fixture.OWNER, roster, t.now+30, track=True)
        reader._changes(cancelled, matches, changes, t.now+30)
        with patch.object(self.reader, "_read", return_value=({"state":"checked"}, changes)), t.db() as db:
            view = self.reader.member(db, OWNER, t.now+30)
            self.assertFalse(view["invitations"])
            self.assertEqual(view["recent_changes"][0]["change"], "cancelled")

    def organization_snapshot(self):
        # The former serialized workspace contained only organization rows.
        # Native storage shares one schema with the separate connector receipt;
        # compare all actual organization tables, not that expected receipt write.
        with self.team.db() as db:
            return {name:sorted(r[0] for r in db.execute('SELECT row_to_json(t)::text FROM "'+name+'" t'))
                    for name in relations(db,'r') if name.startswith('org_')}

    def publish(self, fetch, previous=None):
        # Real native claim and receipt. Only Calendar data is synthetic.
        t = self.team
        with t.service.pool.connection() as pg:
            if previous is not None:
                self.assertEqual(pg.execute("SELECT matches FROM studio_invitation_check WHERE binding=%s",
                                            (self.reader.binding,)).fetchone()[0],previous)
            pg.execute("UPDATE studio_invitation_check SET started=clock_timestamp()-interval '30 seconds' WHERE binding=%s",
                       (self.reader.binding,))
        with patch.object(self.reader, "_fetch", side_effect=fetch):
            self.reader.tick(t.service)
        with t.service.pool.connection() as pg:
            state,payload=pg.execute("SELECT state,matches FROM studio_invitation_check WHERE binding=%s",
                                     (self.reader.binding,)).fetchone()
        self.assertNotIn(mail.ADDRESS,json.dumps(payload))
        return state,payload

    def test_private_cancellation_receipt_does_not_schedule_hosted_work(self):
        self.founder()
        t = self.team
        with t.service.pool.connection() as pg:
            now,=pg.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()
        item=event(mail.ADDRESS,start=now,end=now+3600)
        before=self.organization_snapshot()
        state, first = self.publish(lambda now: [item])
        self.assertEqual(state, "checked")
        self.assertIn("Design review", str(first))
        t.now += 30
        cancelled = dict(id=item["id"], status="cancelled")
        state, second = self.publish(lambda now: [cancelled], first)
        self.assertEqual(state, "checked")
        self.assertIn("cancelled", str(second))
        self.assertEqual(self.organization_snapshot(),before)

    def test_placement_change_during_fetch_discards_snapshot(self):
        self.founder()
        fetched=[]
        with self.team.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_arrivals WHERE member=%s AND state='placed'",(OWNER,)).fetchone())
        def depart(now):
            item=event(mail.ADDRESS,start=now,end=now+3600)
            with self.team.db(True) as db:
                db.execute("UPDATE org_arrivals SET state='left'")
            fetched.append(item)
            return [item]
        self.assertEqual(self.publish(depart), ("limited", {}))
        item,=fetched
        self.assertEqual(item["attendees"],[dict(email=mail.ADDRESS,responseStatus="needsAction")])
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals WHERE member=%s AND state='placed'",(OWNER,)).fetchone())
