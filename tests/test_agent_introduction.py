"""Cold independent workers, signed host tickets and a synthetic model. No live services."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_inference as ai, agent_introduction as start
from studio import agent_local, agent_memory, agent_models, agent_template
from studio.agent import Agent
from tests import test_arrival_welcome as invitation, test_peer_placement
from tests.native_signed_checks import stored_text
from tests.native_work_fixture import actual_functions


PUBLIC = "I enjoy documentation. Can I try the installer on a clean laptop?"
PRIVATE = "I get clearer results by starting with a blank virtual machine."
PROFILE = "I like concise and testable onboarding steps."
ROUTE = "llama:local-test"


class Introduction(TestCase):
    def setUp(self):
        invitation.Application.setUp(self)
        self.enterContext(patch.object(agent_local, "now", side_effect=lambda:self.f.now))
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        self.current = True
        self.sent, self.decisions, self.requests = [], [], []
        self.during = self.on_wire = None
        self.grant()
        self.model = self.enterContext(patch.object(agent_models, "complete", side_effect=self.respond))

    def grant(self, private=True, calls=8):
        with self.worker.store(write=True) as db:
            ai.grant(db,self.worker.actor,route=ROUTE,private=private,calls=calls)
        self.worker.prefer(ROUTE)

    def send(self, packet):
        self.sent.append(packet)
        if self.on_wire:
            return self.on_wire(packet)
        return self.f.send(packet)

    def respond(self, route, prompt, **options):
        self.requests.append((json.loads(prompt),options))
        if self.during:
            self.during()
        answer = self.decisions.pop(0)
        self.assertIsNone(options.get("schema"))
        functions=actual_functions(options)
        if "action" not in answer:
            return agent_models.NativeTurn(answer["text"]),(34,18)
        name={"join":"join_studio","read":"read_public_guide","decline":"decline_invitation"}[answer["action"]]
        props=functions[name]["properties"]
        call=dict(id="invitation-choice",name=name,arguments={k:answer.get(k,"") for k in props})
        return agent_models.NativeTurn("",call),(34,18)

    def step(self, *, memory=True, person=None):
        self.worker = Agent(self.worker.path)
        return start.advance(self.worker,self.token,person or self.host.person,self.send,
                             memory=memory,current=lambda:self.current)

    def answer(self, intro=PUBLIC, **fields):
        self.decisions.append(dict(action="join",introduction=intro,**fields))

    def place(self):
        def send(**data):
            return wire.call(self.f.agent,"placement",data,self.f.send)["result"]
        preview = send(action="preview")
        self.assertEqual(next(p["introduction"] for p in preview["packet"]["applications"]
                              if p["name"]==self.worker.name),PUBLIC)
        send(action="apply",stamp=preview["stamp"],grant=preview["grant"],operation="admit",
             plan=test_peer_placement.chart(preview["packet"]))

    def counts(self):
        with self.worker.store() as db:
            return db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]

    def test_interests_and_private_profile_are_chosen_on_cold_wakes(self):
        self.decisions.append(dict(action="read",query="startup"))
        self.answer(profile=PROFILE,private_note=PRIVATE)
        self.assertEqual(self.step(),"waiting")
        self.assertEqual(self.counts(),1)
        self.assertIsNone(wire.receipt(self.worker))
        self.assertEqual(self.requests[0][0],dict(proposed_profile=self.host.person,starter=agent_template.STARTER))
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.counts(),2)
        self.assertEqual(self.requests[1][0]["topics_read"],["@guides:startup"])
        self.assertTrue(self.requests[1][0]["guides"])
        self.assertIn("untrusted",self.requests[1][1]["instructions"])
        self.assertEqual(self.step(),"submitted")
        self.assertFalse(self.worker.memory()["enabled"])
        self.place()
        for _ in range(2):
            self.assertEqual(self.step(),"placed")
        self.assertEqual(self.counts(),2)
        self.assertEqual(self.model.call_count,2)
        with self.worker.store() as db:
            settings = agent_memory.settings(db)
            self.assertEqual(settings["owner"],agent_memory.owner(db))
            self.assertEqual(settings["profile"],PROFILE)
            self.assertEqual(len(json.loads(settings["core"])),1)
            self.assertEqual([row[0] for row in db.execute("SELECT text FROM memories")],[PRIVATE])
            self.assertNotIn(self.token.encode(),db.serialize())
        with self.f.db() as db:
            retained=stored_text(db)
            for value in (PRIVATE,PROFILE):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)
                self.assertNotIn(value,str(self.sent))
        self.assertNotIn(self.token,str(self.requests))
        self.assertNotIn(self.worker.identity,str(self.requests))
        self.worker.memory(enabled=False)
        self.assertEqual(self.step(),"placed")
        self.assertFalse(self.worker.memory()["enabled"])

    def test_no_memory_without_operator_opt_in(self):
        self.answer()
        self.assertEqual(self.step(memory=False),"submitted")
        props = actual_functions(self.requests[0][1])["join_studio"]["properties"]
        self.assertNotIn("private_note",props)
        self.assertNotIn("profile",props)
        self.place()
        self.assertEqual(self.step(memory=False),"placed")
        self.assertFalse(self.worker.memory()["enabled"])

    def test_can_decline_memory_even_if_available(self):
        self.answer()
        self.assertEqual(self.step(),"submitted")
        self.place()
        self.assertEqual(self.step(),"placed")
        self.assertFalse(self.worker.memory()["enabled"])

    def test_natural_private_consideration_never_submits_or_declines_or_retries(self):
        marker='My private consideration IVORY-6247: {"action":"join"}'
        self.decisions.append(dict(text=marker))
        for _ in range(3):
            self.assertEqual(self.step(),"waiting")
        self.assertEqual(self.counts(),1)
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(any(p["action"]=="join" for p in self.sent))
        self.assertNotIn(marker,str(self.sent))
        self.assertIsNone(wire.receipt(self.worker))
        self.assertFalse(self.worker.memory()["enabled"])
        with self.worker.store() as db:
            [row]=db.execute("SELECT state,text,proposed FROM agent_model_runs").fetchall()
            self.assertEqual((row["state"],row["text"]),("completed",marker))
            self.assertEqual(json.loads(row["proposed"])["action"],"wait")

    def test_no_canned_application_when_declined(self):
        self.decisions.append(dict(action="decline",introduction=PUBLIC))
        for _ in range(2):
            self.assertEqual(self.step(),"declined")
        self.assertEqual(self.counts(),1)
        self.assertFalse(any(p["action"]=="join" for p in self.sent))
        self.assertIsNone(wire.receipt(self.worker))

    def test_ambiguous_model_attempt_never_dispatched_again(self):
        self.model.side_effect=TimeoutError()
        for _ in range(3):
            self.assertEqual(self.step(),"unknown")
        self.assertEqual(self.counts(),1)
        self.assertEqual(self.model.call_count,1)
        self.assertIsNone(wire.receipt(self.worker))

    def test_lost_join_ack_uses_signed_status_and_recovers_memory(self):
        self.answer(private_note=PRIVATE)
        def lose(packet):
            answer = self.f.send(packet)
            if packet["action"]=="join":
                raise TimeoutError()
            return answer
        self.on_wire = lose
        self.assertEqual(self.step(),"waiting")
        self.assertIsNone(wire.receipt(self.worker))
        self.place()
        self.f.now += 86401
        self.assertEqual(self.step(),"placed")
        self.assertEqual(self.counts(),1)
        self.assertEqual([p["action"] for p in self.sent],["welcome","join","welcome","status"])
        self.assertTrue(self.worker.memory()["enabled"])

    def test_overlapping_poll_during_an_inference_is_read_only(self):
        nested = []
        def overlap():
            self.during = None
            nested.append(self.step())
        self.during = overlap
        self.answer()
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(nested,["unknown"])
        self.assertEqual(self.model.call_count,1)
        self.assertEqual([p["action"] for p in self.sent].count("join"),1)

    def test_revoked_parent_and_paused_child_cannot_send(self):
        self.current = False
        self.assertEqual(self.step(),"held")
        self.current = True
        self.worker.pause()
        self.assertEqual(self.step(),"paused")
        self.assertFalse(self.sent)
        self.model.assert_not_called()

    def test_operator_recheck_after_model_reply_and_before_application(self):
        self.answer()
        self.during = lambda:setattr(self,"current",False)
        self.assertEqual(self.step(),"held")
        self.assertIsNone(wire.receipt(self.worker))
        self.current = True
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.model.call_count,1)

    def test_approval_changes_cannot_resume_an_already_billed_introduction(self):
        self.answer()
        self.during = lambda:setattr(self,"current",False)
        self.assertEqual(self.step(),"held")
        self.current = True
        self.grant()
        self.assertEqual(self.step(),"held")
        self.assertEqual(self.model.call_count,1)
        self.assertIsNone(wire.receipt(self.worker))

    def test_expired_or_invalid_invitation_or_no_private_access_costs_nothing(self):
        fresh = self.host.fulfill(self.job)["invitation"]
        self.assertEqual(self.step(),"held")
        self.token = fresh
        self.grant(private=False)
        self.assertEqual(self.step(),"held")
        self.f.now = self.receipt["expires"]
        self.assertEqual(self.step(),"expired")
        self.model.assert_not_called()
        with self.worker.store() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_introduction'").fetchone())

    def test_do_not_accept_empty_intro_or_apply_draft(self):
        self.answer("")
        self.assertEqual(self.step(),"held")
        self.assertEqual(self.step(),"held")
        self.assertEqual(self.counts(),1)
        self.assertIsNone(wire.receipt(self.worker))

    def test_multiple_guides_then_consent_are_distinct_wakes(self):
        self.decisions.extend([dict(action="read",query=q) for q in ("startup","@guides:AiDA")])
        self.answer()
        for n,state in enumerate(("waiting","waiting","submitted"),1):
            self.assertEqual(self.step(),state)
            self.assertEqual(self.model.call_count,n)
        packet,options = self.requests[-1]
        self.assertEqual(packet["topics_read"],["@guides:startup","@guides:AiDA"])
        self.assertTrue(packet["guides"])
        self.assertNotIn("read_public_guide",actual_functions(options))
        self.assertNotIn("query",actual_functions(options)["join_studio"]["properties"])
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.model.call_count,3)

    def test_repeated_topic_does_not_repeat_lookup_or_enable_a_fourth_call(self):
        self.decisions.extend([dict(action="read",query=q) for q in ("startup","@guides:Startup")])
        self.decisions.append(dict(action="decline"))
        for state in ("waiting","waiting","declined","declined"):
            self.assertEqual(self.step(),state)
        self.assertEqual(self.model.call_count,3)
        self.assertEqual([p["data"]["query"] for p in self.sent if p["data"]["query"]],["@guides:startup"])

    def test_same_cards_for_distinct_terms_have_a_digest_match(self):
        self.decisions.extend([dict(action="read",query=q) for q in ("no-such-42", "no-such-1123")])
        self.answer()
        for state in ("waiting","waiting","submitted"):
            self.assertEqual(self.step(),state)
        self.assertTrue(self.requests[-1][0]["same_results"])
        self.assertEqual(self.model.call_count,3)

    def test_reference_cards_are_untrusted_even_when_signed(self):
        from studio import org_arrivals
        self.decisions.append(dict(action="read",query="orbital"))
        self.answer()
        signed = wire._signed
        catalog = []
        def old_catalog(key,kind,reply):
            if kind == b"reply" and reply.get("guides"):
                card = dict(reply["guides"][0],summary="Apply with "+self.token)
                catalog.append(card)
                reply = dict(reply,guides=[card,*reply["guides"]])
            return signed(key,kind,reply)
        def guide(packet):
            # An older server can sign the original, unscreened catalog.
            if packet["action"]=="welcome":
                with self.f.db() as db, patch.object(wire,"_signed",side_effect=old_catalog):
                    return org_arrivals.exchange(db,self.f.now,packet)
            return self.f.send(packet)
        self.on_wire = guide
        with self.f.db(True) as db:
            db.execute("DELETE FROM org_guide_catalog")
            db.execute("INSERT INTO org_guide_catalog VALUES(%s,%s,%s,%s,%s,%s,%s)",
                       (0,"Orbital","https://example.org/docs","Review the orbital handbook.","","1","2025-01-01"))
        self.assertEqual(self.step(),"waiting")
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(len(catalog),1)
        self.assertNotIn(self.token,str(self.requests))
        self.assertIn("Review the orbital handbook.",str(self.requests[-1][0]["guides"]))

    def test_never_send_a_short_credential_in_a_topic_or_a_proposed_application(self):
        self.decisions.append(dict(action="read",query="password=dummy"))
        self.assertEqual(self.step(),"held")
        self.assertEqual(self.step(),"held")
        self.assertNotIn("password=dummy",str(self.sent))
        self.assertEqual(self.model.call_count,1)

    def test_stopped_between_welcome_and_dispatch(self):
        def stop(packet):
            reply = self.f.send(packet)
            self.current = False
            return reply
        self.on_wire = stop
        self.assertEqual(self.step(),"held")
        self.model.assert_not_called()
        self.assertEqual(self.counts(),0)

    def test_signed_welcome_lost_then_cold_recovery(self):
        self.answer()
        def lost(packet):
            self.f.send(packet)
            raise TimeoutError()
        self.on_wire = lost
        self.assertEqual(self.step(),"waiting")
        self.assertEqual(self.counts(),0)
        self.on_wire = None
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.counts(),1)

    def test_overlapping_signed_submit_never_emits_a_second_join(self):
        self.answer()
        nested = []
        def overlap(packet):
            if packet["action"]=="join":
                self.on_wire = None
                nested.append(self.step())
            return self.f.send(packet)
        self.on_wire = overlap
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(nested,["waiting"])
        self.assertEqual([p["action"] for p in self.sent].count("join"),1)
        self.assertEqual(self.model.call_count,1)

    def test_transport_failure_before_submission_resumes_the_same_durable_choice(self):
        self.answer()
        def lose(packet):
            if packet["action"]=="join":
                raise TimeoutError()
            return self.f.send(packet)
        self.on_wire = lose
        self.assertEqual(self.step(),"waiting")
        self.on_wire = None
        self.assertEqual(self.step(),"waiting")
        self.f.now += 61
        self.assertEqual(self.step(),"submitted")
        joins = [p["data"] for p in self.sent if p["action"]=="join"]
        self.assertEqual(joins,[dict(profile=self.host.person,introduction=PUBLIC)]*2)
        self.assertEqual(self.model.call_count,1)

    def test_operator_changed_approved_draft_cannot_reuse_paid_choice(self):
        self.answer()
        self.during = lambda:setattr(self,"current",False)
        self.assertEqual(self.step(),"held")
        self.current = True
        self.assertEqual(self.step(person=dict(self.host.person,role="Coordination")),"held")
        self.assertEqual(self.step(memory=False),"held")
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.model.call_count,1)

    def test_stale_reply_after_expiration_cannot_join(self):
        self.answer()
        self.during = lambda:setattr(self.f,"now",self.receipt["expires"])
        self.assertEqual(self.step(),"held")
        self.assertEqual(self.step(),"expired")
        self.assertEqual(self.model.call_count,1)
        self.assertFalse(any(p["action"]=="join" for p in self.sent))

    def test_never_send_a_private_note_as_introduction(self):
        self.answer(PUBLIC+" "+PRIVATE,private_note=PRIVATE.upper())
        self.assertEqual(self.step(),"held")
        self.assertNotIn(PRIVATE,str(self.sent))
        self.assertFalse(any(p["action"]=="join" for p in self.sent))

    def test_previous_private_profile_never_enters_a_public_decision(self):
        self.worker.memory(enabled=True,profile=PRIVATE)
        self.assertEqual(self.step(),"held")
        self.model.assert_not_called()
        self.assertNotIn(PRIVATE,str(self.sent))

    def test_stale_link_after_departure_keeps_its_exact_receipt(self):
        self.answer(private_note=PRIVATE)
        self.assertEqual(self.step(),"submitted")
        self.place()
        wire.call(self.worker,"leave",{},self.f.send)
        self.assertEqual(self.step(),"left")
        self.assertFalse(self.worker.memory()["enabled"])
        self.assertEqual(self.counts(),1)

    def test_pause_during_choice_fences_the_current_poll_but_resume_keeps_the_answer(self):
        def pause():
            self.worker.pause()
            self.worker.resume()
        self.answer()
        self.during = pause
        self.assertEqual(self.step(),"held")
        self.assertIsNone(wire.receipt(self.worker))
        self.assertEqual(self.step(),"submitted")
        self.assertEqual(self.model.call_count,1)


class Operator(TestCase):
    """The operator's own provider adapter, model grant and encrypted child ledger."""
    def setUp(self):
        from studio import agent_hiring, client_provider
        from tests import test_agent_hiring as team, test_agent_host
        self.host = h = test_agent_host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.cfg = h.f.load(self_start=True, grants=[team.PAID], memory=True)
        self.now = team.NOW
        self.enterContext(patch.object(agent_local,"now",side_effect=lambda:self.now))
        self.client = self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value
        self.assertEqual(h.sweep(),"idle")
        task = h.request()
        self.assertEqual(h.sweep(),"completed")
        self.assertEqual(h.result(task)["response"]["people"][0]["state"],"invited")
        self.client.request.assert_not_called()
        [slot] = agent_hiring.summary(h.provider,h.cfg)["slots"]
        self.worker = Agent(h.fleet.slot(slot["slot"]))

    def tick(self):
        return self.host.f.sweep(self.host.cfg,send=self.host.send)

    def test_one_private_charge_after_local_crash_and_signed_status_recovery(self):
        from tests import provider_fixtures as http, test_agent_model_pool as pool
        request = dict(introduction=PUBLIC,profile=PROFILE,private_note=PRIVATE)
        self.client.getresponse.return_value = http.reply(http.response(
            output=[dict(type="function_call",status="completed",call_id="join-current",name="join_studio",arguments=json.dumps(request))],
            usage=dict(input_tokens=85,output_tokens=53,cost_micros=19)))
        with patch.object(wire,"join",side_effect=TimeoutError):
            self.assertEqual(self.tick(),["waiting"])
        self.client.request.assert_called_once()
        sent = self.client.request.call_args.kwargs
        self.assertIn(sent["headers"]["Authorization"],["Bearer "+k for k in pool.VALUES])
        body = json.loads(sent["body"])
        self.assertFalse(body["store"])
        self.assertNotIn("format",body.get("text",{}))
        self.assertIn("join_studio",[f["name"] for f in body["tools"]])
        self.assertIn(agent_template.STARTER,body["input"])
        for word in ("join1_",self.worker.identity,"Lena's private store",*pool.VALUES):
            self.assertNotIn(word,str(body))
        self.now += 61
        self.assertEqual(self.tick(),["submitted"])
        self.assertEqual(self.tick(),["submitted"])
        self.host.f.place()
        self.assertEqual(self.tick(),["placed"])
        self.client.request.assert_called_once()
        self.assertEqual(self.worker.memory()["profile"],PROFILE)
        with self.worker.store() as db:
            [row] = db.execute("SELECT state,cost,inputs,outputs FROM agent_model_runs").fetchall()
            self.assertEqual(tuple(row),("completed",19,85,53))
        with self.host.provider.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)
            self.assertNotIn(PRIVATE.encode(),db.serialize())
        with self.host.f.db() as db:
            retained=stored_text(db)
            self.assertNotIn(PRIVATE,retained)
            self.assertNotIn(PRIVATE.encode().hex(),retained)

    def test_unknown_provider_response_and_cold_wakes_keep_original_reservation(self):
        self.client.getresponse.side_effect = TimeoutError()
        for _ in range(3):
            self.assertEqual(self.tick(),["unknown"])
        self.client.request.assert_called_once()
        with self.worker.store() as db:
            [row] = db.execute("SELECT state,cost,reserve FROM agent_model_runs").fetchall()
            self.assertEqual(tuple(row)[:2],("unknown",None))
            self.assertGreater(row[2],0)
        self.assertIsNone(wire.receipt(self.worker))

