"""Signed task and placement journeys with a disposable, unhosted founder."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_arrival, agent_models, agent_peers, agent_placement, org_arrivals
from studio import org_peer_placement, org_shared_work, org_store
from studio.agent import Agent
from studio.agent_store import digest, encode
from tests import test_peer_placement as setup
from tests.independent_fixtures import current, place


def member(packet, name="Bo"):
    return next(row for row in packet["applications"] if row["name"] == name)


class StandingRoles(TestCase):
    def setUp(self):
        self.p = p = setup.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.by = {name: agent_peers.Client(p.submit(name), p.exchange) for name in ("Ada", "Bo", "Cal")}
        self.by["Aster"] = agent_peers.Client(p.agent, p.exchange)

        def start(packet):
            a, b, c = [member(packet, n)["application"] for n in ("Ada", "Bo", "Cal")]
            return dict(placements=[place(a, sector="engineering", rank="manager", role="Lead"),
                                    place(b, a, "engineering"), place(c)])

        p.call(p.decision(policy=start))
        self.by["Ada"]._tag = self.by["Bo"]._tag = "a"*64
        self.by["Cal"]._tag = "c"*64
        self.ids = {name: person.sync()["actor"] for name, person in self.by.items()}
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.packets = []

    def post(self, name="Bo", kind="opportunity", body="No post contents in a chart.", **data):
        client = self.by[name]
        if kind == "opportunity":
            data.update(expected="Two example outcomes")
        if kind == "contribution":
            data.update(source="Example", format="note")
        item = dict(kind=kind, title="Unrelated subject line", body=body, **data)
        return client.publish(item, grant=client.sync()["grant"], operation=str(len(self.p.sent)))["id"]

    def act(self, target, step, body, *, name="Bo", person=""):
        client = self.by[name]
        grant = client.sync()["grant"]
        task = client.task_history(target, grant=grant)["task"]
        return client.task(target, step, grant=grant, operation=str(len(self.p.sent)),
                           member=self.ids[person] if person else "", stamp=task["stamp"], body=body)

    def preview(self):
        return self.p.call(dict(action="preview", standing=True))

    def wake(self, policy=None, send=None):
        def answer(route, prompt, **kw):
            self.assertLessEqual(len(prompt.encode()), 64000)
            packet = json.loads(prompt)
            self.packets.append(packet)
            plan = list(current(packet).values()) if not policy else policy(packet)
            return json.dumps(dict(placements=plan)), (20, 35)
        self.model.side_effect = answer
        return agent_placement.idle(Agent(self.p.agent.path), send or self.p.exchange)

    def test_signed_approval_and_requested_revision_inform_choices_without_granting_a_role(self):
        approved, rejected = self.post(), self.post()
        proof = self.post(kind="contribution", target=approved)
        self.act(approved, "approve", "Both samples useful.", name="Ada", person="Bo")
        self.post(kind="contribution", target=rejected)
        self.assertRaises(ValueError, self.act, rejected, "approve", "I approve.", person="Bo")
        self.assertRaises(ValueError, self.act, rejected, "approve", "Not my report.", name="Cal", person="Bo")
        self.act(rejected, "changes", "Explain the missing second example.", name="Ada", person="Bo")
        self.post("Ada", "evidence", target=proof, result="pass", receipt=digest("ok"), sample=digest("case"))
        self.act(approved, "interest", "Quisiera trabajar en documentación.")
        self.p.approve(review=True, calls=2)
        with self.p.db() as db:
            before = org_store.member(db, self.ids["Bo"])
            self.assertEqual((before["rank"], before["parent_id"]), ("staff", self.ids["Ada"]))

        def choose(packet):
            people = current(packet)
            facts = member(packet)["evidence"]
            self.assertEqual(facts["task_work"], dict(
                approved=1, changes_requested=1, pending=1, interest="Quisiera trabajar en documentación.",
                interest_task=f"peer:{approved}",
                review=dict(manager=people["Ada"]["application"], step="changes",
                            body="Explain the missing second example.")))
            self.assertEqual(facts["peer_work"], dict(contributions=2, checked=0, contested=0, used=0, adopters=0))
            self.assertEqual(facts["reputation"], 0)
            for value in ("No post contents", "Unrelated subject", "Both samples", *self.ids.values()):
                if value != "coordinator":
                    self.assertNotIn(value, encode(packet))
            people["Bo"] = place(people["Bo"]["application"], role="Documentation researcher")
            return list(people.values())

        self.assertEqual(self.wake(choose), "ready")
        self.assertEqual(self.wake(), "idle")
        instructions = self.model.call_args.kwargs["instructions"]
        for phrase in ("Keep established teams", "dedicated reports", "oversee shared work", "handoffs first"):
            self.assertIn(phrase, instructions)
        with self.p.db() as db:
            who = org_store.member(db, self.ids["Bo"])
            self.assertEqual((who["rank"], who["parent_id"], who["role"]),
                             ("staff", "coordinator", "Documentation researcher"))
            self.assertFalse(org_store.settings(db)["enabled"])
            for table in ("org_turns", "org_milestones", "org_reasoning"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table).fetchone())
        self.assertNotIn("task_work", member(self.preview()["packet"])["evidence"])

    def test_past_public_receipts_survive_promotion_without_current_credit(self):
        target = self.post("Cal")
        output = self.post(kind="contribution", target=target)
        check = self.post("Cal", "evidence", target=output, result="pass", receipt=digest("prior"), sample=digest("case"))
        use = self.post("Cal", "evidence", target=output, result="used", receipt=digest("reuse"), sample=digest("fresh"),
                        validation=digest("prior"))
        review = self.act(target, "approve", "Public review wording stays out of placement history.", name="Ada", person="Bo")
        private = self.post(audience="team", body="Private team body.")
        private_output = self.post(kind="contribution", target=private, body="Private contribution.")
        private_review = self.act(private, "approve", "Private approval.", name="Ada", person="Bo")
        before = member(self.preview()["packet"])["evidence"]
        self.assertNotIn("past_public_work", before)
        self.assertEqual(before["peer_work"]["used"], 1)
        self.assertEqual(before["task_work"]["approved"], 2)
        def promote(packet):
            plan=current(packet)
            plan["Bo"] = place(plan["Bo"]["application"],rank="manager",role="Release manager")
            return dict(placements=list(plan.values()))
        self.assertEqual(self.p.call(self.p.decision("promote",promote))["changed"],1)
        view=self.preview()
        facts=member(view["packet"])["evidence"]
        past=facts["past_public_work"]
        self.assertTrue(all(row["status"]=="held" for row in past))
        self.assertEqual({row.get("record") for row in past if "record" in row},{check,use})
        self.assertEqual([row["event"] for row in past if "event" in row],[review["id"]])
        self.assertNotIn(private_output,{row.get("record") for row in past})
        self.assertNotIn(private_review["id"],{row.get("event") for row in past})
        self.assertNotIn("review wording", encode(past))
        self.assertNotIn("Private", encode(past))
        self.assertNotIn("task_work",facts)
        self.assertNotIn("peer_work",facts)
        board={r["id"]:r for r in self.by["Bo"].sync()["records"]}
        self.assertEqual(board[output]["state"],"held")
        self.assertFalse(board[output]["recommended"])
        self.assertEqual((board[output]["checks"],board[output]["uses"]),(0,0))
        with self.assertRaises(ValueError):
            self.by["Bo"].fetch(output,grant=self.by["Bo"].sync()["grant"])
        self.assertFalse(view["notices"])

    def test_moved_validator_retains_public_use_receipt_not_current_recommendation(self):
        target=self.post()
        output=self.post(kind="contribution",target=target)
        check=self.post("Cal","evidence",target=output,result="pass",receipt=digest("old check"),sample=digest("case"))
        use=self.post("Cal","evidence",target=output,result="used",receipt=digest("old use"),sample=digest("use"),
                      validation=digest("old check"))
        self.assertEqual(member(self.preview()["packet"])["evidence"]["peer_work"]["used"],1)
        def move(packet):
            plan=current(packet)
            plan["Cal"]["role"]="New assignment"
            return dict(placements=list(plan.values()))
        self.p.call(self.p.decision("move-validator",move))
        facts=member(self.preview()["packet"])["evidence"]
        self.assertEqual(facts["peer_work"],dict(contributions=1,checked=0,used=0,contested=0,adopters=0))
        self.assertEqual({r["record"]:r["status"] for r in facts["past_public_work"]},{check:"held",use:"held"})
        record=self.by["Bo"].fetch(output,grant=self.by["Bo"].sync()["grant"])["record"]
        self.assertFalse(record["recommended"])
        self.assertEqual((record["checks"],record["uses"]),(0,0))

    def test_withdrawn_public_approval_is_history_not_current_judgment(self):
        target=self.post("Cal")
        output=self.post(kind="contribution",target=target)
        review=self.act(target,"approve","Original approval.",name="Ada",person="Bo")
        bo=self.by["Bo"]
        bo.withdraw(output,grant=bo.sync()["grant"],operation="withdraw-public")
        facts=member(self.preview()["packet"])["evidence"]
        self.assertNotIn("task_work",facts)
        self.assertEqual({r.get("event"):r["status"] for r in facts["past_public_work"] if "event" in r},
                         {review["id"]:"withdrawn"})
        self.assertIn(output,{r.get("record") for r in facts["past_public_work"] if r["status"]=="withdrawn"})

    def test_only_fresh_requests_and_manager_results_use_the_same_personal_cap(self):
        self.p.approve(review=True, calls=4)
        self.assertEqual(self.wake(), "ready")
        target = self.post()
        self.post(kind="record", target=target)
        self.assertEqual(self.wake(), "idle")
        self.act(target, "volunteer", "I can verify the guide.")
        self.assertEqual(self.wake(), "idle")
        pinned = self.preview()["stamp"]
        for n in range(17):
            self.act(target, "update", f"Routine progress {n}.")
        self.assertEqual(self.preview()["stamp"], pinned)
        self.assertEqual(self.wake(), "idle")
        self.act(target, "interest", "Release editor")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(member(self.packets[-1])["evidence"]["task_work"],
                         dict(interest="Release editor", interest_task=f"peer:{target}",
                              volunteer="I can verify the guide.", pending=1))
        other = self.post()
        self.act(other, "interest", "RELEASE   editor")
        self.act(target, "submit", "My work is ready.")
        self.assertEqual(self.wake(), "ready")
        facts = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual((facts["interest"], facts["interest_task"]),
                         ("RELEASE   editor", f"peer:{other}"))
        self.assertEqual(self.wake(), "idle")
        self.act(target, "approve", "The two examples work.", name="Ada", person="Bo")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(member(self.packets[-1])["evidence"]["task_work"]["approved"], 1)
        self.act(self.post(), "interest", "I would like a different job.")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 4)
        self.assertEqual(agent_placement.status(self.p.agent, "review")["calls"], 4)

    def test_same_interest_words_on_distinct_opportunities_are_fresh_requests(self):
        self.p.approve(review=True, calls=4)
        self.assertEqual(self.wake(), "ready")
        bo = self.by["Bo"]
        first, second = self.post(), self.post()
        text = "I would like to help this team."
        grant = bo.sync()["grant"]
        stamp = bo.task_history(first, grant=grant)["task"]["stamp"]
        options = dict(grant=grant, operation="same-interest-replay", stamp=stamp, body=text)
        receipt = bo.task(first, "interest", **options)
        self.assertEqual(self.wake(), "ready")
        facts = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual((facts["interest"], facts["interest_task"]), (text, f"peer:{first}"))
        original, = self.preview()["notices"]
        self.assertEqual(original[0], receipt["id"])
        # Same signed action replay stays the same event, even after review.
        self.assertEqual(bo.task(first, "interest", **options)["id"], receipt["id"])
        self.assertEqual(self.wake(), "idle")
        self.assertNotIn("interest", bo.task_history(first, grant=grant)["task"]["offers"])
        new = self.act(second, "interest", text)
        current_notice, = self.preview()["notices"]
        self.assertEqual(current_notice[0], new["id"])
        self.assertNotEqual(current_notice[1], original[1])
        self.assertEqual(self.wake(), "ready")
        facts = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual((facts["interest"], facts["interest_task"]), (text, f"peer:{second}"))
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(agent_placement.status(self.p.agent, "review")["calls"], 3)

    def test_repeated_judgment_on_same_work_and_old_interest_resurfacing_stay_idle(self):
        a, b = self.post(), self.post()
        self.act(a, "interest", "First request")
        self.act(b, "interest", "More recent request")
        self.act(a, "volunteer", "I can check.")
        self.act(a, "submit", "Two sample cases")
        self.act(a, "changes", "Add missing results", name="Ada", person="Bo")
        self.p.approve(review=True, calls=3)
        self.assertEqual(self.wake(), "ready")
        signals = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual(signals["interest"], "More recent request")
        self.assertNotIn("volunteer", signals)
        bo = self.by["Bo"]
        bo.close(b, grant=bo.sync()["grant"], operation="close")
        self.assertEqual(self.wake(), "idle")
        self.act(a, "submit", "Two sample cases")
        self.act(a, "changes", "The results are still missing.", name="Ada", person="Bo")
        self.assertEqual(self.wake(), "idle")
        self.act(a, "submit", "Second case returned an error")
        self.act(a, "approve", "Confirmed the error.", name="Ada", person="Bo")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.model.call_count, 2)

    def judgment(self, result, *, target=None, step="changes", audience="studio"):
        if target is None:
            target = self.post(audience=audience)
            self.act(target, "volunteer", "I can check this.")
        self.act(target, "submit", result)
        self.act(target, step, "Checked both." if step == "approve" else "Please add a case.",
                 name="Ada", person="Bo")
        return target

    def test_a_repeat_cannot_mask_another_task_in_either_order(self):
        self.p.approve(review=True, calls=3)
        a = self.judgment("First result.")
        self.assertEqual(self.wake(), "ready")
        self.judgment("Second result.", step="approve")
        self.judgment("First result.", target=a)
        self.assertEqual([self.wake(), self.wake()], ["ready", "idle"])
        task = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual((task["approved"], task["changes_requested"], task["review"]["step"]),
                         (1, 1, "changes"))
        self.judgment("First result.", target=a)
        self.judgment("Third result.", step="approve")
        self.assertEqual([self.wake(), self.wake()], ["completed", "idle"])
        self.assertEqual(self.model.call_count, 3)

    def test_recovery_remembers_every_judgment_even_when_a_different_one_is_quoted(self):
        self.p.approve(review=True, calls=3)
        first, second = self.judgment("A"), self.judgment("B")

        def lose(request):
            result = self.p.exchange(request)
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return result

        self.assertRaises(TimeoutError, self.wake, send=lose)
        self.judgment("A", target=first)
        self.assertEqual([self.wake(), self.wake()], ["ready", "idle"])
        self.judgment("B", target=second)
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(agent_placement.status(self.p.agent, "review")["calls"], 1)
        self.judgment("A revised", target=first)
        self.judgment("B", target=second)
        self.assertEqual([self.wake(), self.wake()], ["ready", "idle"])
        self.assertEqual(self.model.call_count, 2)

    def test_supervised_team_judgments_are_checked_individually_without_sending_text(self):
        self.p.approve(review=True, calls=3)
        a = self.judgment("Team experiment", audience="team")
        self.assertEqual(self.wake(), "ready")
        self.judgment("Another team experiment", audience="team")
        self.judgment("Team experiment", target=a)
        self.assertEqual([self.wake(), self.wake()], ["ready", "idle"])
        task = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual(task, dict(changes_requested=2, pending=2))
        self.assertNotIn("Please add a case.", encode(self.packets[-1]))

    def review_choice(self, action, *, apply=None, send=None):
        def answer(route, prompt, **kw):
            packet=json.loads(prompt)
            self.packets.append(packet)
            self.assertLessEqual(len(prompt.encode()),64000)
            offered=actual_functions(kw)
            if action=="wait":
                self.assertNotIn("wait",offered)
                return agent_models.NativeTurn("No chart change now."),(20,35)
            if action=="apply":
                schema=offered["place_members"]
                result=dict(placements=apply(packet) if apply else [])
                if "partial" in schema["required"]:
                    result["partial"]=True
                return agent_models.NativeTurn("",dict(id="review-apply",name="place_members",arguments=result)),(20,35)
            self.assertIn(action,offered["open_placement_page"]["properties"]["position"]["enum"])
            return agent_models.NativeTurn("",dict(id="review-page",name="open_placement_page",arguments=dict(position=action))),(20,35)
        self.model.side_effect=answer
        return agent_placement.idle(Agent(self.p.agent.path),send or self.p.exchange)

    def placement_requests(self):
        return [packet["data"] for packet in self.p.sent if packet["action"]=="placement"]

    def seen_review_markers(self):
        with self.p.agent.store() as db:
            return {r[0] for r in db.execute("SELECT marker FROM peer_placement_seen WHERE operation='review'")}

    @patch.object(org_peer_placement, "_NOTICE_PAGE", 1)
    def test_explicit_notice_navigation_does_not_ack_unreviewed_pages_or_mutate(self):
        for result in ("A","B","C"):
            self.judgment(result)
        first=self.preview()
        self.assertEqual(first["notice_summary"]["count"],3)
        second=self.by["Aster"].placement_notices(first,first["more"])
        third=self.by["Aster"].placement_notices(first,second["more"])
        self.p.approve(review=True,calls=4)
        self.p.sent.clear()
        self.assertEqual(self.review_choice("notices-next"),"ready")
        self.assertEqual([r["action"] for r in self.placement_requests()],["preview"])
        self.assertEqual(self.seen_review_markers(),set())
        self.p.sent.clear()
        self.assertEqual(self.review_choice("apply",apply=lambda p:list(current(p).values())),"ready")
        requests=self.placement_requests()
        self.assertEqual([r["action"] for r in requests],["preview","notices","apply"])
        self.assertEqual((requests[1]["start"],requests[1]["stamp"],requests[2]["stamp"]),
                         (first["more"],first["stamp"],first["stamp"]))
        self.assertEqual(self.seen_review_markers(),{second["notices"][0][1]})
        self.assertNotIn(first["notices"][0][1],self.seen_review_markers())
        self.assertNotIn(third["notices"][0][1],self.seen_review_markers())
        self.assertEqual(self.review_choice("wait"),"ready")
        count=self.model.call_count
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,count)
        self.assertEqual(self.seen_review_markers(),{second["notices"][0][1]})

    @patch.object(org_peer_placement, "_NOTICE_PAGE", 1)
    def test_selected_notice_page_rechecks_original_stamp_without_auto_walk_or_charge(self):
        self.p.approve(review=True,calls=4)
        self.judgment("A")
        self.assertEqual(self.wake(),"ready")
        self.judgment("B")
        self.judgment("C")
        self.assertEqual(self.review_choice("notices-next"),"ready")
        seen=self.seen_review_markers()
        count=self.model.call_count
        def interrupt(request):
            if request["action"]=="placement" and request["data"]["action"]=="notices":
                self.judgment("D")
            return self.p.exchange(request)
        self.assertEqual(self.wake(send=interrupt),"held")
        self.assertEqual(self.model.call_count,count)
        self.assertEqual(self.seen_review_markers(),seen)
        self.p.sent.clear()
        self.assertEqual(self.review_choice("notices-next"),"ready")
        self.assertEqual([r["action"] for r in self.placement_requests()],["preview"])

    @patch("studio.org_formation.PLACEMENT_BATCH", 2)
    def test_model_deliberately_browses_current_managers_while_retaining_pending_window(self):
        self.p.submit("Delta")
        self.p.submit("Epsilon")
        self.p.approve(review=True,calls=3)
        self.p.sent.clear()
        self.assertEqual(self.review_choice("current-next"),"ready")
        first=self.packets[-1]["rules"]["chart"]
        self.assertEqual([r["action"] for r in self.placement_requests()],["preview"])
        self.assertEqual(self.seen_review_markers(),set())
        self.p.sent.clear()
        def choose(packet):
            chart=packet["rules"]["chart"]
            self.assertEqual((chart["pending"]["start"],chart["current"]["start"]),
                             (first["pending"]["start"],first["current"]["next"]))
            candidate,=[r for r in packet["applications"] if not r["current"]]
            return [place(candidate["application"])]
        self.assertEqual(self.review_choice("apply",apply=choose),"ready")
        reads=self.placement_requests()
        self.assertEqual([r["action"] for r in reads],["preview","chart","apply"])
        self.assertEqual(reads[1]["stamp"],reads[2]["stamp"])
        self.assertTrue(reads[2]["plan"]["partial"])
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],1)

    @patch("studio.org_formation.PLACEMENT_BATCH", 2)
    def test_changed_chart_never_rebinds_saved_window_to_new_people(self):
        self.p.submit("Delta")
        self.p.approve(review=True,calls=4)
        self.assertEqual(self.review_choice("current-next"),"ready")
        self.p.submit("Epsilon")
        self.p.sent.clear()
        self.assertEqual(self.review_choice("wait"),"ready")
        self.assertEqual([r["action"] for r in self.placement_requests()],["preview"])
        self.assertEqual(self.packets[-1]["rules"]["chart"]["current"]["start"],0)
        count=self.model.call_count
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,count)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],2)

    def test_plain_intake_never_sends_requests_or_feedback_and_legacy_approval_is_not_expanded(self):
        target = self.post()
        self.act(target, "interest", "Private to opted-in reviews.")
        self.post(kind="contribution", target=target)
        self.act(target, "approve", "Body of manager note.", name="Ada", person="Bo")
        self.assertEqual(member(self.p.preview()["packet"])["evidence"]["task_work"], {"approved": 1})
        self.p.approve(calls=2)
        self.assertEqual(self.wake(), "idle")
        self.p.submit("Delta")
        self.assertEqual(self.wake(lambda p: [*current(p).values(), place(member(p, "Delta")["application"])]),
                         "ready")
        agent_placement.status(self.p.agent, "review", stop=True)
        self.p.approve("old", review=True, calls=2)
        # Seed the exact pre-upgrade personal approval shape, with no standing consent.
        with self.p.agent.store(write=True) as db:
            terms = json.loads(db.execute("SELECT approval FROM peer_placement WHERE operation='old'").fetchone()[0])
            terms.pop("standing")
            db.execute("UPDATE peer_placement SET approval=? WHERE operation='old'", (encode(terms),))
        self.p.approve("old", review=True, calls=2)
        self.assertFalse(agent_placement.status(self.p.agent, "old")["standing"])
        self.assertEqual(self.wake(), "ready")
        self.act(self.post(), "interest", "An updated request.")
        self.assertEqual(self.wake(), "idle")
        for packet in self.packets:
            self.assertEqual(member(packet)["evidence"]["task_work"], {"approved": 1})

    def test_team_only_interests_and_ad_hoc_posts_do_not_enter_a_public_review(self):
        target = self.post(audience="team")
        self.act(target, "interest", "Team limited interest")
        self.act(target, "volunteer", "Team limited offer")
        self.post(kind="record", body="An unverified role request.")
        self.p.approve(review=True, calls=2)
        self.assertEqual(self.wake(), "ready")
        self.assertNotIn("Team limited", encode(self.packets[-1]))
        self.assertNotIn("unverified role request", encode(self.packets[-1]))
        self.act(self.post(audience="team"), "interest", "New internal request")
        self.assertEqual(self.wake(), "idle")
        self.act(target, "submit", "Team limited output")
        self.act(target, "approve", "Team limited approval", name="Ada", person="Bo")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(member(self.packets[-1])["evidence"]["task_work"], {"approved": 1})
        self.assertNotIn("Team limited", encode(self.packets[-1]))
        self.assertRaises(ValueError, self.p.call, dict(action="preview", standing=True), self.by["Ada"].agent)
        self.assertRaises(ValueError, self.p.call, dict(action="preview", standing=1))

    def test_rejected_output_loses_approval_while_unrelated_proof_keeps_its_weight(self):
        target, other = self.post(), self.post()
        output = self.post(kind="contribution", target=target)
        good = self.post(kind="contribution", target=other)
        self.act(target, "approve", "I checked the output.", name="Ada", person="Bo")
        self.post("Cal", "evidence", target=good, result="pass", receipt=digest("ok"), sample=digest("other"))
        self.p.approve(review=True, calls=2)
        self.assertEqual(self.wake(), "ready")
        self.post("Cal", "evidence", target=output, result="rejected", receipt=digest("no"), sample=digest("test"))
        self.assertEqual(self.wake(), "idle")
        facts = member(self.preview()["packet"])["evidence"]
        self.assertNotIn("approved", facts["task_work"])
        self.assertEqual(facts["peer_work"], dict(contributions=2, checked=1, contested=1, used=0, adopters=0))
        self.act(target, "changes", "Check the second case.", name="Ada", person="Bo")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(member(self.packets[-1])["evidence"]["task_work"]["changes_requested"], 1)

    def test_changing_objective_hides_former_requests_and_invalidates_unspent_reviews(self):
        self.p.approve(review=True, calls=2)
        self.assertEqual(self.wake(), "ready")
        self.act(self.post(), "interest", "Move to development")
        with self.p.db() as db:
            org_shared_work.change(db, self.p.now, "Support a different product", True)
        self.assertNotIn("task_work", member(self.preview()["packet"])["evidence"])
        self.assertEqual(self.wake(), "held")
        self.p.share(True)
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 1)

    def test_closed_work_retains_supported_reviews_without_replaying_expired_offers(self):
        self.p.approve(review=True, calls=3)
        self.assertEqual(self.wake(), "ready")
        target = self.post("Cal")
        self.act(target, "interest", "Help with reports.")
        self.act(target, "volunteer", "I can edit.")
        result = self.post(kind="contribution", target=target)
        self.act(target, "approve", "Two examples confirmed.", name="Ada", person="Bo")
        cal, bo = self.by["Cal"], self.by["Bo"]
        cal.close(target, grant=cal.sync()["grant"], operation="done")
        self.assertEqual(self.wake(), "ready")
        signals = member(self.packets[-1])["evidence"]["task_work"]
        self.assertEqual(set(signals), {"approved", "review"})
        self.assertEqual(signals["review"]["body"], "Two examples confirmed.")
        bo.withdraw(result, grant=bo.sync()["grant"], operation="obsolete")
        self.assertNotIn("task_work", member(self.preview()["packet"])["evidence"])
        self.assertEqual(self.wake(), "idle")

    def test_reassigning_closed_opportunity_creator_does_not_pass_on_the_old_judgment(self):
        target = self.post("Cal")
        self.post(kind="contribution", target=target)
        self.act(target, "changes", "Please correct the wording.", name="Ada", person="Bo")
        cal = self.by["Cal"]
        cal.close(target, grant=cal.sync()["grant"], operation="done")
        task = member(self.preview()["packet"])["evidence"]["task_work"]
        self.assertEqual(task["changes_requested"], 1)
        self.assertNotIn("pending", task)

        def move(packet):
            plan = current(packet)
            plan["Cal"]["role"] = "New role"
            return dict(placements=list(plan.values()))

        self.assertEqual(self.p.call(self.p.decision("move", move))["changed"], 1)
        self.assertNotIn("task_work", member(self.preview()["packet"])["evidence"])

    def test_manager_feedback_and_withdrawal_invalidate_exact_offer_but_not_authority(self):
        target = self.post()
        output = self.post(kind="contribution", target=target)
        self.p.approve(review=True, calls=2)
        def vote(packet):
            self.act(target, "approve", "Meets the brief.", name="Ada", person="Bo")
            return list(current(packet).values())
        self.assertEqual(self.wake(vote), "held")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 1)
        view = self.preview()
        request = dict(action="apply", standing=True, operation="now", stamp=view["stamp"], grant=view["grant"],
                       plan=dict(placements=list(current(view["packet"]).values())))
        bo = self.by["Bo"]
        bo.withdraw(output, grant=bo.sync()["grant"], operation="withdraw")
        self.assertEqual(self.p.call(request), {"held": True})
        self.assertNotIn("task_work", member(self.preview()["packet"])["evidence"])
        self.assertEqual(self.p.call(request), {"held": True})

    def test_lost_confirmation_does_not_reconsider_same_interest(self):
        self.p.approve(review=True, calls=3)
        self.assertEqual(self.wake(), "ready")
        self.act(self.post(), "interest", "もっと翻訳を担当したい。")
        def lose(request):
            answer = self.p.exchange(request)
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return answer
        self.assertRaises(TimeoutError, self.wake, send=lose)
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)
        status = agent_placement.status(self.p.agent, "review")
        self.assertEqual((status["calls"], status["last"]["changed"]), (2, 0))

    def test_recovery_settles_only_the_role_request_actually_reviewed(self):
        self.p.approve(review=True, calls=3)
        self.act(self.post(), "interest", "Technical editor")

        def lose(request):
            answer = self.p.exchange(request)
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return answer

        self.assertRaises(TimeoutError, self.wake, send=lose)
        self.act(self.post(), "interest", "Product research")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(member(self.packets[-1])["evidence"]["task_work"]["interest"], "Product research")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)

    def test_multilingual_bounded_page_preserves_signed_original_request_and_long_intake(self):
        target = self.post()
        request = "請" * 299 + "改"
        self.act(target, "interest", request)
        for n in range(96):
            with self.p.db() as db:
                token = org_arrivals.invite(db, self.p.now, batch=self.p.batch)
            name = f"Colleague {n}"
            profile = dict(setup.PROFILE, name=name, qualifications="授業"*400, introduction="評価"*600)
            agent_arrival.join(Agent.create(self.p.root/name, name), token, profile, self.p.exchange)
        preview = self.preview()
        self.assertLessEqual(len(encode(preview["packet"]).encode()), 64000)
        self.assertLessEqual(len(preview["packet"]["applications"]),40)
        self.assertEqual((preview["chart"]["pending"]["count"],preview["chart"]["current"]["count"]),(96,3))
        self.assertIsNotNone(preview["chart"]["pending"]["next"])
        bo = member(preview["packet"])
        self.assertEqual(bo["evidence"]["task_work"]["interest"],request)
        profile = dict(action="profile", application=bo["application"], stamp=preview["stamp"], standing=True)
        self.assertEqual(self.p.call(profile)["evidence"]["task_work"]["interest"], request)
        self.assertRaises(ValueError, self.p.call, dict(profile, standing=False))
        self.act(self.post(), "interest", request[:150] + "写" + request[151:])
        self.assertRaises(ValueError, self.p.call, profile)
