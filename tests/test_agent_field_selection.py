"""Real personal tools with several possible answers to the same input."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_discovery, agent_local, agent_models, agent_tools, agent_wasm
from studio.agent import Agent
from tests import test_agent_decisions as fixture


@fixture.ENGINE
class RequestedField(TestCase):
    def setUp(self):
        self.h = fixture.Decisions()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.agent = self.h.a

    def parser(self, name, label, purpose, values=("north", "west")):
        examples = [dict(input=f"{lead}{label}[{v}]{end}", output=v)
                    for (lead, end), v in zip((("a ", "!"), ("b:", "?")), values)]
        method = self.agent.synthesize(name, examples, purpose=purpose, objective=name)
        self.assertTrue(method["ok"], method)
        return method

    def run_goal(self, question, packet, *, exact=True, tool="auto", **options):
        goal = self.agent.goal(question, tool=tool, args=packet, exact=exact, **options)
        return Agent(self.agent.path).run(goal=goal, steps=3)

    def build_tools(self):
        self.parser("Compiler code", "compiler code", "Return the diagnostic code", ("E001", "E002"))
        self.parser("Target", "target", "Read hardware identifier", ("amd64", "armv7"))

    def test_requested_architecture_and_reverse_query_both_delivery_modes(self):
        self.build_tools()
        for packet in ("build 7: compiler code[E757] target[arm64].",
                       "target[arm64] compiler compiler compiler code[E757]"):
            for exact in (True, False):
                for question, expected in (("Which architecture failed?", "arm64"),
                                           ("Read the diagnostic code from this target", "E757")):
                    with self.subTest(packet=packet, exact=exact, question=question):
                        result = self.run_goal(question, packet, exact=exact)
                        self.assertEqual((result["state"], result.get("text")), ("completed", expected))
        self.assertEqual(self.run_goal("Which architecture failed?", packet, tool="Target")["text"], "arm64")

    def test_structured_choice_omits_the_unrequested_field_and_preserves_clarification(self):
        self.build_tools()
        packet = "target[arm64] compiler code[Q5]"
        for selected in ("auto", ""):
            goal = self.agent.goal("Return the arch", tool=selected, args=packet)
            self.h.reply("use:1")
            result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
            self.assertEqual(result["text"], "arm64")
            self.assertNotIn("Compiler code", str(self.h.llama.request.call_args))
        goal = self.agent.goal("Which field failed?", tool="auto", args=packet, exact=True)
        self.h.reply("clarify", "Which field should I read?")
        result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
        self.assertEqual((result["state"], result["action"]), ("help", "clarify"))
        self.assertNotIn("use:1", str(self.h.llama.request.call_args))

    def test_matching_pair_of_outputs_beats_a_join_with_the_same_vocabulary(self):
        def make(name, purpose, records):
            method = self.agent.synthesize(name, [dict(input=x, output=y) for x, y in records],
                                           purpose=purpose, objective=purpose)
            self.assertTrue(method["ok"], method)

        make("Oak", "Read lot and destination",
             [("a x~abc; y%Rome;", "abc | Rome"), ("b y%Oslo; x~qrs;", "qrs | Oslo")])
        make("Elm", "Read lot and carrier",
             [("a x~abc; z%Delta;", "abc | Delta"), ("b z%KLM; x~qrs;", "qrs | KLM")])
        make("Pine", "Combine reconciled destination with disposition for the matching lot",
             [("id=ppq; left=Oslo; right=hold;", "Oslo :: hold @ ppq"),
              ("id=jaa; left=Rome; right=pass;", "Rome :: pass @ jaa")])
        for exact in (False, True):
            goal = self.agent.goal("For fresh report the lot and destination.", tool="auto", exact=exact,
                                   text="prior x~old; y%Paris; z%Air;\nfresh z%West; y%Lima; x~vwx;")
            self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["text"], "vwx | Lima")
        result = self.run_goal("Combine reconciled destination with disposition for match.",
                               "id=vwx; left=Lima; right=go;")
        self.assertEqual(result["text"], "Lima :: go @ vwx")
        self.assertEqual(self.run_goal("Which destination?", "x~vwx; y%Lima;")["state"], "help")

    def test_no_output_evidence_does_not_dispatch_even_a_single_format_match(self):
        code = self.parser("Compiler code", "compiler code", "Return the diagnostic code")
        packet = "compiler code[Z89] target[board]."
        with patch.object(agent_models, "complete", side_effect=AssertionError("Unnecessary model call")), \
                patch.object(agent_wasm, "run", side_effect=AssertionError("Guessed an output")):
            for exact in (True, False):
                issue = self.run_goal("Which architecture failed?", packet, exact=exact)
                self.assertEqual(issue["state"], "help")
        self.assertEqual(self.agent.inspect()["checkpoints"], [])
        self.agent.replan(issue["goal"], tool=code["id"])
        self.assertEqual(self.agent.run(goal=issue["goal"], steps=3)["text"], "Z89")

    def test_private_examples_distinguish_generic_tools_before_the_six_choice_limit(self):
        tools = ("region", "colour", "shelf", "batch", "owner", "line", "unit")
        for n, field in enumerate(tools):
            self.parser(f"Reader {n}", field, "Extract one value from a record")
        packet = " ".join(f"{field}[{n + 10}]" for n, field in enumerate(reversed(tools)))
        goal = self.agent.goal("What is the region?", tool="auto", args=packet, exact=True)
        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            choices = agent_decisions._methods(db, self.agent.actor, row, packet)
            self.assertEqual([c["name"] for c in choices.values()], ["Reader 0"])
            self.assertNotIn("north", json.dumps(choices))
        self.h.reply("use:1")
        result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
        self.assertEqual(result["text"], "16")
        request = str(self.h.llama.request.call_args)
        for private in ("north", "region[16]", "Reader 4"):
            self.assertNotIn(private, request)
        self.assertEqual(self.run_goal("Read the batch.", packet)["text"], "13")

    def test_shared_language_concepts_and_different_input_labels(self):
        self.parser("Receiver", "acct", "Return the wallet from a transaction")
        self.parser("Transaction details", "tx", "Read the transaction identifier")
        packet = "transaction details tx[f12] acct[Glacier]"
        self.assertEqual(self.run_goal("Which billetera?", packet)["text"], "Glacier")
        self.assertEqual(self.run_goal("Read the transaction ID", packet)["text"], "f12")

    def test_ambiguous_fields_stay_held_regardless_of_mention_frequency(self):
        self.parser("Loading dock", "pickup", "Return the depot")
        self.parser("Delivery dock", "dropoff", "Return the depot")
        for packet in ("Loading dock dock pickup[AL] dropoff[BE]", "dropoff[BE] pickup[AL] delivery dock"):
            for question in ("Which depot?", "Which field?", "Read the pickup and dropoff"):
                with self.subTest(packet=packet, question=question):
                    self.assertEqual(self.run_goal(question, packet)["state"], "help")
        self.assertEqual(self.run_goal("Which depot?", packet, tool="Loading dock")["text"], "AL")

    def test_conflicting_labelled_examples_are_not_hidden_by_a_claim_in_the_title(self):
        self.parser("Destination", "origin", "Read the destination")
        packet = "destination[Porto] origin[Kyoto]"
        self.assertEqual(self.run_goal("Which destination?", packet)["state"], "help")
        self.parser("New reader", "destination", "Extract the destination")
        self.assertEqual(self.run_goal("Which destination?", packet)["text"], "Porto")

    def test_qualified_field_is_not_a_replacement_for_a_missing_or_retired_reader(self):
        self.parser("Billing region", "billing_region", "Read the billing region")
        packet = "region[East] billing_region[West]"
        request = "Return the region from the shipment"
        self.assertEqual(self.run_goal(request, packet)["state"], "help")
        self.assertEqual(self.run_goal("Read the billing region", packet)["text"], "West")
        reader = self.parser("Region", "region", "Read the region")
        self.assertEqual(self.run_goal(request, packet)["text"], "East")
        self.assertEqual(self.run_goal("Read a region", "a[1] " + packet)["text"], "East")
        for both in ("region and billing region", "billing region and region"):
            self.assertEqual(self.run_goal("Read the " + both, packet)["state"], "help")
        with self.agent.store(write=True) as db:
            agent_tools.withdraw(db, self.agent.actor, reader["id"], reader["version"],
                                 now=agent_local.now(), reason="Retire the general reader")
        self.assertEqual(self.run_goal(request, packet, exact=False)["state"], "help")
        goal = self.agent.goal(request, tool="auto", args=packet, exact=True)
        self.h.reply("clarify", "Which field should I read?")
        result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True)
        self.assertEqual((result["state"], result["action"]), ("help", "clarify"))
        self.assertNotIn("use:1", str(self.h.llama.request.call_args))
        self.assertEqual(self.run_goal("Read the billing_region", packet)["text"], "West")

    def test_alias_preserves_the_whole_key_after_withdrawal_and_restart(self):
        def teach(name, key, values=("D37", "S28")):
            examples = [dict(input=f"{lead} {key}[{value}]{end}", output=value)
                        for (lead, end), value in zip((("a", "!"), ("b", "?")), values)]
            reader = self.agent.synthesize(name, examples, purpose="Read the " + key, objective=name)
            self.assertTrue(reader["ok"], reader)
            return reader

        primary = teach("Primary", "order_id")
        teach("Previous", "previous_order_id")
        question = "Read the order identifier"
        packets = ("purchase order_id[F203] previous_order_id[A502]",
                   "purchase previous_order_id[A502] order_id[F203]")
        for packet in packets:
            self.assertEqual(self.run_goal(question, packet)["text"], "F203")
            self.assertEqual(self.run_goal("Read the previous order identifier", packet)["text"], "A502")
        with self.agent.store(write=True) as db:
            agent_tools.withdraw(db, self.agent.actor, primary["id"], primary["version"],
                                 now=agent_local.now(), reason="Retire the primary reader")
        self.agent = Agent(self.agent.path)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Read the previous field")):
            for packet in ("purchase previous_order_id[A502]", *packets):
                for request in (question, question + " and previous order ID",
                                "Read the previous order identifier and order identifier"):
                    self.assertEqual(self.run_goal(request, packet, exact=False)["state"], "help")
                goal = self.agent.goal(question, args=packet)
                with self.agent.store() as db:
                    row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
                    self.assertEqual(agent_decisions._methods(db, self.agent.actor, row, packet), {})
        teach("Primary", "order_id", ("K63", "M94"))
        self.assertEqual(self.run_goal(question, packet)["text"], "F203")

    def test_distinct_literal_labels_that_share_an_alias_remain_distinct(self):
        self.parser("Code", "id", "Read the ID")
        packet = "id[East] identifier[West]"
        self.assertEqual(self.run_goal("Read the identifier", packet)["state"], "help")
        self.assertEqual(self.run_goal("Read the ID", packet)["text"], "East")
        self.parser("Long form", "identifier", "Read the identifier")
        self.assertEqual(self.run_goal("Read the identifier", packet)["text"], "West")
        self.assertEqual(self.run_goal("Return the ID and identifier", packet)["state"], "help")

    def test_field_reader_skips_a_suffix_collision_even_for_an_explicit_tool(self):
        reader = self.parser("Port", "port", "Read the port")
        for key in ("home_port", "home.port", "home-port"):
            packet = f"{key}[Berlin] port[Oslo]"
            with self.subTest(key=key):
                for tool in ("auto", "Port", reader["id"]):
                    self.assertEqual(self.run_goal("Read the port", packet, tool=tool)["text"], "Oslo")
                    with patch.object(agent_wasm, "run", side_effect=AssertionError):
                        self.assertEqual(self.run_goal("Read the port", f"{key}[Berlin]", tool=tool)["state"],
                                         "help")
        for tool in ("auto", "Port"):
            packet = "port[Oslo] home_port[Berlin]"
            self.assertEqual(self.run_goal("Read the port", packet, tool=tool)["text"], "Oslo")

    def test_learned_separator_protects_a_real_match_after_a_longer_key(self):
        examples = [dict(input="a port[Tokyo]!", output="Tokyo"), dict(input="b port[Lima]?", output="Lima")]
        reader = self.agent.synthesize("Port", examples, purpose="Read the port", objective="Port")
        self.assertTrue(reader["ok"], reader)
        for tool in ("auto", "Port"):
            packet = "home_port[Berlin] port[Oslo]"
            self.assertEqual(self.run_goal("Read the port", packet, tool=tool)["text"], "Oslo")

    def test_a_target_alone_is_not_a_machine_architecture(self):
        self.parser("Target", "target", "Read the shipping target")
        packet = "target[Malta] code[30]"
        for question in ("Which architecture failed?", "Do not return the target."):
            self.assertEqual(self.run_goal(question, packet)["state"], "help")
        self.assertEqual(self.run_goal("Which shipping target?", packet)["text"], "Malta")

    def test_input_context_cannot_substitute_for_the_output(self):
        self.parser("Priority record", "zone", "Return the zone from a priority record")
        packet = "Priority record zone[NS] priority[urgent]"
        self.assertEqual(self.run_goal("What is the priority?", packet)["state"], "help")
        self.parser("Inbox", "priority", "Return the priority from a record")
        self.assertEqual(self.run_goal("Return the priority from the zone report.", packet)["text"], "urgent")
        self.assertEqual(self.run_goal("What is the zone for this priority?", packet)["text"], "NS")

    def test_wrong_output_contract_is_not_a_candidate(self):
        self.parser("Serial", "serial", "Return the serial")
        packet = "serial[42]"
        self.assertEqual(self.run_goal("Return the serial as an integer", packet)["state"], "help")
        self.assertEqual(self.run_goal("Return the serial as a string", packet)["text"], "42")


class Descriptions(TestCase):
    def test_public_descriptions_use_the_same_field_aliases_as_requests(self):
        for base, alternate in (("id", "identifier"), ("processor", "CPU"), ("pkg", "crate"),
                                ("transaction_id", "tx identifier"), ("pow", "proof of work")):
            with self.subTest(base=base):
                card = dict(id="C", name="Reader", purpose="Read the previous order " + alternate,
                            contract=dict(input="string", output="string"), operation="approved-C")
                request = dict(phase="plan", tool="auto", objective="Read the order " + alternate,
                               brief=f"order_{base}[A12] previous_order_{base}[B30]")
                self.assertEqual(agent_discovery.rank([card], request), [])
                request["objective"] = "Read the previous order " + base
                self.assertEqual([c["id"] for _, c in agent_discovery.rank([card], request)], ["C"])

    def test_ambiguous_abbreviation_does_not_choose_between_two_distinct_keys(self):
        cards = [dict(id=key, name="Reader", purpose="Read " + key,
                      contract=dict(input="string", output="string"), operation="approved-" + key)
                 for key in ("crate", "pkg")]
        request = dict(phase="plan", tool="auto", objective="Read the package", brief="pkg[R] crate[S]")
        self.assertEqual(agent_discovery.rank(cards, request), [])
        for literal in ("crate", "pkg"):
            request["objective"] = "Read " + literal
            self.assertEqual([c["id"] for _, c in agent_discovery.rank(cards, request)], [literal])

    def test_public_descriptions_respect_whole_field_names_without_private_examples(self):
        cards = [dict(id="C", name="Reader", purpose="Read the origin address",
                      contract=dict(input="string", output="string"), operation="approved-C")]
        request = dict(phase="plan", tool="auto", objective="Which address?",
                       brief="address[Milan] origin_address[Rome]")
        self.assertEqual(agent_discovery.rank(cards, request), [])
        request["objective"] = "Which origin address?"
        self.assertEqual([c["id"] for _, c in agent_discovery.rank(cards, request)], ["C"])

    def test_contributor_descriptions_stay_usable_without_private_examples(self):
        cards = [dict(id=name, name=name, purpose=purpose, contract=dict(input="string", output="string"),
                      operation="approved-" + name) for name, purpose in (
                          ("A", "Read parcel and route"), ("B", "Read parcel and cost"),
                          ("C", "Combine route with tariff for the parcel"))]
        for order in (cards, list(reversed(cards))):
            question = dict(phase="plan", tool="auto", objective="For P382 report the parcel and route.",
                            brief="P382 B B B C C")
            self.assertEqual([c["id"] for _, c in agent_discovery.rank(order, question)], ["A"])
            question["objective"] = "Which tariff?"
            self.assertEqual(agent_discovery.rank(order, question), [])
