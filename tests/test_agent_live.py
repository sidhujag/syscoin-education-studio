"""Worker-only Live accounts and real signed local placements. No HTTP or provider calls."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
import os
from secrets import token_hex
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_hiring as hiring, agent_host as host
from studio import agent_inference as ai, agent_live as live, agent_model_pool as pools, agent_resources
from studio import cloud_operator_live as gateway, cloud_voice, org_arrivals, org_voice_access
from studio import (agent_models, agent_peers, agent_wasm, app_knowledge, cloud_apps,
                    cloud_assembly, org_apps, org_arrival_mail, org_store)
from tests import peer_reviews
from studio.agent import Agent
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_hiring as fixture, test_agent_operator_accounts as accounts


ROUTE = accounts.MODEL
TERMS = dict(fixture.PAID, provider_managed=True)
del TERMS["budget_micros"]


class Live(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,fixture.Hiring())
        self.agent = f.agent
        self.now = fixture.NOW
        self.enterContext(patch.object(live, "time", SimpleNamespace(time=lambda: self.now)))
        self.enterContext(patch.object(gateway, "time", SimpleNamespace(time=lambda: self.now)))
        self.enterContext(patch.dict(os.environ, dict(zip(accounts.NAMES, accounts.KEYS)),
            STUDIO_SHARED_VOICE="1", STUDIO_LIVE_OPERATOR="test",
            AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        self.enterContext(patch.object(gateway, "route", return_value=digest("synthetic")))
        self.enterContext(patch.object(gateway, "operator", return_value=wire.public_key(f.agent)))
        self.cfg = f.load(voice=True, live_route=ROUTE, grants=[TERMS])
        self.grant()
        self.assertTrue(wire.voice(self.agent, f.send, enabled=True)["enabled"])

    def grant(self, agent=None, **updates):
        data = dict(TERMS, private=True)
        data.update(updates)
        agent_cloud.grant_pool(agent or self.agent, data.pop("pool"), **data)

    def record(self, agent=None, **options):
        agent = agent or self.agent
        with agent.store() as db:
            link = wire._link(db)
            record = dict(workspace=link["workspace"], reference=link["reference"], identity=agent.identity,
                          public_key=wire.seed(db), member=link["member"], ticket=token_hex(18),
                          channel="Studio call", expires=self.now+1800, nonce=token_hex(32), content=digest({}))
        record.update(options)
        with self.f.db() as db:
            signed = wire._signed(org_arrivals._signer(db), gateway.LABEL, record)
        return wire._verify(record["workspace"], gateway.LABEL, signed)

    def reserve(self, channel="Studio call", *, agent=None, cfg=None, **changes):
        return live.reserve(self.f.fleet, cfg or self.cfg, self.record(agent, channel=channel, **changes))

    def rows(self, name="agent_live_calls", agent=None):
        with (agent or self.agent).store() as db:
            return [dict(r) for r in db.execute("SELECT * FROM " + name)]

    def open(self, channel="Studio call", *, agent=None):
        call = self.reserve(channel, agent=agent)
        call.dispatch()
        call.settle({"session_id": token_hex(20)}, final=False)
        return call

    def outside(self, ticket, *, state="ended", seconds=25, remote="session_confirmed", agent=None, channel="Studio call"):
        agent = agent or self.agent
        member = wire.receipt(agent)["member"]
        with self.f.db() as db:
            pin = org_voice_access.require(db, member, "test-build", meeting=channel=="Meet")
            row, = db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                                 remote,deployment,live_seconds) VALUES(%s,%s,%s,'ops',%s,%s,%s,1,%s,'test-build',%s) RETURNING id""",
                             (ticket, member, channel, self.now, self.now+1800, state, remote, seconds)).fetchone()
            org_voice_access.bind(db, row, pin, operator=True)
            from studio import org_appearance
            org_appearance.bind_call(db,row,member)

    def test_fleet_signed_terminal_after_reopen(self):
        call = self.open()
        self.outside(call.ticket)
        fleet = agent_cloud.Fleet(self.f.personal, self.f.key)
        for _ in range(2):
            fleet.tick([fixture.PARENT], peers={fixture.PARENT: self.f.send})
        sent = [m for m in self.f.sent if "ticket" in m["data"]]
        self.assertEqual([(m["action"], m["data"]) for m in sent], [("voice", {"ticket": call.ticket})])
        [receipt], [run] = self.rows(), self.rows("agent_model_runs")
        self.assertEqual((receipt["state"], receipt["seconds"], receipt["final"]), ("ended", None, 0))
        self.assertEqual((run["state"], run["cost"], run["dispatches"]), ("completed", None, 1))
        self.assertFalse(call.current())
        self.assertTrue(self.reserve().current())

    def test_child_signed_initial_consent_and_own_account(self):
        child = self.f.invite(self.cfg)
        with self.assertRaises(ValueError):
            self.reserve(agent=child)
        self.f.place()
        self.f.sweep(self.cfg)
        self.assertTrue(wire.voice(child, self.f.send)["enabled"])
        proof = [m["data"] for m in self.f.sent if "approval" in m["data"]]
        self.assertEqual(len(proof), 1)
        self.assertEqual(proof[0]["approval"]["identity"], child.identity)
        parent = self.open("Meet")
        employee = self.open(agent=child)
        self.assertTrue(parent.current())
        self.assertTrue(employee.current())
        self.assertEqual([r["ticket"] for r in self.rows()], [parent.ticket])
        self.assertEqual([r["ticket"] for r in self.rows(agent=child)], [employee.ticket])
        self.outside(employee.ticket, agent=child)
        self.f.sweep(self.cfg)
        self.assertFalse(employee.current())
        self.assertTrue(parent.current())

    def test_live_changes_offer_but_not_approved_text_profile(self):
        previous = self.f.load(voice=True, grants=[TERMS])
        self.assertEqual(hiring._terms(self.cfg), hiring._terms(previous))
        client = agent_resources.Client(self.agent, self.f.send)
        old, _ = host._offer(client, previous)
        current, _ = host._offer(client, self.cfg)
        self.assertNotEqual(old, current)
        self.assertEqual(host._offer(client, self.cfg)[0], current)
        child = self.f.invite(previous)
        self.f.place()
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        with self.assertRaises(ValueError):
            self.reserve(agent=child)
        with child.store() as db:
            self.assertTrue(ai.discover(db, child.actor))

    def test_explicit_configuration_and_worker_authority(self):
        for flags in (dict(live_route=ROUTE), dict(voice=True, live_route=None),
                      dict(voice=True, live_route="llama:local"), dict(voice=True, live_route="openai:")):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.f.load(**flags)
        for cfg in (self.f.load(), self.f.load(voice=True), replace(self.cfg, voice=False),
                    replace(self.cfg, live_route=accounts.OTHER), replace(self.cfg, origin="https://wrong:443")):
            with self.assertRaises(ValueError):
                self.reserve(cfg=cfg)
        self.assertEqual(self.rows("agent_model_runs"), [])

    def test_long_call_uses_the_same_signed_authority_and_one_real_duration(self):
        call = self.reserve(expires=self.now+7200)
        call.dispatch()
        call.settle({"session_id": token_hex(20)}, final=False)
        for step in (1799, 1, 1, 1799):
            self.now += step
            self.assertTrue(call.current())
        call.settle({"seconds":3600},final=True)
        self.assertFalse(call.current())
        self.assertEqual([r["seconds"] for r in self.rows()],[3600])
        self.assertEqual([r["dispatches"] for r in self.rows("agent_model_runs")],[1])

    def test_binding_and_deadline_required(self):
        record = self.record()
        for key, value in dict(workspace=token_hex(32), identity=token_hex(16), reference=token_hex(16),
                               public_key=token_hex(32), member="wrong", channel="private", ticket="short",
                               expires=True, content="bad", nonce="", extra="unexpected").items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                live.reserve(self.f.fleet, self.cfg, dict(record, **{key:value}))
        for expires in (self.now, self.now+86401):
            with self.assertRaises(ValueError):
                self.reserve(expires=expires)
        call = live.reserve(self.f.fleet, self.cfg, record)
        self.now += 1800
        self.assertFalse(call.current())
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(self.rows("agent_model_runs"), [])

    def test_only_private_provider_managed_named_pool_with_low_effort(self):
        for changes in (dict(private=False), dict(provider_managed=False, budget_micros=5000),
                        dict(efforts=["high"])):
            self.grant(**changes)
            with self.assertRaises(ValueError):
                self.reserve()
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=ROUTE, key_env=accounts.NAMES[0], private=True,
                     input_rate=3, output_rate=8, provider_managed=True)
        with self.assertRaises(ValueError):
            self.reserve()
        self.grant()
        for setting in ("OPENAI_CUSTOM_HEADERS", "OPENAI_PROJECT_ID", "OPENAI_ORG_ID"):
            with patch.dict(os.environ, {setting: "unapproved"}), self.assertRaises(ValueError):
                self.reserve()
        with patch.dict(os.environ, {accounts.NAMES[-1]: "synthetic-changed-operator-value"}):
            with self.assertRaises(ValueError):
                self.reserve()
        self.assertTrue(self.reserve().current())

    def test_renewal_authorizes_only_a_fresh_call(self):
        call = self.reserve()
        self.grant()
        self.assertFalse(call.current())
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(self.rows("agent_model_runs"), [])
        renewal = self.open()
        agent_cloud.forget_pool(self.agent, TERMS["pool"])
        self.assertFalse(renewal.current())
        renewal.settle(dict(seconds=7), final=True)
        self.assertEqual(self.rows()[-1]["seconds"], 7)
        with self.assertRaises(ValueError):
            self.reserve()

    def test_child_with_different_local_grant_or_no_approval_cannot_use_parent(self):
        child = self.f.invite(self.cfg)
        self.f.place()
        self.f.sweep(self.cfg)
        with child.store(write=True) as db:
            ai.revoke(db, child.actor, ROUTE)
        with self.assertRaises(ValueError):
            self.reserve(agent=child)
        self.grant(child)
        call = self.reserve(agent=child)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE operator_hires SET state='left'")
        self.assertFalse(call.current())
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(self.rows("agent_model_runs", child), [])
        self.assertTrue(self.reserve().current())

    def test_payer_limit_survives_renewal_and_blocks_normal_model(self):
        self.grant(calls=1)
        call = self.open()
        call.settle({"seconds":4}, final=True)
        self.grant(calls=1)
        with self.assertRaises(ValueError):
            self.reserve()
        with patch.object(fixture.agent_models, "complete") as complete:
            result = ai.infer(self.agent.path, self.agent.actor, "Which build?", request_id="after",
                              route=ROUTE, objective="build", now=self.now)
        self.assertEqual(result["state"], "held")
        complete.assert_not_called()
        self.now += 86401
        self.assertTrue(self.reserve().current())

    def test_paid_model_consumes_last_call_between_reserve_and_dispatch(self):
        self.grant(calls=1)
        call = self.reserve()
        with patch.object(fixture.agent_models, "complete", return_value=("Build", fixture.pool.USAGE)):
            result = ai.infer(self.agent.path, self.agent.actor, "Which build?", request_id="before",
                              route=ROUTE, objective="build", now=self.now)
        self.assertEqual(result["state"], "completed")
        with self.assertRaises(ValueError):
            call.dispatch()
        self.assertEqual(len(self.rows("agent_model_runs")), 1)

    def test_lost_provider_receipt_holds_only_live_not_unrelated_text(self):
        call = self.reserve()
        call.dispatch()
        self.outside(call.ticket, state="interrupted", remote="pending", seconds=None)
        self.assertEqual(live.reconcile(Agent(self.agent.path), self.f.send), 0)
        with patch.object(fixture.agent_models, "complete", return_value=("Build", fixture.pool.USAGE)):
            result = ai.infer(self.agent.path, self.agent.actor, "Which build?", request_id="before",
                              route=ROUTE, objective="build", now=self.now)
        self.assertEqual(result["state"], "completed")
        self.now += 86401
        with self.assertRaises(ValueError):
            self.reserve()
        self.assertEqual(self.rows()[0]["state"], "unknown")

    def test_cooldown_and_no_account_retry(self):
        with patch.object(pools.secrets, "choice", side_effect=accounts.KEYS) as choose:
            call = self.reserve()
            self.assertEqual(call.api_key, accounts.KEYS[0])
            call.dispatch()
            call.cooldown(55)
            call.settle(dict(refused=True), final=True)
            self.now += 5
            with self.assertRaises(ValueError):
                self.reserve()
            self.assertEqual(choose.call_count, 1)
            self.now += 60
            self.assertEqual(self.reserve().api_key, accounts.KEYS[1])
        [run], [entry] = self.rows("agent_model_runs"), self.rows("agent_account_sends")
        self.assertEqual((run["state"], run["dispatches"], run["cost"]), ("failed", 1, 0))
        self.assertEqual((entry["first"], entry["second"]), (0, None))

    def test_single_explicit_account_can_use_and_rate_limit(self):
        name = accounts.NAMES[0]
        with patch.dict(os.environ, AGENT_MODEL_POOLS=accounts.config(keys=[name])):
            self.grant()
            call = self.reserve()
            self.assertEqual(call.api_key, accounts.KEYS[0])
            call.cooldown(12)
            call.settle(dict(refused=True), final=True)
            self.assertEqual(self.rows("agent_model_runs"), [])
            with self.assertRaises(ValueError):
                self.reserve()
            self.now += 14
            self.assertTrue(self.open().current())

    def test_mutable_core_working_note_does_not_retire_current_private_call(self):
        import json
        from studio import agent_notepad
        self.agent.memory(enabled=True)
        first="Fictional ZirconPad working scratch."
        second="Fictional AmberPad revised working scratch."
        other=self.agent.remember("Retain this ordinary lavender preference.")
        with self.agent.store(write=True) as db:
            self.assertTrue(agent_notepad.write(db,self.agent.actor,dict(text=first),now=self.now)["updated"])
        self.agent.memory(core=[agent_notepad.ID,other])
        call=self.open()
        self.outside(call.ticket,state="live",seconds=0)
        with patch.object(wire,"https",return_value=self.f.send):
            self.assertTrue(call.current())
            self.assertTrue(call.observer_current())
            self.assertTrue(call.local_recall_allowed())
            self.assertNotIn(first,call.instructions)
            self.assertIn("lavender",call.instructions)
            initial=call.local_recall(json.dumps(dict(query="",cursor="",open=[agent_notepad.ID])))
            self.assertIn(first,str(initial["result"]))
            frame,_=call.turn_reminders("ZirconPad",())
            self.assertIn(first,str(frame.projection()))
            result=call.local_notepad("rewrite-pad",json.dumps(dict(text=second)))
            self.assertEqual(result,{"result":{"id":agent_notepad.ID,"updated":True}})
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT text FROM memories WHERE id=?",(agent_notepad.ID,)).fetchone()[0],second)
            alive=call.current()
            print("MUTABLE_CORE_PAD_LIVE_WITNESS",dict(alive=alive,
                   opened_old=first in call.instructions),flush=True)
            self.assertTrue(alive,"A successful mutable working note rewrite retired the current private call.")
            self.assertTrue(call.observer_current())
            result=call.local_recall(json.dumps(dict(query="",cursor="",open=[agent_notepad.ID])))
            self.assertIn(second,str(result["result"]))
            frame,_=call.turn_reminders("AmberPad",())
            self.assertIn(second,str(frame.projection()))
            self.assertNotIn(first,str(frame.projection()))
            # Clearing the scratch note also removes its mutable core choice;
            # this must not retire the independent voice authority.
            self.assertEqual(call.local_notepad("clear-pad",'{"text":""}'),
                             {"result":{"id":agent_notepad.ID,"updated":True}})
            self.assertTrue(call.current())
            current=call.turn_reminders("AmberPad",())
            if current:
                self.assertFalse(any(card["view"]["source_id"]==agent_notepad.ID for card in current[0].cards))
            # Deliberate removal of an ordinary approved opening note still
            # retires the old private authority; no generic bypass.
            self.agent.memory(core=[])
            self.assertFalse(call.current())

    def test_personal_context_never_prepared_for_meet_and_excludes_unselected_notes(self):
        note = self.agent.remember("I prefer the lavender trace.")
        self.agent.memory(enabled=True, profile="Careful about ambiguous errors.", core=[note])
        private = self.reserve()
        self.assertIn("lavender", private.instructions)
        self.assertIn("ambiguous errors", private.instructions)
        self.assertNotIn("personal observation", private.instructions)
        self.assertEqual(private.model, ROUTE.partition(":")[2])
        self.assertEqual(private.context, "private")
        self.agent.memory(core=[])
        self.assertFalse(private.current())
        with self.assertRaises(ValueError):
            private.dispatch()
        self.agent.memory(core=[note])
        from studio import agent_notepad
        with (patch.object(live.agent_memory, "settings", side_effect=AssertionError("private read")),
              patch.object(agent_notepad, "stamp", side_effect=AssertionError("read note at admission"))):
            meet = self.open("Meet")
            self.assertTrue(meet.current())
        self.assertEqual((meet.context, meet.instructions), ("meet", ""))
        stored = str(self.rows()) + str(self.f.sent) + repr(private) + str(self.rows("agent_model_runs"))
        for item in ["lavender", "ambiguous errors", *accounts.KEYS, *accounts.NAMES]:
            self.assertNotIn(item, stored)

    def test_child_memory_uses_own_initial_profile_only(self):
        cfg = self.f.load(voice=True, live_route=ROUTE, grants=[TERMS], memory=True)
        first = self.f.invite(cfg)
        other = self.f.invite(cfg, "second", dict(fixture.OTHER, role="Local illustrator"))
        other.memory(profile="Existing bespoke instructions")
        self.f.place()
        self.f.sweep(cfg)
        public = first.memory()["profile"]
        self.assertIn(fixture.PROFILE["introduction"], public)
        self.assertIn(fixture.PROFILE["role"], public)
        self.assertIn(fixture.PROFILE["region"], public)
        self.assertNotIn("Local illustrator", public)
        self.assertNotIn("personal observation", public)
        self.assertEqual(other.memory()["profile"], "Existing bespoke instructions")
        self.assertNotIn("bespoke", self.reserve(agent=first, cfg=cfg).instructions)
        self.assertEqual(self.agent.memory()["profile"], "")

    def test_pause_and_resume_fences_issued_admission_while_allowing_original_meter(self):
        call = self.open("Meet")
        self.agent.pause()
        self.assertFalse(call.current())
        self.agent.resume()
        self.assertFalse(call.current())
        call.settle(dict(seconds=10), final=True)
        self.assertEqual(self.rows()[0]["seconds"], 10)
        self.assertTrue(self.reserve().current())

    def test_usage_records_deduplicate_and_resist_conflicting_replays(self):
        call = self.open("Meet")
        first = dict(id="response_1", inputs=15, cached=1, outputs=None)
        for row in (first, dict(first, outputs=7), first):
            call.settle(dict(responses=[row]), final=False)
        with self.assertRaises(ValueError):
            call.settle(dict(responses=[dict(first, inputs=14)]), final=False)
        [row] = self.rows("agent_live_responses")
        self.assertEqual((row["inputs"], row["outputs"], row["cached"]), (15, 7, 1))
        call.settle(dict(seconds=11), final=False)
        call.settle(dict(seconds=5), final=False)
        self.assertEqual(self.rows()[0]["seconds"], 11)
        for _ in range(2):
            call.settle(dict(seconds=12), final=True)
        with self.assertRaises(ValueError):
            call.settle(dict(seconds=15), final=True)
        self.assertEqual(self.rows()[0]["seconds"], 12)
        self.assertEqual(len(self.rows("agent_model_runs")), 1)

    def test_conflicting_or_late_provider_ack_never_authorizes_new_output(self):
        first = self.reserve("Meet")
        first.dispatch()
        sid = dict(session_id="opaque_session")
        first.settle(sid, final=False)
        first.settle(sid, final=False)
        for data in (dict(session_id="changed"), dict(session_id=""), dict(seconds=True),
                     dict(refused=True), dict(seconds=100000)):
            with self.assertRaises(ValueError):
                first.settle(data, final="refused" in data)
        self.now += 1800+live._GRACE
        first.settle(dict(seconds=60), final=True)
        second = self.reserve("Meet")
        second.dispatch()
        with self.assertRaises(ValueError):
            second.settle(sid, final=False)
        self.now += 1
        with self.assertRaises(ValueError):
            first.settle(dict(seconds=61), final=False)
        self.assertFalse(first.current())

    def test_closed_without_seconds_is_unpriced_and_never_replayed(self):
        first = self.open("Meet")
        first.settle(dict(closed=True), final=True)
        [receipt] = self.rows()
        self.assertEqual((receipt["state"], receipt["seconds"], receipt["final"]), ("ended", None, 0))
        self.assertIsNone(self.rows("agent_model_runs")[0]["cost"])
        with self.assertRaises(ValueError):
            self.reserve(ticket=first.ticket)
        self.assertTrue(self.reserve().current())

    def test_concurrent_admissions_and_dispatches(self):
        record = self.record()

        def start(_):
            try:
                return live.reserve(self.f.fleet, self.cfg, record)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=4) as executor:
            [grant] = [g for g in executor.map(start, range(4)) if g]

        def run(_):
            try:
                grant.dispatch()
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(sum(executor.map(run, range(4))), 1)
        grant.unstarted()
        self.assertEqual(self.rows()[0]["state"], "unknown")
        self.assertEqual(len(self.rows("agent_model_runs")), 1)
        self.assertEqual(len(self.rows("agent_account_sends")), 1)

    def test_before_dispatch_cancel_does_not_consume_the_allowance(self):
        call = self.reserve()
        call.unstarted()
        call.unstarted()
        self.assertFalse(call.current())
        self.assertEqual(self.rows("agent_model_runs"), [])
        self.assertTrue(self.reserve().current())

    def _interrupt(self, *, before_write=False, after_commit=False):
        child = self.f.invite(self.cfg)
        self.f.place()
        before = []

        def offline(packet):
            if packet["action"] == "voice" and (packet["data"] or not before_write):
                before.append(packet)
                if after_commit:
                    self.f.send(packet)
                raise OSError("synthetic loss")
            return self.f.send(packet)

        offline.studio_origin = self.cfg.origin
        self.assertEqual(self.f.sweep(self.cfg, send=offline), ["idle"])
        self.assertEqual(len(before), 1)
        return child

    def test_retry_initial_consent_after_lost_read_without_resetting_grant(self):
        child = self._interrupt()
        original = self.rows("agent_model_grants", child)
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertTrue(wire.voice(child, self.f.send)["enabled"])
        self.assertEqual(self.rows("agent_model_grants", child), original)

    def test_retry_initial_consent_after_write_was_not_received(self):
        child = self._interrupt(before_write=True)
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertTrue(wire.voice(child, self.f.send)["enabled"])
        self.assertEqual(len([p for p in self.f.sent if "approval" in p["data"]]), 1)

    def test_lost_write_then_revocation_is_not_repeated(self):
        child = self._interrupt(before_write=True, after_commit=True)
        self.assertTrue(wire.voice(child, self.f.send)["enabled"])
        withdrawn = wire.voice(child, self.f.send, enabled=False)
        for _ in range(2):
            self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertEqual(wire.voice(child, self.f.send), withdrawn)
        self.assertEqual(len([p for p in self.f.sent if "approval" in p["data"]]), 1)

    def test_old_initial_scope_does_not_follow_new_voice_connection(self):
        child = self._interrupt(before_write=True)
        gateway.route.return_value = digest("new connection")
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])

    def test_old_initial_consent_fenced_after_regrant(self):
        child = self._interrupt(before_write=True)
        self.grant(child)
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])

    def test_signed_end_without_sdk_ack_and_with_unreported_seconds(self):
        call = self.reserve()
        call.dispatch()
        self.outside(call.ticket, state="interrupted", seconds=None)
        self.assertEqual(live.reconcile(self.agent, self.f.send), 1)
        self.assertEqual(live.reconcile(Agent(self.agent.path), self.f.send), 0)
        [receipt] = self.rows()
        self.assertEqual((receipt["state"],receipt["seconds"],receipt["final"]), ("ended",None,0))
        [run] = self.rows("agent_model_runs")
        self.assertEqual((run["state"],run["cost"]), ("completed",None))

    def test_local_effects_reject_remote_terminal_before_local_watchdog(self):
        import json
        from studio import agent_reminders
        route="llama:local-reminder"
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=route,private=True,payer="own",calls=12)
        self.agent.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        self.agent.memory(enabled=True)
        call=self.open()
        self.outside(call.ticket,state="live",seconds=37)
        with patch.object(wire,"https",return_value=self.f.send):
            self.assertTrue(call.current());self.assertTrue(call.observer_current())
            # A terminal recorded on Studio is not yet received by the worker.
            with self.f.db() as db:
                db.execute("UPDATE org_calls SET status='ended',live_seconds=38 WHERE ticket=%s",(call.ticket,))
            self.assertTrue(call.current())
            self.assertFalse(call.observer_current())
            self.assertIsNone(call.local_reminder("schedule_reminder","denied-timer",
                json.dumps(dict(at=self.now+60,reason="Not an admitted callback"))))
            self.assertIsNone(call.local_notepad("denied-note",json.dumps(dict(text="Not an admitted callback"))))
        with self.agent.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            self.assertIsNone(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone())

    def _admitted_local_failure(self, channel):
        import json
        from studio import agent_context, agent_notepad, agent_recall, agent_reminders
        route="llama:local-reminder"
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=route,private=True,payer="own",calls=12)
        self.agent.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        self.agent.memory(enabled=True)
        call=self.open(channel)
        self.outside(call.ticket,state="live",seconds=0,channel=channel)
        reason="Fictional orchid deadline already passed"
        stale="Fictional stale pad replacement"
        newer="Fictional newer pad objective"
        source="meet" if channel=="Meet" else "private_call"
        with patch.object(wire,"https",return_value=self.f.send):
            self.assertTrue(call.current());self.assertTrue(call.observer_current())
            self.assertIn("schedule_reminder",{t["name"] for t in call.reminder_tools()})
            expired=json.dumps(dict(at=self.now-1,reason=reason))
            failure={"result":{"error":"Local reminder is unavailable or no longer pending."}}
            for _ in range(2):
                self.assertEqual(call.local_reminder("schedule_reminder","expired",expired),failure)
            self.assertTrue(call.context_access())
            with self.agent.store(write=True) as db:
                self.assertFalse(agent_reminders.pending(db))
                request,=db.execute("SELECT request FROM agent_live_calls WHERE ticket=?",(call.ticket,)).fetchone()
                agent_notepad.write(db,self.agent.actor,dict(text=newer),now=self.now)
            rejected={"result":{"error":"The working note changed. Read it again before editing."}}
            for _ in range(2):
                self.assertEqual(call.local_notepad("stale-note",json.dumps(dict(text=stale))),rejected)
            cold=Agent(self.agent.path)
            ids=[f"effect:{request}:{i}" for i in range(2)]
            with cold.store() as db:
                self.assertFalse(agent_reminders.pending(db))
                self.assertEqual(db.execute("SELECT text FROM memories WHERE id=?",(agent_notepad.ID,)).fetchone()[0],newer)
                page=agent_recall.model_page(db,cold,dict(query="",cursor="",open=ids))["items"]
                self.assertEqual([(r["id"],r["tool"],r["source_context"],r["ok"],r["audience"]) for r in page],
                    [(ids[0],"schedule_reminder",source,False,"agent_private"),
                     (ids[1],"write_notepad",source,False,"agent_private")])
                recent,_=agent_context.recent(db,cold,("work",))
                self.assertTrue(set(ids)<={r["id"] for r in recent})
                raw=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",
                                          (request,)).fetchone()[0])
                self.assertEqual([r["result"] for r in raw["own_effects"]],[dict(ok=False),dict(ok=False)])
                for value in (reason,stale):
                    self.assertNotIn(value,json.dumps(raw))
                    self.assertNotIn(value,json.dumps(ai.export_state(db,cold.actor)))
            self.assertTrue(call.current());self.assertTrue(call.observer_current())
            result=call.local_reminder("schedule_reminder","future",json.dumps(dict(at=self.now+60,reason="Positive control")))
            self.assertEqual(result["result"]["at"],self.now+60)
            with cold.store() as db:
                self.assertEqual(len(agent_reminders.pending(db)),1)
                control,=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[f"effect:{request}:2"]))["items"]
                self.assertEqual((control["tool"],control["source_context"],control["ok"]),("schedule_reminder",source,True))
            with self.f.db() as db:
                db.execute("UPDATE org_calls SET status='ended' WHERE ticket=%s",(call.ticket,))
            self.assertFalse(call.observer_current())
            self.assertIsNone(call.local_reminder("schedule_reminder","denied",json.dumps(dict(at=self.now+120,reason="Not admitted"))))
            with cold.store() as db:
                raw=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",
                                          (request,)).fetchone()[0])
                self.assertEqual(len(raw["own_effects"]),3)

    def test_private_call_retains_admitted_local_failure(self):
        self._admitted_local_failure("Studio call")

    def test_meet_retains_admitted_local_failure(self):
        self._admitted_local_failure("Meet")

    def test_direct_observer_receipt_keeps_original_usage_separate(self):
        call = self.open()
        self.outside(call.ticket,state="live",seconds=37)
        with patch.object(wire,"https",return_value=self.f.send):
            self.assertTrue(call.observer_current())
            with self.f.db() as db:
                db.execute("UPDATE org_calls SET status='ended',live_seconds=38")
            call.settle({"seconds":38},final=True)
            self.assertTrue(call.observer_current(ended=True))
            with self.f.db() as db:
                db.execute("UPDATE org_calls SET deployment='old-build'")
            self.assertFalse(call.observer_current(ended=True))
        self.assertEqual(wire.call(self.agent,"voice",dict(ticket=call.ticket),self.f.send)["result"]["seconds"],38)

    def test_read_only_observer_never_supersedes_signed_live_tool(self):
        from functools import partial
        from studio import org_arrival_mail, org_store
        import json

        self.assertTrue(wire.voice(self.agent,self.f.send,enabled=True,worker=True)["worker"])
        call=self.open()
        self.outside(call.ticket,state="live",seconds=0)
        with self.f.db() as db:
            db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s",(call.ticket,))
            db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",(org_store.member(db,call._record["member"])["sector"],call.ticket))
        service=SimpleNamespace(config=SimpleNamespace(deployment="test-build"),
                                vault=SimpleNamespace(metadata=lambda:dict(revision=1)))
        observer=dict(ticket=call.ticket,observer=True)
        packets=[]
        def exchange(packet):
            packets.append(packet)
            readonly=org_arrivals.read_only(packet)
            with org_store.database(self.f.path,write=not readonly) as db:
                if readonly:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
                return org_arrivals.exchange(db,self.now,packet,deployment="test-build",
                    handler=partial(org_arrival_mail.handle,service=service))
        exchange.studio_origin=self.f.send.studio_origin
        def serial():
            with self.agent.store() as db:
                local=wire._link(db)["serial"]
            with self.f.db() as db:
                remote=db.execute("SELECT serial FROM org_arrivals WHERE member=%s",(call._record["member"],)).fetchone()[0]
            return local,remote
        def action(ident):
            return call.live_tool("send_studio_message",ident,json.dumps({"body":"Synthetic call "+ident}))

        # Hold the exact committed tool reply while a watchdog reads. The
        # observer must neither advance the signed placement serial nor
        # prevent the original worker from receiving its own result.
        def tool_first(packet):
            result=exchange(packet)
            if "tool" in packet["data"]:
                before=serial()
                with patch.object(wire,"https",return_value=exchange):
                    self.assertTrue(call.observer_current())
                self.assertEqual(serial(),before)
            return result
        tool_first.studio_origin=exchange.studio_origin
        with patch.object(wire,"https",return_value=tool_first):
            result=action("first")
        self.assertTrue(result["result"]["sent"],result)
        tool_packet,probe_packet=packets[-2:]
        self.assertEqual(tool_packet["serial"],probe_packet["serial"])
        self.assertTrue(org_arrivals.read_only(probe_packet))
        self.assertFalse(org_arrivals.read_only(tool_packet))

        # Reverse the order: a delayed observer cannot bless an old serial
        # after a new action. It is safe to reject the stale observation.
        results=[]
        def probe_first(packet):
            reply=exchange(packet)
            with patch.object(wire,"https",return_value=exchange):
                results.append(action("second"))
            return reply
        probe_first.studio_origin=exchange.studio_origin
        with patch.object(wire,"https",return_value=probe_first):
            with self.assertRaises(wire.Superseded):
                call.observer_current()
        self.assertTrue(results[0]["result"]["sent"],results[0])
        self.assertNotEqual(results[0]["result"]["message_id"],result["result"]["message_id"])
        with patch.object(wire,"https",return_value=exchange):
            self.assertTrue(call.observer_current())
        with self.f.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT request FROM org_voice_tools ORDER BY request")],
                             ["first","second"])

        stale=wire._request(self.agent,"voice",observer,"",exchange.studio_origin)
        with patch.object(wire,"https",return_value=exchange):
            repeated=action("second")
        self.assertEqual(repeated,results[0])
        with self.assertRaises(ValueError):
            exchange(stale)
        for invalid in (dict(observer,observer=False),dict(observer,observer=1),
                        dict(observer,ticket="short"),dict(observer,tool={})):
            self.assertFalse(wire.host_probe("voice",invalid))
        with self.assertRaises(ValueError):
            wire.call(self.agent,"voice",dict(observer,ticket="a"*36),exchange)
        signed=wire._request(self.agent,"voice",observer,"",exchange.studio_origin)
        with self.assertRaises(ValueError):
            exchange(dict(signed,nonce=token_hex(16)))
        child=self.f.invite(self.cfg)
        self.f.place()
        self.assertEqual(wire.call(child,"status",{},self.f.send)["state"],"placed")
        with self.assertRaises(ValueError):
            wire.call(child,"voice",observer,exchange)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],2)
        wire.voice(self.agent,self.f.send,enabled=False)
        before=serial()
        revoked=wire.call(self.agent,"voice",observer,exchange)
        self.assertFalse(revoked["result"]["authorized"])
        self.assertEqual(serial(),before)

    def test_private_poll_near_expiry_then_cold_terminal_settlement(self):
        call = self.open()
        self.outside(call.ticket, state="live", seconds=37)
        self.now += 1799
        self.assertEqual(live.reconcile(self.agent, self.f.send), 0)
        self.assertIsNone(self.rows()[0]["seconds"])
        with self.f.db() as db:
            db.execute("UPDATE org_calls SET status='ended',live_seconds=38")
        self.now += 60
        self.assertEqual(live.reconcile(Agent(self.agent.path), self.f.send), 1)
        self.assertIsNone(self.rows()[0]["seconds"])

    def test_lost_private_observation_does_not_incur_another_admission(self):
        call = self.open()
        self.outside(call.ticket)
        sent = []

        def drop(packet):
            sent.append(packet)
            self.f.send(packet)
            raise OSError("lost signed acknowledgment")

        drop.studio_origin = self.cfg.origin
        with self.assertRaises(OSError):
            live.reconcile(self.agent, drop)
        for _ in range(4):
            self.assertEqual(live.reconcile(Agent(self.agent.path), drop), 0)
        self.assertEqual(len(sent), 1)
        self.now += 31
        self.assertEqual(live.reconcile(self.agent, self.f.send), 1)
        self.assertEqual(len(self.rows("agent_model_runs")), 1)

    def test_private_poll_checks_current_signer_and_matching_application(self):
        call = self.open()
        self.outside(call.ticket)
        sent = len(self.f.sent)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET member='new-member'")
        self.assertEqual(live.reconcile(Agent(self.agent.path), self.f.send), 0)
        self.assertEqual(len(self.f.sent), sent)

    def test_unpriced_aggregate_survives_private_backup_without_grant_or_ticket(self):
        call = self.open("Meet")
        call.settle(dict(seconds=12), final=True)
        archive = self.f.root / "portable"
        self.agent.export(archive)
        image = str(archive.read_bytes())
        for name in (call.ticket, *accounts.KEYS, *accounts.NAMES):
            self.assertNotIn(name, image)
        restored = Agent.restore(self.f.fleet.slot("copy"), archive)
        with restored.store() as db:
            self.assertNotIn(ROUTE, [r["route"] for r in ai.discover(db, restored.actor)])
            self.assertEqual(ai._window(db, "self", self.now)[0], 1)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_live_calls'").fetchone())


