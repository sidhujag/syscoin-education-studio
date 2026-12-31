"""A private first coordinator, independent of a hosted key, worker or formation turn."""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from studio import (agent_arrival, agent_email_invite, cloud_assembly as assembly, cloud_view,
                    org_arrival_mail, org_arrivals, org_founder, org_store as store,
                    organization, pg_workspace)
from studio.agent import Agent
from tests import test_cloud_email_invites as relay
from tests.native_pg_fixture import native_workspace
from tests.native_signed_checks import unvalidated_fks, reopen
from tests.test_agent_arrival import PROFILE
from tests.independent_fixtures import place


class Independent(TestCase):
    # Reuse the synthetic owner sign-in, SMTP relay and in-process portal and agent transports.
    db, api, code, tick = relay.Email.db, relay.Email.api, relay.Email.code, relay.Email.tick

    def setUp(self):
        relay.Email.setUp(self,claim=False)
        self.service.vault.metadata = lambda: dict(revision=0, configured=False)
        self.service.swarm.model_provider = "api"
        self.service.swarm.org_api_request = Mock(side_effect=AssertionError("No model"))
        self.service.swarm.org_api_model = "test-hosted"

    def send(self, packet):
        response = self.agent_http.post(relay.AGENT, json=packet)
        self.assertNotIn("join1_", response.text)
        self.assertNotIn(relay.ADDRESS, response.text)
        if response.status_code in (403, 409):
            raise ValueError("Not accepted")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def payload(self, action="invite", team=None, **extra):
        team = team or self.api()
        data = dict(action=action, batch=team["batch"], founder=True,
                    founder_revision=team["founder_revision"], **extra)
        if action.startswith("email_"):
            data["request_id"] = uuid4().hex
        return data

    def owner(self, action, **kwargs):
        with self.db() as db:
            version = store.settings(db)["version"]
        return organization.act(self.service.swarm, dict(action=action, request_id=uuid4().hex,
                                                         version=version, **kwargs), now=self.now)

    def invite(self):
        return self.api(self.payload())["invitation"]

    def join(self, code):
        return agent_arrival.join(self.agent, code, PROFILE, self.send)

    def test_before_claim_no_hosted_fallback_or_prior_mail(self):
        info = self.api()
        self.assertTrue(info["independent"] and info["founder_pending"] and info["invite"])
        self.assertEqual((info["hosted"],info["placed"],info["cap"],info["founder_manual_expires"]),(0,0,0,0))
        self.assertFalse(info["access"]["enabled"] or info["access"]["can_change"])
        view = cloud_view.snapshot(self.service.swarm, self.now, owner=True)
        self.assertEqual([p["id"] for p in view["members"] if p["independent"]], ["coordinator"])
        self.assertNotIn("enabled",view)
        self.assertNotIn("usage",view)
        self.api(dict(action="access", enabled=True, goal="Share this", preview=""), expected=409)
        self.api(dict(action="form", preview=""), expected=409)
        self.api(dict(action="invite", batch=info["batch"]), expected=409)
        for direct in (False, True):
            with self.assertRaises(store.Conflict):
                self.owner("message", member_id="coordinator", body="Do not pass this on.", direct=direct)
        with self.assertRaises(ValueError):
            self.owner("start", budget=10)
        with self.db() as db:
            self.assertTrue(org_founder.independent(db) and org_founder.pending(db))
            self.assertEqual(org_arrival_mail.external(db), {"coordinator"})
            self.assertFalse(db.table_exists("org_turns"))
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind!='control'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())
        self.smtp.assert_not_called()
        self.service.swarm.org_api_request.assert_not_called()

    def test_session_revoked_before_founder_and_shared_work_commit(self):
        before=self.api()
        invitation=self.payload(team=before)
        self.service.identity.validate.side_effect=[self.user,self.user,self.user,None]
        self.api(invitation,expected=428)
        self.service.identity.validate.side_effect=None
        self.assertEqual(self.api(),before)
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())
        self.join(self.api(invitation)["invitation"])

        before=self.api()
        access=dict(action="access",enabled=True,goal="Check builds",preview=before["access"]["preview"])
        self.service.identity.validate.side_effect=[self.user,self.user,self.user,None]
        self.api(access,expected=428)
        self.service.identity.validate.side_effect=None
        self.assertEqual(self.api()["access"],before["access"])
        self.assertTrue(self.api(access)["access"]["enabled"])

    def test_manual_operator_designation_and_ordinary_followup(self):
        before = self.api()
        manual = self.api(self.payload(team=before))
        first = manual["invitation"]
        self.assertEqual(manual["founder_manual_expires"], self.now + org_arrivals.TTL)
        self.assertNotIn("invitation", self.api())
        placed = self.join(first)
        self.assertEqual((placed["state"],placed["member"]), ("placed","coordinator"))
        self.assertEqual(self.join(first), placed)
        self.assertEqual(agent_arrival.call(Agent(self.agent.path),"status",{},self.send), placed)
        team = self.api()
        self.assertFalse(team["founder_pending"] or team["founder_manual_expires"])
        self.assertEqual((team["hosted"],team["placed"],team["pending"]), (0,1,0))
        self.api(self.payload(team=team), expected=409)
        with self.assertRaises(ValueError):
            self.owner("start", budget=10)
        with self.assertRaises(ValueError):
            self.owner("message",member_id="coordinator",body="Try paid fallback.",direct=True)
        inbox=agent_arrival.call(self.agent,"poll",{},self.send)["result"]
        self.assertTrue(inbox["enabled"])
        self.assertFalse(inbox["messages"])
        self.assertFalse(team["access"]["enabled"])
        before=self.owner("message",member_id="coordinator",body="Can we talk before opening work?")["event_id"]
        msg,=agent_arrival.call(self.agent,"poll",{},self.send)["result"]["messages"]
        self.assertEqual(msg["id"],before)
        self.assertTrue(msg["conversation_only"] and msg["can_reply"])
        with self.assertRaises(ValueError):
            agent_arrival.call(self.agent,"placement",dict(action="preview"),self.send)
        replied=agent_arrival.call(self.agent,"deliver",dict(event=before,source=msg["source"],body="Yes, we can discuss it."),self.send)["result"]
        self.assertGreater(replied["event"],before)
        self.assertFalse(self.api()["access"]["enabled"])
        self.api(dict(action="access", enabled=True, goal="Check builds", preview=self.api()["access"]["preview"]))
        self.owner("message", member_id="coordinator", body="Which builds passed?")
        result = agent_arrival.call(self.agent,"poll",{},self.send)["result"]
        self.assertEqual([m["body"] for m in result["messages"]], ["Which builds passed?"])
        second = self.api(dict(action="invite", batch=team["batch"]))["invitation"]
        other = Agent.create(self.root/"same-name", "Aster Venn")
        proposal = agent_arrival.join(other, second, dict(PROFILE,name="Aster Venn",role="Coordinator"), self.send)
        self.assertEqual((proposal["member"],proposal["state"]), ("","submitted"))
        self.assertEqual(self.api()["hosted"], 0)
        with self.db() as db:
            self.assertFalse(org_founder.pending(db))
            self.assertEqual(tuple(db.execute("SELECT member,sponsor,identity FROM org_arrivals WHERE state='placed'").fetchone()),
                             ("coordinator","",self.agent.identity))
        self.service.swarm.org_api_request.assert_not_called()

    def test_owner_succession_preserves_identity_and_retires_old_signer(self):
        from studio import org_roster, org_grants, org_peer_dialogue, org_chat, org_task_threads
        from tests.test_org_grants import payload, TARGETS, REPO
        self.join(self.invite())
        with self.assertRaises(ValueError):
            agent_arrival.call(self.agent,"leave",{},self.send)
        team = self.api()
        self.api(dict(action="access", enabled=True, goal="Review", preview=team["access"]["preview"]))
        self.owner("message", member_id="coordinator", body="Original private message")
        regular = self.api(dict(action="invite", batch=team["batch"]))["invitation"]
        report = Agent.create(self.root/"report", "Worker Fa")
        profile = dict(PROFILE, name="Worker Fa")
        self.assertEqual(agent_arrival.join(report, regular, profile, self.send)["state"], "submitted")
        offer = agent_arrival.call(self.agent,"placement",dict(action="preview"),self.send)["result"]
        entry, = offer["packet"]["applications"]
        plan = dict(action="apply", operation="place-report", grant=offer["grant"], stamp=offer["stamp"],
                    plan=dict(placements=[place(entry["application"],role="Developer")]))
        agent_arrival.call(self.agent,"placement",plan,self.send)
        member = agent_arrival.call(report,"status",{},self.send)["member"]
        with self.db(True) as db:
            grant = org_grants.manage(db,self.now,payload(actor="coordinator",team=True,
                       expires_at=self.now+5000),TARGETS)
            claim = org_grants.claim(db,self.now,"coordinator","draft_pr",REPO,"pending",evidence="prior")
            self.assertIsNotNone(claim)
            self.assertTrue(org_grants.current(db,self.now,claim))
            self.assertIsNotNone(org_grants.find(db,self.now,member,"draft_pr",REPO))
            old_pair=org_chat.pair("coordinator",member)
            old_event=store.event(db,self.now,"coordinator","handoff","Build check",
                                  "The first build passed.",peer=member)
            self.assertEqual(org_peer_dialogue.read(db,"coordinator",self.now,
                dict(action="conversations",thread=old_pair))["items"][0]["id"],old_event)
        def succession(action):
            t = self.api()
            return dict(action=action,batch=t["batch"],founder_revision=t["founder_revision"])
        payload = succession("succession_invite")
        first = self.api(payload)
        self.assertTrue(first["succession_pending"])
        self.assertFalse(first["access"]["enabled"] or first["access"]["can_change"])
        self.api(payload,expected=409)
        oldcode = first["invitation"]
        self.api(succession("succession_revoke"))
        new = Agent.create(self.root/"new-root", "New Founder")
        replacement = dict(PROFILE,name="New Founder",role="Coordinator")
        with self.assertRaises(ValueError):
            agent_arrival.join(new,oldcode,replacement,self.send)
        code = self.api(succession("succession_invite"))["invitation"]
        promoted = agent_arrival.join(new,code,replacement,self.send)
        self.assertEqual(promoted["state"],"placed")
        successor=promoted["member"]
        self.assertNotEqual(successor,"coordinator")
        self.assertEqual(agent_arrival.join(new,code,replacement,self.send),promoted)
        self.assertEqual(agent_arrival.call(self.agent,"status",{},self.send)["state"],"left")
        self.assertEqual(agent_arrival.call(self.agent,"leave",{},self.send)["state"],"left")
        with self.assertRaises(ValueError):
            agent_arrival.call(new,"leave",{},self.send)
        self.assertEqual(agent_arrival.call(report,"status",{},self.send)["member"],member)
        t=self.api()
        self.assertFalse(t.get("succession_pending",False))
        self.api(dict(action="access", enabled=True, goal="Review", preview=t["access"]["preview"]))
        with self.assertRaises(ValueError):
            agent_arrival.call(self.agent,"placement",dict(action="preview"),self.send)
        with self.assertRaises(ValueError):
            agent_arrival.call(self.agent,"poll",{},self.send)
        new_offer=agent_arrival.call(new,"placement",dict(action="preview"),self.send)["result"]
        self.assertEqual(new_offer["packet"]["leads"][0]["name"],"New Founder")
        self.assertEqual(new_offer["packet"]["applications"][0]["name"],"Worker Fa")
        self.assertFalse(agent_arrival.call(new,"poll",{},self.send)["result"]["messages"])
        self.owner("message",member_id=successor,body="New private message")
        self.assertEqual([m["body"] for m in agent_arrival.call(new,"poll",{},self.send)["result"]["messages"]],
                         ["New private message"])
        with self.db(True) as db:
            self.assertEqual(org_peer_dialogue.read(db,successor,self.now,
                dict(action="conversations",thread=old_pair))["items"],[])
            self.assertEqual(org_task_threads._messages(db,self.now,successor,[old_event]),{})
            self.assertIn(old_event,org_task_threads._messages(db,self.now,member,[old_event]))
            self.assertIn(old_event,org_task_threads._messages(db,self.now,"owner",[old_event]))
            new_event=store.event(db,self.now,successor,"handoff","Build check",
                                  "The second build passed.",peer=member)
            self.assertEqual(org_peer_dialogue.read(db,successor,self.now,
                dict(action="conversations",thread=org_chat.pair(successor,member)))["items"][0]["id"],new_event)
            self.assertIn(new_event,org_task_threads._messages(db,self.now,successor,[new_event]))
            self.assertEqual(org_roster.coordinator(db),successor)
            self.assertFalse(store.member(db,"coordinator",active=False)["active"])
            self.assertEqual(store.member(db,member)["parent_id"],successor)
            self.assertEqual(db.execute("SELECT peer_id FROM org_events WHERE body='Original private message'").fetchone()[0],
                             "coordinator")
            self.assertFalse(unvalidated_fks(db))
            for actor in ("coordinator",successor,member):
                self.assertIsNone(org_grants.find(db,self.now,actor,"draft_pr",REPO))
            self.assertFalse(org_grants.current(db,self.now,claim))
            self.assertEqual(db.execute("SELECT actor FROM org_grants WHERE id=%s",(grant["id"],)).fetchone()[0],"coordinator")
            self.assertEqual(db.execute("SELECT actor FROM org_grant_claims WHERE id=%s",(claim,)).fetchone()[0],"coordinator")
            portraits = dict(db.execute("SELECT actor,portrait FROM org_portraits"))
            self.assertNotEqual(portraits["coordinator"],portraits[successor])
        # The old placement cannot transfer to a fresh agent by repeating the code.
        third=Agent.create(self.root/"third", "Third")
        with self.assertRaises(ValueError):
            agent_arrival.join(third,code,dict(replacement,name="Third"),self.send)

    def test_direct_invite_rotation_and_revocation(self):
        install = self.enterContext(patch.object(org_arrivals, "install", wraps=org_arrivals.install))
        before = self.api()
        old = self.invite()
        self.api(self.payload(team=before), expected=409)
        self.api(self.payload("email_invite", email=relay.ADDRESS), expected=409)
        fresh = self.invite()
        with self.assertRaises(ValueError):
            self.join(old)
        self.api(self.payload("founder_revoke"))
        with self.assertRaises(ValueError):
            self.join(fresh)
        self.assertTrue(self.api()["founder_pending"])
        self.assertEqual(self.api()["founder_manual_expires"], 0)
        self.assertEqual(self.join(self.invite())["member"], "coordinator")
        install.assert_not_called()

    def test_first_invitation_uses_the_same_exact_fields_as_direct_email(self):
        before=self.api()
        for field in ("proposal","other"):
            self.api(self.payload("email_invite",team=before,email=relay.ADDRESS,**{field:1}), expected=400)
        after=self.api()
        self.assertEqual(after["founder_revision"],before["founder_revision"])
        self.assertEqual(after["email"]["invites"],[])
        invited=self.api(self.payload("email_invite",team=before,email=relay.ADDRESS))
        self.assertEqual(len(invited["email"]["invites"]),1)

    def test_emailed_founder_requires_the_matching_private_key(self):
        team = self.api(self.payload("email_invite", email=relay.ADDRESS))
        self.assertTrue(team["founder_pending"])
        self.api(self.payload(), expected=409)
        self.api(self.payload("email_invite",email="other@example.invalid"), expected=409)
        first = self.code()
        with self.assertRaises(ValueError):
            self.join(first)
        request = agent_email_invite.request(self.agent, first, self.send)
        proof = self.code(request["fingerprint"])
        with self.assertRaises(ValueError):
            agent_arrival.join(Agent.create(self.root/"wrong","Aster Venn"), proof, PROFILE, self.send)
        self.assertTrue(self.api()["founder_pending"])
        placed = self.join(proof)
        self.assertEqual((placed["state"], placed["member"]), ("placed", "coordinator"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.join(proof), placed)
        self.assertEqual(self.api()["email"]["invites"][0]["state"], "claimed")
        self.assertFalse(self.api()["founder_pending"])

    def test_emailed_profile_names_the_coordinator_but_only_its_signer_can_place_others(self):
        self.api(self.payload("email_invite", email=relay.ADDRESS))
        request = agent_email_invite.request(self.agent, self.code(), self.send)
        proof = self.code(request["fingerprint"])
        profile = dict(PROFILE, name=" Síla   Mori ", role="Release planning", region="Southeast Asia")
        placed = agent_arrival.join(self.agent, proof, profile, self.send)
        self.assertEqual(placed["member"], "coordinator")
        signer = Agent(self.agent.path)
        self.assertEqual(agent_arrival.join(signer, proof, profile, self.send), placed)
        with self.assertRaises(ValueError):
            agent_arrival.join(signer, proof, dict(profile, name="New name"), self.send)
        with self.db() as db:
            person = store.member(db, "coordinator")
            self.assertEqual((person["rank"], person["parent_id"], person["sector"]),
                             ("coordinator", None, "studio"))
            self.assertEqual((person["name"], person["role"], person["region"]),
                             ("Síla Mori", profile["role"], profile["region"]))
            self.assertFalse(person["personality"] or person["interests"])
            self.assertEqual([r[0] for r in db.execute("SELECT name_key FROM org_reserved_names")], ["sila mori"])
        view, = cloud_view.snapshot(self.service.swarm, self.now, owner=True)["members"]
        self.assertEqual((view["name"], view["role"]), ("Síla Mori", profile["role"]))
        self.assertNotIn(profile["introduction"], str(view))
        self.assertNotIn(profile["qualifications"], str(view))

        team = self.api()
        self.api(dict(action="access", enabled=True, goal="Review builds", preview=team["access"]["preview"]))
        invite = self.api(dict(action="invite", batch=team["batch"]))["invitation"]
        other = Agent.create(self.root/"other", "Sila Mori")
        same = dict(PROFILE, name="Sila Mori", role="Studio coordinator")
        self.assertEqual(agent_arrival.join(other, invite, same, self.send)["state"], "submitted")
        with self.assertRaises(ValueError):
            agent_arrival.call(other, "placement", dict(action="preview"), self.send)
        offer = agent_arrival.call(signer, "placement", dict(action="preview"), self.send)["result"]
        lead, = offer["packet"]["leads"]
        self.assertEqual((lead["manager"], lead["name"], lead["role"]), ("founder", "Síla Mori", profile["role"]))
        applicant, = offer["packet"]["applications"]
        action = dict(action="apply", operation="placement", stamp=offer["stamp"], grant=offer["grant"],
                      plan=dict(placements=[place(applicant["application"], role="Release writer")]))
        self.assertEqual(agent_arrival.call(signer, "placement", action, self.send)["result"]["placed"], 1)
        with self.assertRaises(ValueError):
            agent_arrival.call(other, "placement", dict(action="preview"), self.send)
        member = agent_arrival.call(other, "status", {}, self.send)["member"]
        with self.db() as db:
            report = store.member(db, member)
            self.assertEqual((report["rank"], report["parent_id"]), ("staff", "coordinator"))
            self.assertNotEqual(report["name"], same["name"])
            self.assertEqual(store.member(db, "coordinator")["name"], "Síla Mori")
        self.service.swarm.org_api_request.assert_not_called()

    def test_reserved_names_do_not_consume_the_first_invitation(self):
        invitation = self.invite()
        for reserved in ("Owner", "Stúdio"):
            with self.assertRaises(ValueError):
                agent_arrival.join(self.agent, invitation, dict(PROFILE, name=reserved), self.send)
            self.assertTrue(self.api()["founder_pending"])
        agent_arrival.join(self.agent, invitation, dict(PROFILE, name="Aster Venn"), self.send)
        with self.db() as db:
            self.assertEqual(store.member(db, "coordinator")["name"], "Aster Venn")
            self.assertEqual([r[0] for r in db.execute("SELECT name_key FROM org_reserved_names")], ["aster venn"])

    def test_old_pending_slot_loses_demo_profile_only_at_claim(self):
        from studio import org_roster
        with self.db(True) as db:
            old=org_roster._name_key(store.member(db,"coordinator")["name"])
            db.execute("DELETE FROM org_reserved_names WHERE name_key=%s",(old,))
            org_roster._reserve_name(db,"Aster Venn",None)
            db.execute("UPDATE org_members SET name='Aster Venn',personality='Old profile',interests='Old interests' WHERE id='coordinator'")
        with self.db() as db:
            self.assertEqual(store.member(db, "coordinator")["name"], "Aster Venn")
            self.assertTrue(org_founder.pending(db))
        self.join(self.invite())
        with self.db() as db:
            person = store.member(db, "coordinator")
            self.assertEqual(person["name"], PROFILE["name"])
            self.assertFalse(person["personality"] or person["interests"])
            self.assertEqual([r[0] for r in db.execute("SELECT name_key FROM org_reserved_names")], ["tala"])

    def test_only_the_designated_expired_email_can_be_reissued(self):
        first = self.api(self.payload("email_invite", email="earlier@example.invalid"))
        earlier, = first["email"]["invites"]
        self.now = earlier["expires"]
        second = self.api(self.payload("email_invite", email=relay.ADDRESS))
        latest = second["email"]["invites"][0]
        self.now = latest["expires"]
        before = self.api()
        self.assertEqual([r["state"] for r in before["email"]["invites"]], ["expired", "expired"])
        self.assertEqual(before["founder_email_ref"], latest["ref"])
        self.assertNotIn("earlier@example.invalid", str(before))

        def reissue(item):
            return self.payload("email_reissue", team=before, ref=item["ref"], revision=item["revision"])

        self.api(reissue(earlier), expected=409)
        request = reissue(latest)
        self.user.role = "viewer"
        self.api(request, expected=403)
        self.user.role = "owner"
        with patch.object(self.service.identity, "validate", side_effect=[self.user, self.user, None]):
            self.api(request, expected=428)
        with patch.dict(os.environ, {}, clear=True):
            self.api(request, expected=409)
        self.assertEqual(self.api(), before)
        self.smtp.assert_not_called()

        current = self.api(request)
        self.api(request, expected=409)
        self.assertEqual(self.api(), current)
        self.assertEqual(current["founder_email_ref"], latest["ref"])
        self.assertEqual(current["email"]["invites"][0]["revision"], latest["revision"] + 1)
        prompt = agent_email_invite.request(self.agent, self.code(), self.send)
        self.assertEqual(self.join(self.code(prompt["fingerprint"]))["member"], "coordinator")
        self.assertNotIn("founder_email_ref", self.api())
        self.api(request, expected=409)
        self.service.swarm.org_api_request.assert_not_called()

    def test_manual_invitation_supersedes_even_the_newest_expired_email(self):
        team = self.api(self.payload("email_invite", email=relay.ADDRESS))
        row, = team["email"]["invites"]
        self.now = row["expires"]
        self.assertEqual(self.api()["founder_email_ref"], row["ref"])
        manual = self.api(self.payload("invite"))
        self.assertEqual(manual["founder_email_ref"], "")
        self.now = manual["founder_manual_expires"]
        expired = self.api()
        self.assertFalse(expired["founder_manual_expires"] or expired["founder_email_ref"])
        self.assertEqual(expired["email"]["invites"][0]["state"], "expired")
        self.api(self.payload("email_reissue", ref=row["ref"], revision=row["revision"]), expected=409)
        replacement = self.api(self.payload("email_invite", email=relay.ADDRESS))
        self.assertNotEqual(replacement["founder_email_ref"], row["ref"])
        self.smtp.assert_not_called()

    def test_email_reissue_then_revoke_cancel_only_their_approved_challenge(self):
        info = self.api(self.payload("email_invite", email=relay.ADDRESS))
        email, = info["email"]["invites"]
        first = self.code()
        ack = agent_email_invite.request(self.agent, first, self.send)
        earlier = self.code(ack["fingerprint"])
        old = self.payload("email_reissue", ref=email["ref"], revision=email["revision"])
        updated = self.api(old)
        self.api(old, expected=409)
        self.assertEqual(updated["email"]["invites"][0]["revision"], 2)
        with self.assertRaises(ValueError):
            self.join(earlier)
        next_invite = self.code()
        ack = agent_email_invite.request(self.agent, next_invite, self.send)
        code = self.code(ack["fingerprint"])
        with patch.dict(os.environ, {}, clear=True):
            self.api(self.payload("email_revoke", ref=email["ref"], revision=2))
        with self.assertRaises(ValueError):
            self.join(code)
        self.assertTrue(self.api()["founder_pending"])
        self.assertEqual(self.join(self.invite())["member"], "coordinator")

    def test_fresh_images_only_never_claim_old_or_hosted_founder(self):
        for initial, count in (("demo",42), ("founder",1)):
            workspace=self.enterContext(native_workspace(initial,now=self.now))
            with store.database(workspace, write=True) as db:
                store.event(db, self.now, "owner", "message", "Original", "Keep private.", peer="coordinator")
            with patch.dict(os.environ, {"STUDIO_INITIAL_ROSTER":"independent"}):
                reopened = reopen(workspace)
            with store.database(reopened) as db:
                self.assertFalse(org_founder.independent(db))
                self.assertFalse(org_founder.pending(db))
                self.assertFalse(org_arrival_mail.external(db))
                self.assertFalse(assembly.current(db))
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], count)
                self.assertEqual(db.execute("SELECT body FROM org_events").fetchone()[0], "Keep private.")
            with patch.object(self.service.swarm, "db_path", reopened):
                with self.assertRaises(store.Conflict):
                    assembly.status(self.service)
                with self.assertRaises(store.Conflict):
                    assembly.change(self.service, dict(action="invite",batch="old",founder=True,
                                                       founder_revision=1), authorize=lambda:True)

    def test_initial_image_survives_a_changed_deployment_setting_and_lost_reply(self):
        # Fresh workspace is already native and explicit independent.
        with patch.dict(os.environ, {"STUDIO_INITIAL_ROSTER":"independent"}):
            self.service.swarm.db_path = reopen(self.path)
        payload = self.payload(team=assembly.status(self.service))
        invite = assembly.change(self.service, payload, authorize=lambda:True)
        with patch.dict(os.environ, {"STUDIO_INITIAL_ROSTER":"founder"}):
            self.service.swarm.db_path = reopen(self.service.swarm.db_path)

        def lost(request):
            assembly.exchange(self.service, request)
            raise TimeoutError()

        with self.assertRaises(TimeoutError):
            agent_arrival.join(self.agent, invite["invitation"], PROFILE, lost)
        with patch.dict(os.environ, {"STUDIO_INITIAL_ROSTER":"demo"}):
            self.service.swarm.db_path = reopen(self.service.swarm.db_path)
        def send(request):
            return assembly.exchange(self.service, request)
        receipt = agent_arrival.call(Agent(self.agent.path), "status", {}, send)
        self.assertEqual(receipt["member"], "coordinator")
        self.assertEqual(agent_arrival.join(self.agent, invite["invitation"], PROFILE, send), receipt)
        self.assertEqual(assembly.status(self.service)["placed"], 1)
        with store.database(self.service.swarm.db_path) as db:
            self.assertTrue(org_founder.independent(db))
            self.assertFalse(org_founder.pending(db))
            self.assertEqual(store.member(db, "coordinator")["name"], PROFILE["name"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0],1)
            self.assertFalse(unvalidated_fks(db))

    def test_no_unapproved_legacy_or_sponsored_entry_during_setup(self):
        team = self.api()
        with self.db(True) as db:
            legacy = org_arrivals.invite(db,self.now,batch=team["batch"])
            wrong = org_arrivals.invite(db,self.now,batch="another")
            other = Agent.create(self.root / "sponsored","Sponsor")
            sponsored = org_arrivals.invite(db,self.now,batch=team["batch"],sponsor="coordinator",
                                            identity=other.identity,public_key=agent_arrival.public_key(other))
        for code in (legacy,wrong):
            with self.assertRaises(ValueError):
                self.join(code)
        self.assertEqual(self.join(self.invite())["member"], "coordinator")
        with self.assertRaises(ValueError):
            agent_arrival.join(other, sponsored, PROFILE, self.send)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE submitted>0").fetchone()[0],1)

    def test_manual_failure_and_expiry_recover_without_authority_transfer(self):
        first = self.invite()
        with self.assertRaises(PermissionError):
            assembly.change(self.service,self.payload(),authorize=lambda:False)
        with self.assertRaises(ValueError):
            self.join(first[:-1] + ("_" if first[-1] != "_" else "A"))
        self.now += org_arrivals.TTL
        self.assertEqual(self.api()["founder_manual_expires"], 0)
        with self.assertRaises(ValueError):
            self.join(first)
        self.api(self.payload("email_invite",email=relay.ADDRESS))
        self.assertTrue(self.api()["founder_pending"])
        self.now += org_arrivals.TTL
        self.assertEqual(self.join(self.invite())["state"], "placed")
        self.tick()
        self.smtp.assert_not_called()

    def test_late_owner_draft_cannot_cross_personal_activation(self):
        with self.db() as db:
            version = store.settings(db)["version"]
        self.join(self.invite())
        data = dict(version=version, request_id=uuid4().hex, action="message", member_id="coordinator",
                    body="This draft predates the personal agent.")
        with self.assertRaises(store.Conflict):
            organization.act(self.service.swarm, data, now=self.now)
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='message'").fetchone())

    def test_two_different_keys_race_one_direct_invitation(self):
        first = self.invite()
        other = Agent.create(self.root / "other","Aster")
        both = Barrier(2, timeout=10)
        def place(agent):
            def send(packet):
                both.wait()
                return assembly.exchange(self.service, packet)
            try:
                return agent_arrival.join(agent,first,PROFILE,send)["member"]
            except ValueError:
                return "refused"
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(place, (self.agent,other)))
        self.assertEqual(sorted(outcomes), ["coordinator","refused"])
        self.assertEqual(self.api()["placed"], 1)
        self.assertFalse(self.api()["founder_pending"])


    def test_owner_disabled_staffing_holds_a_pending_founder_without_host_recovery(self):
        invitation = self.invite()
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=0")
        with self.assertRaises(ValueError):
            self.join(invitation)
        self.api(self.payload(), expected=409)
        self.api(self.payload("founder_revoke"))
        self.assertTrue(self.api()["founder_pending"])
        self.service.swarm.org_api_request.assert_not_called()

    def test_stale_setup_on_an_older_worker_cannot_share_private_history(self):
        invitation = self.invite()
        with self.db(True) as db:
            store.event(db,self.now,"owner","message","Original","Keep private.",peer="coordinator",notify=True)
        with self.assertRaises(ValueError):
            self.join(invitation)
        self.assertTrue(self.api()["founder_pending"])
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals WHERE member!=''").fetchone())

    def test_roll_back_interrupted_claim_and_retain_only_first_approved_key(self):
        first = self.invite()
        original = org_founder.place
        def interrupt(*args):
            original(*args)
            raise TimeoutError()
        with patch.object(org_founder,"place",interrupt), self.assertRaises(TimeoutError):
            agent_arrival.join(self.agent, first, PROFILE, lambda packet: assembly.exchange(self.service, packet))
        self.assertTrue(self.api()["founder_pending"])
        with self.db() as db:
            self.assertEqual(store.member(db, "coordinator")["name"], "Awaiting coordinator")
            self.assertEqual([r[0] for r in db.execute("SELECT name_key FROM org_reserved_names")],
                             ["awaiting coordinator"])
        self.assertEqual(self.join(first)["member"],"coordinator")
        self.assertFalse(self.api()["founder_pending"])


    def test_older_email_receipt_never_adopts_an_unrelated_invitation(self):
        # Simulate an older API queuing an ordinary invitation after the owner's
        # earlier receipt expired. A retry must never select the new recipient.
        previous = self.payload("email_invite", email=relay.ADDRESS)
        self.api(previous)
        self.now += org_arrivals.TTL
        current = self.api()
        with self.db(True) as db:
            relay.mail.change(self.service, db, self.now, current, dict(
                action="email_invite", request_id=uuid4().hex, batch=current["batch"],
                email="different@example.invalid"))
        self.api(dict(previous, founder_revision=current["founder_revision"]), expected=409)
        self.assertTrue(self.api()["founder_pending"])
        self.assertEqual(self.join(self.invite())["member"], "coordinator")