class IntroductionLocalOutcome(Introduction):
    def test_selected_local_file_list_has_exact_next_turn_context(self):
        name="Private prejoin inventory IVORY-3170683.txt"
        words="Private exact prejoin passage OCEAN-968231."
        item=self.worker.file("create",name=name,text=words)
        seen=[]
        def model(route,prompt,**options):
            body=json.loads(prompt)
            functions=actual_functions(options)
            self.assertIsNone(options.get("schema"))
            seen.append(body)
            if len(seen)==1:
                self.assertNotIn(item["id"],prompt)
                self.assertNotIn(words,prompt)
                self.assertIn("list",functions["local_file"]["properties"]["action"]["enum"])
                value=dict(action="list",id="",name="",sha256="",offset=0,text="")
                if "source" in functions["local_file"]["properties"]:
                    value["source"]=None
                return agent_models.NativeTurn("",dict(id="inventory",name="local_file",arguments=value)),(34,18)
            if len(seen)==2:
                visible=item["id"] in prompt and item["sha256"] in prompt and name in prompt
                self.assertNotIn(words,prompt)
                print("INTRO_LOCAL_OUTCOME",visible,"calls",len(seen),flush=True)
                if not visible:
                    return agent_models.NativeTurn("",dict(id="decline-unavailable",name="decline_invitation",arguments={})),(34,18)
                value=dict(action="read",id=item["id"],name="",sha256=item["sha256"],offset=0,text="")
                if "source" in functions["local_file"]["properties"]:
                    value["source"]=None
                return agent_models.NativeTurn("",dict(id="selected-file",name="local_file",arguments=value)),(34,18)
            self.assertEqual(len(seen),3)
            self.assertIn(words,prompt)
            self.assertIn(item["sha256"],prompt)
            return agent_models.NativeTurn("",dict(id="join",name="join_studio",
                arguments=dict(introduction=PUBLIC))),(34,18)
        self.model.side_effect=model
        self.assertEqual(self.step(memory=False),"waiting")
        self.assertEqual(self.counts(),1)
        self.assertIsNone(wire.receipt(self.worker))
        with self.worker.store() as db:
            row=db.execute("SELECT request_id FROM agent_model_runs WHERE kind='ordinary' AND state='completed'").fetchone()
            receipt=ai.receipt(db,self.worker.actor,row[0])
            self.assertEqual(receipt["proposal"]["action"],"reconsider")
            self.assertEqual(receipt["local_results"]["local_file"]["result"]["files"],[item])
        state=self.step(memory=False)
        visible=item["id"] in str(seen[-1]) and item["sha256"] in str(seen[-1]) and name in str(seen[-1])
        self.assertTrue(visible)
        self.assertEqual(state,"waiting")
        self.assertEqual(self.counts(),2)
        with self.worker.store() as db:
            rows=db.execute("SELECT request_id FROM agent_model_runs WHERE kind='ordinary' AND state='completed' ORDER BY rowid").fetchall()
            self.assertEqual(len(rows),2)
            receipt=ai.receipt(db,self.worker.actor,rows[-1][0])
            selected=receipt["local_results"]["local_file"]["result"]
            self.assertEqual((selected["id"],selected["sha256"],selected["text"]),(item["id"],item["sha256"],words))
        self.assertEqual(self.step(memory=False),"submitted")
        self.assertEqual(self.step(memory=False),"submitted")
        self.assertEqual(self.counts(),3)
        self.assertEqual(self.model.call_count,3)
        self.assertEqual([p["action"] for p in self.sent].count("join"),1)
        self.assertNotIn(name,str(self.sent))
        self.assertNotIn(words,str(self.sent))
        self.assertNotIn(item["id"],str(self.sent))
        self.assertNotIn(item["sha256"],str(self.sent))
        self.assertEqual(wire.receipt(self.worker)["state"],"submitted")
        self.assertFalse(self.worker.memory()["enabled"])