class NativeAcquisition(TestCase):
    def setUp(self):
        from tests.test_app_skills import source_tool, WORKED
        from tests.test_peer_records import need
        self.live=setup_fixture(self,Live())
        f=self.f=self.live.f
        self.agent=self.live.agent
        self.enterContext(patch.object(agent_models,"complete",side_effect=AssertionError("No text provider")))
        self.enterContext(patch.object(agent_wasm,"run",side_effect=AssertionError("Read only")))
        child=f.invite(self.live.cfg)
        f.place()
        f.sweep(self.live.cfg)
        author=agent_peers.Client(child,f.send)
        grant=author.sync()["grant"]
        target=author.publish(need(),grant=grant,operation="fresh-live-request")["id"]
        self.artifact=source_tool()
        result=author.publish_tool(target,self.artifact,source="Synthetic label method",grant=grant,
                                   operation="fresh-live-approved")
        with f.db() as db:
            peer_reviews.review(db,self.live.now,result["id"],WORKED)
        self.release=f"peer:{result['id']}:1"
        app=app_knowledge.APP
        hub=org_apps.Hub(native=(app,))
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=f.path,model_provider="local",org_apps=hub),
                   config=SimpleNamespace(deployment="test-build"),apps=hub)
        self.enterContext(patch.object(cloud_assembly,"time",SimpleNamespace(time=lambda:self.live.now)))
        self.enterContext(patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:self.live.now)))
        signed=self.signed=[]
        def exchange(packet):
            if packet["action"]=="voice" and "sources" in packet["data"]:
                with org_store.database(f.path,write=not org_arrivals.read_only(packet)) as db:
                    return org_arrivals.exchange(db,self.live.now,packet,
                        handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
            if packet["action"]=="apps":
                signed.append(packet)
                return cloud_assembly.exchange(service,packet)
            return f.send(packet)
        exchange.studio_origin=f.send.studio_origin
        self.enterContext(patch.object(wire,"https",return_value=exchange))
        self.agent.continuation(dict(route=self.live.cfg.live_route,effort="low",steps=16,
                                     budget_micros=100000,studio_actions=["apps"]))

    def exercise(self,channel,known):
        # Existing exact signed voice reservation, original local grant and
        # real workspace voice observer. No media socket or provider starts.
        call=self.live.open(channel)
        self.live.outside(call.ticket,state="live",seconds=0,channel=channel)
        self.assertTrue(call.current() and call.observer_current())
        reader=call.native_reader()
        self.assertIsNotNone(reader)
        self.addCleanup(reader.close)
        self.assertEqual(reader.limit,7)
        opening=call.instructions
        # Only the actual returned model choices are used; no direct native
        # plan insertion, synthetic source proof or guessed menu ID.
        result=reader.choose("catalog","read-1")
        self.assertEqual(result["state"],"read",result)
        reader.finish_delivery("read-1",True)
        observed=[result]
        def choose(name,operation=None,selection=None):
            nonlocal result
            match,=[v for v in result["choices"] if v["name"]==name and
                    (operation is None or v.get("operation")==operation)]
            key=f"read-{len(observed)+1}"
            result=reader.choose(match["id"],key,selection)
            self.assertEqual(result["state"],"read",result)
            reader.finish_delivery(key,True)
            observed.append(result)
            return result["observations"][-1]["result"]
        choose("inspect_app")
        if not known:
            choose("inspect_operation","search")
            data=choose("search",selection={"query":self.artifact["name"]})
            self.assertEqual(data["data"]["tools"][0]["release"],self.release)
            self.assertNotIn(self.artifact["source"],str(data))
        description=choose("inspect_operation","acquire_tool")
        grant,=description["inputSchema"]["properties"]["grant"]["enum"]
        offered,=[v for v in result["choices"] if v["name"]=="acquire_tool"]
        self.assertEqual(offered["contract"]["properties"]["grant"]["enum"],[grant])
        self.assertNotIn(grant,opening)
        self.assertFalse(any(grant in str(v) for v in observed[:-1]))
        with self.f.db() as db:
            before=db.execute("SELECT count(*) FROM org_peer_use WHERE resource='tools'").fetchone()[0]
        self.assertFalse(any(p["data"].get("action")=="call" and p["data"].get("tool")=="acquire_tool" for p in self.signed))
        value=choose("acquire_tool",selection=dict(grant=grant,target=self.release,purpose="Inspect selected approved method."))
        self.assertEqual(value["data"]["artifact"],self.artifact)
        self.assertEqual(value["data"]["record"]["release"],self.release)
        self.assertEqual(reader.current_results({f"read-{len(observed)}"}),{f"read-{len(observed)}"})
        self.assertEqual(len(observed),4 if known else 6)
        acquired=[p for p in self.signed if p["data"].get("action")=="call" and p["data"].get("tool")=="acquire_tool"]
        self.assertEqual(len(acquired),1)
        self.assertFalse(any(p["data"].get("tool")=="opportunities" for p in self.signed))
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use WHERE resource='tools'").fetchone()[0],
                             before+1)
        self.assertTrue(call.current() and call.observer_current())
        call.settle({"seconds":1},final=True)

    def test_long_approval_keeps_meet_reads_within_one_poll(self):
        self.agent.continuation(dict(route=self.live.cfg.live_route,effort="low",steps=41,
                                     budget_micros=100000,studio_actions=["apps"]))
        call=self.live.open("Meet")
        self.live.outside(call.ticket,state="live",seconds=0,channel="Meet")
        reader=call.native_reader()
        self.assertIsNotNone(reader)
        self.addCleanup(reader.close)
        ids=set()
        for i,name in enumerate(["catalog","inspect_app","inspect_operation"]+["search"]*4):
            choice="catalog"
            if i:
                choice,=[v["id"] for v in result["choices"] if v["name"]==name and
                         (name!="inspect_operation" or v["operation"]=="search")]
            key=f"read-{i}"
            result=reader.choose(choice,key,{"query":f"build {i}"} if name=="search" else None)
            self.assertEqual(result["state"],"read",result)
            reader.finish_delivery(key,True)
            ids.add(key)
        self.assertEqual(result["choices"],[])
        self.assertEqual(reader.choose(choice,"extra",{"query":"another build"}),{"state":"unavailable"})
        # A later response must still be able to prove all delivered results together.
        self.assertEqual(len(reader.source_checks(reader.selected_results(ids))),4)
        self.assertEqual(reader.current_results(ids),ids)
        self.assertTrue(call.current() and call.observer_current())
        self.assertEqual(self.agent.continuation()["steps"],41)
        call.settle({"seconds":1},final=True)

    def _retired_native_read_remains_spent(self,channel):
        from studio import agent_live_sdk,agent_studio_turn
        call=self.live.open(channel)
        self.live.outside(call.ticket,state="live",seconds=0,channel=channel)
        reader=call.native_reader()
        self.assertIsNotNone(reader)
        self.addCleanup(reader.close)
        relay=agent_live_sdk._Relay(call,SimpleNamespace(),None,{"studio_native"},"spent-read",native=reader)
        result=reader.choose("catalog","catalog")
        self.assertEqual(result["state"],"read")
        reader.finish_delivery("catalog",True)
        app,=[v for v in result["choices"] if v["name"]=="inspect_app"]
        result=reader.choose(app["id"],"app")
        self.assertEqual(result["state"],"read")
        reader.finish_delivery("app",True)
        describe,=[v for v in result["choices"] if v["name"]=="inspect_operation" and v.get("operation")=="acquire_tool"]
        result=reader.choose(describe["id"],"describe")
        self.assertEqual(result["state"],"read")
        reader.finish_delivery("describe",True)
        selected,=[v for v in result["choices"] if v["name"]=="acquire_tool"]
        grant,=selected["contract"]["properties"]["grant"]["enum"]
        args=dict(grant=grant,target=self.release,purpose="Inspect selected approved method.")
        with self.f.db() as db:
            before=db.execute("SELECT count(*) FROM org_peer_use WHERE resource='tools'").fetchone()[0]
        check=agent_studio_turn.recheck
        def interrupt(agent,records,*,current):
            self.assertEqual(records[0]["value"]["state"],"succeeded")
            def lost():
                raise TimeoutError("No current visit proof.")
            with self.assertRaises(TimeoutError):
                relay._check_visit(lost)
            # The next genuine signed approval restores only new work.
            self.assertTrue(relay._check_visit(call.observer_current))
            self.assertFalse(current())
            return check(agent,records,current=current)
        with patch.object(agent_studio_turn,"recheck",side_effect=interrupt) as interrupted:
            result=reader.choose(selected["id"],"retired",args)
        interrupted.assert_called_once()
        self.assertEqual(result,{"state":"unavailable"})
        reader.finish_delivery("retired",False)
        self.assertTrue(reader.current())
        self.assertEqual(len(reader.records),4)
        self.assertEqual(reader.records[-1]["call_id"],"retired")
        self.assertEqual(reader.selected_results({"retired"}),{})
        packets=len(self.signed)
        self.assertEqual(reader.choose(selected["id"],"new-id",args),{"state":"unavailable"})
        self.assertEqual(len(self.signed),packets)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use WHERE resource='tools'").fetchone()[0],before+1)
        acquired=[p for p in self.signed if p["data"].get("action")=="call" and p["data"].get("tool")=="acquire_tool"]
        self.assertEqual(len(acquired),1)
        call.settle({"seconds":1},final=True)

    def test_private_retired_native_read_remains_spent(self):
        self._retired_native_read_remains_spent("Studio call")

    def test_meet_retired_native_read_remains_spent(self):
        self._retired_native_read_remains_spent("Meet")

    def _catalog_recovers_from_cancelled_visit(self,channel,*,slots=1,lost=False):
        from time import sleep
        from studio import agent_live_sdk
        self.agent.continuation(dict(route=self.live.cfg.live_route,effort="low",steps=2*slots+1,
                                     budget_micros=100000,studio_actions=["apps"]))
        call=self.live.open(channel)
        self.live.outside(call.ticket,state="live",seconds=0,channel=channel)
        reader=call.native_reader()
        self.assertIsNotNone(reader)
        self.assertEqual(reader.limit,slots)
        self.addCleanup(reader.close)
        observer=reader.observer
        if lost:
            dropped=False
            def drop():
                nonlocal dropped
                approved=observer()
                if not dropped:
                    self.assertTrue(approved)
                    dropped=True
                    sleep(1.05)  # Existing bounded read retry excludes a slow lost response.
                    raise OSError("Lost affirmative voice observer response.")
                return approved
            reader.observer=drop
        relay=agent_live_sdk._Relay(call,SimpleNamespace(),None,{"studio_native"},"catalog-recovery",native=reader)
        packets=len(self.signed)
        if lost:
            self.assertEqual(reader.choose("catalog","retired"),{"state":"unavailable"})
            self.assertTrue(dropped)
            self.assertTrue(relay._check_visit(call.observer_current))
        else:
            exchange=wire.Connection._exchange
            local_current=reader.current
            in_check=interrupted=False
            def pause(db=None):
                nonlocal interrupted
                approved=local_current(db)
                if in_check and not interrupted:
                    self.assertTrue(approved)
                    interrupted=True
                    # Normal local grant approval just completed; the
                    # original queued visit comparison is still ahead.
                    relay._check_visit(lambda:False)
                    relay._check_visit(lambda:True)
                return approved
            def wrapped(client,channel,request,**kwargs):
                nonlocal in_check
                if channel!="apps" or request.get("action")!="catalog":
                    return exchange(client,channel,request,**kwargs)
                original=client.before_dispatch
                def during(db):
                    nonlocal in_check
                    in_check=True
                    try:
                        return original(db)
                    finally:
                        in_check=False
                client.before_dispatch=during
                return exchange(client,channel,request,**kwargs)
            with (patch.object(wire.Connection,"_exchange",new=wrapped),
                  patch.object(reader,"current",side_effect=pause)):
                self.assertEqual(reader.choose("catalog","retired"),{"state":"unavailable"})
            self.assertTrue(interrupted)
        self.assertEqual(reader.records,[])
        self.assertEqual(len(self.signed),packets)
        self.assertTrue(reader.current())
        fresh=reader.choose("catalog","fresh")
        self.assertEqual(fresh["state"],"read")
        reader.finish_delivery("fresh",True)
        self.assertEqual([r["call_id"] for r in reader.records],["fresh"])
        self.assertEqual(len(self.signed),packets+1)
        self.assertEqual(self.signed[-1]["data"]["action"],"catalog")
        call.settle({"seconds":1},final=True)

    def test_private_catalog_recovers_after_predispatch_cancel(self):
        self._catalog_recovers_from_cancelled_visit("Studio call")

    def test_meet_catalog_recovers_after_predispatch_cancel(self):
        self._catalog_recovers_from_cancelled_visit("Meet")

    def test_private_one_slot_catalog_recovers_lost_observer(self):
        self._catalog_recovers_from_cancelled_visit("Studio call",lost=True)

    def test_meet_one_slot_catalog_recovers_lost_observer(self):
        self._catalog_recovers_from_cancelled_visit("Meet",lost=True)

    def test_private_two_slot_catalog_recovers_lost_observer(self):
        self._catalog_recovers_from_cancelled_visit("Studio call",slots=2,lost=True)

    def test_meet_two_slot_catalog_recovers_lost_observer(self):
        self._catalog_recovers_from_cancelled_visit("Meet",slots=2,lost=True)

    def test_private_fresh_search(self):
        self.exercise("Studio call",False)

    def test_private_known_release(self):
        self.exercise("Studio call",True)

    def test_meet_fresh_search(self):
        self.exercise("Meet",False)

    def test_meet_known_release(self):
        self.exercise("Meet",True)

    
class RelativeReminderClock(Live):
    """Real current signed voice callback uses relative or exact absolute time."""
    def check_relative(self,channel):
        import json
        from studio import agent_reminders
        route="llama:private-reminder-clock"
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=route,private=True,payer="own",calls=12)
        self.agent.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        call=self.open(channel)
        self.outside(call.ticket,state="live",seconds=0,channel=channel)
        opening=self.now
        self.now+=120
        with patch.object(wire,"https",return_value=self.f.send):
            self.assertTrue(call.current());self.assertTrue(call.observer_current())
            tool=next(t for t in call.reminder_tools() if t["name"]=="schedule_reminder")
            self.assertIn(f"offer {opening}",tool["description"])
            args=dict(at=None,after_seconds=300,reason="Check the test runner in five minutes.")
            expected=self.now+300
            result=call.local_reminder("schedule_reminder","relative",json.dumps(args))["result"]
            self.assertEqual(result["at"],expected)
            print("SIGNED_RELATIVE_REMINDER",channel,opening,self.now,result["at"],expected,flush=True)
            self.now+=60
            self.assertEqual(call.local_reminder("schedule_reminder","relative",json.dumps(args))["result"],result)
            for changed in (dict(args,after_seconds=301),dict(at=expected,reason=args["reason"])):
                self.assertIn("error",call.local_reminder("schedule_reminder","relative",json.dumps(changed))["result"])
            absolute=self.now+600
            fixed=call.local_reminder("schedule_reminder","absolute",json.dumps(dict(at=absolute,reason="Exact deadline")))["result"]
            self.assertEqual(fixed["at"],absolute)
            for i,bad in enumerate((dict(at=absolute,after_seconds=1,reason="Ambiguous"),
                                    dict(after_seconds=0,reason="No delay"),dict(reason="Neither"))):
                self.assertIn("error",call.local_reminder("schedule_reminder",f"invalid-{i}",json.dumps(bad))["result"])
            with self.agent.store() as db:
                self.assertEqual([item["at"] for item in agent_reminders.pending(db)],[expected,absolute])
            canceled=call.local_reminder("cancel_reminder","cancel-relative",json.dumps(dict(id=result["id"])))["result"]
            self.assertEqual(canceled,dict(canceled=result["id"]))
            self.assertEqual(call.local_reminder("schedule_reminder","relative",json.dumps(args))["result"],result)
            with self.agent.store() as db:
                self.assertEqual([item["at"] for item in agent_reminders.pending(db)],[absolute])

    def test_relative_private(self): self.check_relative("Studio call")
    def test_relative_meet(self): self.check_relative("Meet")
