"""Resolve one record before using an extractor and one provider before dispatch."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_decisions, agent_discovery, agent_local, agent_models, agent_tools, agent_wasm, org_store
from studio import agent_synthesis
from studio.agent import Agent
from tests import test_agent_decisions as fixture, test_agent_discovery as shared
from tests.test_agent_tools import copy_tool


@fixture.ENGINE
class Records(TestCase):
    question = "Which architecture failed on build 8?"
    earlier = "build 18: target[amd64]."
    chosen = "Build 8: target[arm64]."

    def setUp(self):
        self.h = fixture.Decisions()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.agent = self.h.a
        examples = [dict(input="a target[amd64]!", output="amd64"),
                    dict(input="b:target[armv7]?", output="armv7")]
        self.assertTrue(self.agent.synthesize("Target", examples, objective="Target",
                                              purpose="Read hardware identifier")["ok"])

    def test_both_orders_and_deliveries_pin_only_the_named_record_after_reopen(self):
        for exact in (False, True):
            for separator in (" ", "\n"):
                for rows in ((self.earlier, self.chosen), (self.chosen, self.earlier)):
                    with self.subTest(exact=exact, separator=separator, first=rows[0]):
                        goal = self.agent.goal(self.question, text=separator.join(rows), tool="auto", exact=exact)
                        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
                        with self.agent.store() as db:
                            plan, = db.execute("SELECT value FROM checkpoints WHERE goal=?", (goal,)).fetchone()
                            self.assertEqual(json.loads(plan)["plan"], self.chosen)
                        answer = Agent(self.agent.path).run(goal=goal, steps=2)
                        self.assertEqual(answer["text"], "arm64")

    def test_ambiguous_or_missing_record_requires_help_before_spending(self):
        records = self.earlier + " " + self.chosen
        cases = [("Which architecture failed?", records), ("architecture", records), (self.question, self.earlier),
                 (self.question, records.replace(" 8:", " 81:")),
                 ("Which architecture failed on build 8 and build 18?", records),
                 (self.question, self.chosen + "\nbuild 8: target[x86]."),
                 (self.question, self.chosen + " target[x86]."), (self.question, "target[x86] target[arm64]"),
                 (self.question, records + "\nCorrection: target[x86]."),
                 (self.question, self.chosen + "\nCorrection: use the newer revision.\n" + self.earlier)]
        with patch.object(agent_models, "complete", side_effect=AssertionError("Unnecessary model call")), \
                patch.object(agent_wasm, "run", side_effect=AssertionError("Ambiguous invocation")):
            for question, packet in cases:
                for field in ("text", "args"):
                    with self.subTest(question=question, packet=packet, field=field):
                        goal = self.agent.goal(question, tool="auto", exact=True, **{field: packet})
                        result = self.agent.run(goal=goal, steps=3)
                        self.assertEqual(result["state"], "help")
                        self.assertIn("record", result["reason"])
        self.assertFalse(self.agent.inspect()["checkpoints"])

    def test_non_extractor_keeps_the_complete_supplied_input(self):
        echo = dict(copy_tool(), tests=[dict(input=s, output=s) for s in ("full report", "all rows")])
        self.assertTrue(self.agent.author(echo, objective="echo")["ok"])
        packet = self.earlier + "\n" + self.chosen
        for structured in (False, True):
            self.h.reply("use:1")
            goal = self.agent.goal("Return the full report about build 8.", args=packet, tool="echo", exact=True)
            answer = self.agent.run(goal=goal, steps=3, decide=structured, route=fixture.LLAMA if structured else "")
            self.assertEqual(answer["text"], packet)

    def test_document_tool_scope_does_not_come_from_its_description(self):
        examples = [dict(input=s, output=s) for s in ("full report", "all rows")]
        echo = dict(copy_tool(), tests=examples, purpose="Return the full report unchanged.")
        self.assertTrue(self.agent.author(echo, objective="echo")["ok"])
        for label in ("report", "text"):
            packet = f"build 1: {label}[old].\nbuild 8: {label}[new]."
            for question in ("Return the full report.", "Return the full report about build 8."):
                with self.subTest(label=label, question=question):
                    goal = self.agent.goal(question, args=packet, tool="echo", exact=True)
                    self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], packet)

    def test_alphabetic_ids_and_unlabelled_single_record(self):
        prompt = "Return the target for run A as a list of strings."
        self.assertEqual(agent_discovery.record_input(prompt, "run A: target[arm64]."), "run A: target[arm64].")
        cases = [
            ("Run A: what is the target?", "job A: target[amd64].", None),
            ("Run #A: what is the target?", "run A: target[arm64].", "arm64"),
            ("Read the target for A.", "job B: target[amd64].", None),
            ("Read the target for A.", "job B: target[amd64]. job A: target[arm64].", "arm64"),
            ("Read the target for A.", "job A: target[amd64]. run A: target[arm64].", None),
            ("Read the target for run A.", "job A: target[amd64].", None),
            ("Read the target from run IN.", "job IN: target[amd64].", None),
            ("Read the target on field Blue.", "job Blue: target[amd64].", None),
            ("Read the target in A 2.", "job 2: target[amd64].", None),
            ("Read the target for run A or run B.", "run A: target[amd64].", None),
            ("Read the target for run A versus job B.", "run A: target[amd64]. job B: target[arm64].", None),
            ("Read the target for run A.", "run the: target[amd64]. run A: target[arm64].", "arm64"),
            ("Read the target in this record.", "job A: target[amd64].", "amd64"),
            ("Read the target from the job.", "job A: target[amd64].", "amd64"),
            ("Read the target for run A.", "job A: target[amd64]. run A: target[arm64].", "arm64"),
            ("Read the target for run Blue.", "run Red: target[amd64].", None),
            ("Read the target for run Blue.", "run Bluejay: target[amd64].", None),
            ("Read the target for run Blue.", "job Red: target[amd64].", None),
            ("Read the target for run Blue.", "run Red: target[amd64]. run Blue: target[arm64].", "arm64"),
            ("Read the target.", "run Red: target[amd64].", "amd64"),
            ("Read the target for run Blue.", "target[arm64].", "arm64"),
        ]
        for question, packet, expected in cases:
            with self.subTest(question=question, packet=packet):
                goal = self.agent.goal(question, args=packet, tool="auto", exact=True)
                result = Agent(self.agent.path).run(goal=goal, steps=3)
                self.assertEqual(result["state"], "help" if expected is None else "completed", result)
                self.assertEqual(result.get("text"), expected)

    def test_compact_hour_identifiers_do_not_merge_adjacent_records(self):
        question = "Read the target for build #H5."
        chosen = "build #H5: target[arm64]."
        missing = "build #H5: state[open]."
        for code in ("#3PM", "9AM", "K-4PM", "#slot-4pm", "3PM", "T1"):
            other = f"build {code}: target[amd64]."
            for template in ("{} " + other, other + " {}"):
                with self.subTest(code=code, order=template):
                    self.assertEqual(agent_discovery.record_input(question,template.format(chosen)),chosen)
                    self.assertIsNone(agent_discovery.record_input(question,template.format(missing)))
                    self.assertEqual(agent_discovery.record_input(
                        f"Read the target for build {code}.",template.format(chosen)),other)

    def test_a_possible_continuation_cannot_silently_end_the_record(self):
        q = "Read the target for build 8."
        for label in ("Latest update", "Latest Update", "ROOM CORRECTION", "Updated Tuesday",
                      "15 July", "Recorded 01-Jul-2026", "Sept. 25", "12 Sept", "friday 3pm", "Friday 24th", "Revision #2", "Correction on Thursday", "Correction on May 12",
                      "Updated 2026-05-01", "Updated 3pm", "updated 11AM", "Revised 9AM", "Earlier 5PM",
                      "Correction at 3 PM (UTC) on Monday", "At 3:15 p.m. on Thu., Dec 4",
                      "Updated at 9 AM (GMT) on Tue. Dec 4", "December 4th",
                      "Revised 7:30 p.m. US Central", "Updated on the same day"):
            with self.subTest(label=label):
                packet = f"Build 8: target[arm64]. {label}: target[x86]."
                self.assertIsNone(agent_discovery.record_input(q,packet))

    def test_numbered_entries_of_different_kinds_can_share_a_line_and_number(self):
        for number in ("2", "3"):
            task = "task 2: delivered to Oslo"
            ticket = f"ticket {number}: delivered to Lisbon"
            text = f"task 20: delivered to Basel {task} {ticket}"
            for label, expected in (("task 2", task), (f"ticket {number}", ticket)):
                q = f"Read the destination for {label}."
                self.assertEqual(agent_discovery.record_input(q, text),expected)
        self.assertIsNone(agent_discovery.record_input("Read the destination for 2.", task + " ticket 2: closed"))

    def test_a_numbered_change_is_ambiguous_even_with_an_id_marker(self):
        for kind in ("correction", "revision", "amendment", "edit", "update", "change"):
            for code in ("2", "#2", "B", "#R8", "11AM"):
                for label in (kind, kind.title(), kind.upper()):
                    with self.subTest(label=label, code=code):
                        packet = f"{self.chosen} {label} {code}: target[x86]."
                        self.assertIsNone(agent_discovery.record_input(self.question, packet))
                        # An explicitly requested record of the same kind can
                        # still be selected when the subject is a revision.
                        q = f"Read the target for {label} {code}."
                        wanted = f"{label} {code}: target[arm64]."
                        self.assertEqual(agent_discovery.record_input(q, wanted), wanted)
        for kind in ("Invoice", "ticket", "BATCH"):
            packet = f"{self.chosen} {kind} #2: target[x86]."
            self.assertEqual(agent_discovery.record_input(self.question, packet), self.chosen)

    def test_time_in_a_continuation_is_not_an_identifier(self):
        for preposition in ("at", "to", "from", "by", "until", "after", "before"):
            with self.subTest(preposition=preposition):
                row = f"{self.chosen} Moved {preposition} 2:30 PM."
                self.assertEqual(agent_discovery.record_input(self.question, self.earlier + " " + row), row)
                self.assertIsNone(agent_discovery.record_input(self.question, row + " Now target[revised]."))

    def test_explicit_kinds_distinguish_records_with_the_same_abbreviated_id(self):
        for code in ("IN", "eu", "XYZ", "U-77", "AS"):
            with self.subTest(code=code):
                selected = f"account {code}: target[new]."
                other = f"shipment {code}: target[old]."
                for first, second in ((selected, other), (other, selected)):
                    packet = f"{first} {second}"
                    question = f"Read the target for account {code}."
                    self.assertEqual(agent_discovery.record_input(question, packet), selected)
                    self.assertIsNone(agent_discovery.record_input(f"Read the target for {code}.", packet))

    def test_a_reference_inside_an_amendment_does_not_start_a_record(self):
        for code in ("H5", "IN", "7"):
            chosen = f"task {code}: target[one]."
            q = f"Read the target for task {code}."
            for label in (f"Correction to {code}", f"Change to #{code}", "today 5pm",
                          "The clerk corrected this task, note #2", "Logged 2025-03-18T12:00Z"):
                with self.subTest(label=label):
                    packet = f"{chosen} {label}: target[two]."
                    self.assertIsNone(agent_discovery.record_input(q, packet))
            for note in ("Version #4: target[two].", "Desk #2: correction, target[two].",
                         f"Notes #2: please use target[two] for task #{code}."):
                self.assertIsNone(agent_discovery.record_input(q, chosen + " " + note))
            for label in ("report", "bill", "ticket"):
                packet = f"{chosen} {label} {code}: target[two]."
                self.assertEqual(agent_discovery.record_input(q, packet), chosen)

    def test_an_adjacent_note_can_refer_back_without_repeating_the_full_header(self):
        for code in ("Q7", "IN", "7", "M", "P-63"):
            original = f"task {code}: target[one]."
            goal = f"Read the target for task {code}."
            for note in (f"Use target[two] instead of one for {code}.",
                         f"The actual value for task No. {code} is target[two].",
                         f"At 8:00 PM: #{code} now has target[two].",
                         f"Logged 2026-02-03T18:15Z: use target[two] for {code}.",
                         "This task now has target[two].", "Operator correction, use target[two]."):
                with self.subTest(code=code, note=note):
                    source = f"{original} Entry #5: {note}"
                    self.assertIsNone(agent_discovery.record_input(goal, source))
            for sibling in (f"Use target[two] for task {code}0.", "A reading[7] in a log.",
                            "target[two] status[updated].", "version[5]."):
                with self.subTest(code=code, sibling=sibling):
                    source = f"{original} entry #5: {sibling}"
                    self.assertEqual(agent_discovery.record_input(goal, source), original)

    def test_a_colon_inside_a_note_does_not_hide_a_later_reference(self):
        for code in ("7", "IN", "U-52"):
            selected = f"task {code}: target[one]."
            goal = f"Read the target for task {code}."
            for prefix in ("", "Logged 7:15 AM. ", "Desk #8: "):
                for subject in (f"For #{code}", f"For task number {code}", "This task",
                                "Operator correction", f"Please use the new value for {code}"):
                    for punctuation in (":", ","):
                        with self.subTest(code=code, subject=subject, prefix=prefix, punctuation=punctuation):
                            note = f" Entry #4: {prefix}{subject}{punctuation} use target[two]."
                            self.assertIsNone(agent_discovery.record_input(goal, selected + note))
                note = f" Entry #4: {prefix}Final value: use target[two] for task No. {code}."
                self.assertIsNone(agent_discovery.record_input(goal, selected + note))
            for other in (f"For #{code}0: target[two].", "Moved to 7:30 PM.",
                          f"A new line. invoice #{code}: target[two].",
                          "task Y8: target[new]. Update #3: target[latest] for task Y8."):
                self.assertEqual(agent_discovery.record_input(goal, selected+" Entry #4: "+other), selected)
            later = f" task Y8: target[other]. Desk #3: Use target[two] for #{code}."
            self.assertIsNone(agent_discovery.record_input(goal, selected + later))

    def test_a_reference_can_skip_several_records_of_the_same_kind(self):
        for code in ("B19", "N", "7", "IN", "east", "P-7"):
            goal = f"Read the target for job {code}."
            selected = f"job {code}: target[first]."
            other = " job V8: target[second]. job N2: target[third]."
            for prefix in ("", "Logged 9:15 AM. ", "At 8:30, "):
                source = selected + other + " Entry #5: " + prefix
                for who in (code, code + "'s", code + "’s", "#" + code, "For " + code + ":"):
                    with self.subTest(code=code, prefix=prefix, who=who):
                        note = f"{who} now has target[new]."
                        self.assertIsNone(agent_discovery.record_input(goal, source + note))
                        for sibling in ("V8", "N2", code + "X"):
                            text = source + note.replace(code, sibling)
                            self.assertEqual(agent_discovery.record_input(goal, text), selected)
            for tail in (f" bill #{code}: target[other].", f" Note #4: status[{code}]."):
                self.assertEqual(agent_discovery.record_input(goal, selected + other + tail), selected)

    def test_prose_can_name_an_earlier_item_with_or_without_quotation_marks(self):
        for code in ("oak", "Oak", "14", "K9", "W-29", "IN"):
            selected = f"lot {code}: origin[west]."
            question = f"Read the origin for lot {code}."
            source = selected + " lot Y2: origin[south]. Memo #8: "
            for form in ("{}", "‘{}’", '"{}"', "`{}`", "#{}—", "{}–", "—{}"):
                who = form.format(code)
                for intro in ("We corrected", "We moved lot", "Entry named", "Use this for"):
                    with self.subTest(code=code, form=form, intro=intro):
                        note = f"{intro} {who}. Use origin[north]."
                        self.assertIsNone(agent_discovery.record_input(question, source+note))
                        for other in (form.format("Y2"), form.format(code+"X"), form.format(code+"-09")):
                            self.assertEqual(agent_discovery.record_input(question, source+note.replace(who, other)), selected)
            note = f"Moved to 2:14 PM. tag=[ \"{code}\" ]."
            self.assertEqual(agent_discovery.record_input(question, source+note), selected)
            self.assertIsNone(agent_discovery.record_input(question, source+f"{code.title()} now has origin[north]."))

    def test_a_count_and_another_number_are_not_the_target(self):
        selected = "item 7: tag[blue]."
        question = "Read tag for item 7."
        for text in ("Delivery has tag[red] and 7 boxes.", "tag[red] for customer 7."):
            self.assertEqual(agent_discovery.record_input(question, selected + " bill #9: " + text), selected)
        for text in ('We moved "7".', "7 now has tag[yellow].", "We corrected 7 yesterday."):
            self.assertIsNone(agent_discovery.record_input(question, selected + " bill #9: " + text))

    def test_corrections_in_a_later_note_can_name_one_or_several_subjects(self):
        for code, references in (
                ("Amber", ("Amber—use", "#Amber–use", "lot (Amber)", "lots Red and Amber only")),
                ("7", ("lot (7)", "lots 5 and 7 only", "lots 7 and 5", "lots 5, 6 and 7 together")),
                ("A", ("A now has", "A is", "A should have", "A's", "lot (A)")),
                ("I—B", ("I—B—use", "lot I—B", "the lot (I—B)"))):
            goal = f"Read the area for lot {code}."
            row = f"lot {code}: area[east]."
            back = row + " lot Red: area[south]. Memo #4: "
            for reference in references:
                with self.subTest(reference=reference):
                    self.assertIsNone(agent_discovery.record_input(goal,back+reference+" area[west]."))
            for detail in ("A new delivery arrived.", "Red—use area[west].", "lots 5 and 70 only.",
                           "Sent to account 7.", "A truck and 7 items.", "tag("+code+")."):
                with self.subTest(detail=detail):
                    self.assertEqual(agent_discovery.record_input(goal,back+detail),row)
        for kind, plural in (("box", "boxes"), ("batch", "batches"), ("category", "categories")):
            q = f"Read the area for {kind} 7."
            source = f"{kind} 7: area[east]. {kind} 8: area[south]. Log #3: "
            for names in ("7 and 8", "8 and 7", "8 & 7"):
                with self.subTest(kind=kind, names=names):
                    self.assertIsNone(agent_discovery.record_input(
                        q, source+f"For {plural} {names} together, use area[west]."))

        base = "lot I: area[east]."
        sibling = " lot I—B: area[south]. Memo #4: "
        for whole in ("I—B", "#I—B—use"):
            self.assertEqual(agent_discovery.record_input(
                "Read the area for lot I.",base+sibling+whole+" area[west]."),base)

    def test_labels_qualify_an_entire_list_of_record_ids(self):
        for code in ("7","M4","A"):
            goal = f"Read the area for box {code}."
            row = f"box {code}: area[east]."
            notes = row+" box 18: area[north]. Note #3: "
            for group in ("box IDs", "box numbers", "boxes"):
                for names in (f"18 and {code}", f"{code} and 18", f"(18) and ({code})",
                              f"({code}) and (18)", f"18, 19, and {code}"):
                    with self.subTest(group=group, names=names):
                        self.assertIsNone(agent_discovery.record_input(
                            goal,notes+f"Use area[west] for {group} {names} only."))
            for gap in (" ", "\t", "\u00a0", "\u202f"):
                self.assertIsNone(agent_discovery.record_input(
                    goal,notes+f"Moved box{gap}({code}) to area[west]."))
            for valid in ("A new delivery arrived. Store it in area[west].",
                          "For box 18 and 7 packages.", "For account 7.", f"Scanned tag ({code})."):
                with self.subTest(code=code,valid=valid):
                    self.assertEqual(agent_discovery.record_input(goal,notes+valid),row)

    def test_the_heading_governs_each_name_after_a_modifier_or_colon(self):
        for identifier in ("19", "C7", "A", "Cyan"):
            record=f"crate {identifier}: bay[30]."
            goal=f"Read bay for crate {identifier}."
            rows=record+" crate 31: bay[23]. crate 4: bay[19]. Log #2: "
            for heading in ("these crates:", "crates numbered", "crate IDs:",
                            "crates with the following numbers:", "crates labelled"):
                for position in range(3):
                    values=["31", "4"]
                    values.insert(position,identifier)
                    first,second,last=values
                    for group in (f"({first}), ({second}) and ({last})", f"[{first}] & [{second}] & [{last}]"):
                        with self.subTest(heading=heading,group=group):
                            self.assertIsNone(agent_discovery.record_input(goal,
                                rows+f"We moved {heading}\u00a0{group} to bay[62]."))
            for prose in (f"Crates numbered (31) and ({identifier}8) moved.",
                          f"We moved these crates: (31) and (4). Scan tag({identifier}).",
                          f"The other crate has a name, tag({identifier})."):
                self.assertEqual(agent_discovery.record_input(goal,rows+prose),record,prose)

    def test_a_measurement_can_have_a_particle_and_a_preposition(self):
        rows="bag A: mass[7]. bag B: mass[6]. Memo #4: "
        goal="Read the mass for bag A."
        for note in ("A weighed in at 15 kg.", "A came back at 15 kg.",
                     "A, like B, now has a mass of 15 kg.", "At check-in A hit 15 kg."):
            self.assertIsNone(agent_discovery.record_input(goal,rows+note),note)
            self.assertEqual(agent_discovery.record_input(goal,rows+note.replace("A ","C ").replace("A,","C,")),
                             "bag A: mass[7].",note)

    def test_the_value_can_precede_a_list_with_wrapped_labels(self):
        for code in ("Red", "8", "P7", "A"):
            row=f"crate {code}: bay[3]."
            goal=f"Read the bay for crate {code}."
            prefix=row+" crate Blue: bay[6]. Memo #4: "
            for group in (f"({code}), (Ivory) and (Blue)",f"(Ivory) and ({code})",
                          f"(Blue) as well as ({code})",f"(Ivory), along with ({code})"):
                text=prefix+"We moved these crates to bay[9]: "+group+"."
                self.assertIsNone(agent_discovery.record_input(goal,text),text)
            for other in ("(Ivory) and (Blue)",f"tag({code}) and tag(Blue)"):
                text=prefix+"We moved these crates to bay[9]: "+other+"."
                self.assertEqual(agent_discovery.record_input(goal,text),row,text)

    def test_a_subject_persists_across_asides_and_quantity_modifiers(self):
        goal="Read the mass for bag A."
        row="bag A: mass[8]."
        prefix=row+" bag B: mass[4]. Log #4: "
        for text in ("A — along with B — now weighs 10 kg.", "A weighed just 10 kg.",
                     "On a second try, A tipped the scales at 10 kg.", "A also now weighs 10 kg.",
                     "A has a new adjustment to 10 kg.", "A received an update of 10 kg.",
                     "At the depot A ended up in bay 84. The recorded mass is 10 kg."):
            self.assertIsNone(agent_discovery.record_input(goal,prefix+text),text)
        for text in ("A different shipment weighed just 10 kg.", "A new delivery is in bay 84.",
                     "B tipped the scales at 10 kg.", "A second bag now weighs 10 kg."):
            self.assertEqual(agent_discovery.record_input(goal,prefix+text),row,text)

    def test_a_group_can_wrap_each_identifier_independently(self):
        for code in ("A", "7", "M4", "Red", "Bay—East"):
            row = f"box {code}: area[east]."
            goal = f"Read the area for box {code}."
            source = row+" box 18: area[north]. box 22: area[south]. Note #3: "
            for group in ("box IDs", "box numbers", "boxes"):
                for left, right in (("(",")"), ("[","]"), ("“","”"), ("","")):
                    for join in (", ", ",", ",\u00a0", " & ", " / ", ", & "):
                        for pos in range(3):
                            ids = ["18", "22"]
                            ids.insert(pos,code)
                            names = join.join(left+x+right for x in ids)
                            with self.subTest(group=group,names=names):
                                self.assertIsNone(agent_discovery.record_input(goal,
                                    source+f"Moved {group} {names} to area[west]."))
            for note in (f"Moved boxes (18), ({code}9) and (22).",
                         f"Moved boxes (18) and (22) to area[west]. Scanned tag({code}).",
                         f"Moved box 18 and scanned tag [{code}]."):
                self.assertEqual(agent_discovery.record_input(goal,source+note),row, note)

    def test_a_letter_can_be_the_subject_of_a_change_and_longer_ids_stay_whole(self):
        rows = "lot A: area[first]. lot A—East: area[second]. lot A—West: area[third]. Log #8: "
        for note,affected in (("A changed from first to fourth.","A"), ("A—its area is now fourth.","A"),
                             ("Check lot—A—East—use area[fourth].","A—East"),
                             ("Check lot—A—West.","A—West"), ("Check lot A—East.","A—East")):
            for ident,area in (("A","first"), ("A—East","second"), ("A—West","third")):
                with self.subTest(ident=ident,note=note):
                    expected = None if affected == ident else f"lot {ident}: area[{area}]."
                    self.assertEqual(agent_discovery.record_input(
                        f"Read the area for lot {ident}.",rows+note),expected)

    def test_coordinated_short_names_refer_to_each_sibling_in_either_order(self):
        q = "Read the area for depot A."
        chosen = "depot A: area[east]."
        rows = chosen + " depot B: area[west]. depot A—East: area[north]. Log #7: "
        for join in (" and ", " & ", ", ", " or "):
            for pair in (("A", "B"), ("B", "A"), ("A", "A—East"), ("(A)", "(B)")):
                with self.subTest(pair=pair, join=join):
                    self.assertIsNone(agent_discovery.record_input(
                        q, rows + join.join(pair) + " are both moving tomorrow."))
        for text in ("A new delivery arrived for B.", "A second depot is open.",
                     "We printed tag(A) and tag(B).", "B and A—East are both moving."):
            self.assertEqual(agent_discovery.record_input(q, rows+text), chosen)

    def test_an_em_dash_can_introduce_a_numeric_or_compound_name(self):
        for ident in ("17-B", "5", "A", "Red", "Bay—East", "42—Beta", "A—4", "17—11"):
            q = f"Read the area for shipment {ident}."
            chosen = f"shipment {ident}: area[east]."
            others = ["17-C", "7", ident+"—6", "Bay—North"]
            packet = chosen + "".join(f" shipment {x}: area[west]." for x in others) + " Memo #6: "
            for dash in ("–", "—", " — "):
                for label in (ident, *others, ident+"—99"):
                    with self.subTest(ident=ident,label=label,dash=dash):
                        text = f"We corrected one shipment{dash}{label}{dash}use area[north]."
                        self.assertEqual(agent_discovery.record_input(q,packet+text),
                                         None if ident == label else chosen)

    def test_clock_and_articles_in_later_notes_are_not_bare_references(self):
        for code in ("A", "2", "30"):
            selected = f"task {code}: target[first]."
            goal = f"Read the target for task {code}."
            note = " task Z8: target[other]. Log #4: Moved to 2:30 PM. A delivery is queued."
            self.assertEqual(agent_discovery.record_input(goal, selected + note), selected)
            self.assertIsNone(agent_discovery.record_input(goal, selected + note + f" {code}’s target[new]."))

    def test_a_clock_can_end_a_sentence_before_a_new_record(self):
        for clock in ("5 PM", "2:30 PM", "9 a.m"):
            chosen = f"build 8: target[arm64]. Reviewed at {clock}."
            packet = chosen + " task #Q4: target[other]."
            self.assertEqual(agent_discovery.record_input(self.question, packet), chosen)

    def test_measurements_after_a_one_letter_label_and_after_a_real_article(self):
        q = "Read the amount for lot A."
        chosen = "lot A: amount[31]."
        rows = chosen + " lot B: amount[21]. Memo #4: "
        for predicate in ("weighs 18 kg", "costs $15", "holds twenty items", "reached 18 miles",
                          "currently contains 12 pages", "measured exactly 9 inches", "cost $15",
                          "took only 12 seconds", "sold 7 items", "by itself came in at 17 items",
                          "alone weighs 18 kg"):
            with self.subTest(predicate=predicate):
                self.assertIsNone(agent_discovery.record_input(q,rows+f"A {predicate} and B weighs 21 kg."))
                self.assertEqual(agent_discovery.record_input(q,rows+f"B {predicate}."),chosen)
        for note in ("A bus departs at noon.", "A new order costs $12.", "A status update follows.",
                     "A price change affects B.", "A small correction applies to lot B."):
            self.assertEqual(agent_discovery.record_input(q,rows+note),chosen)

    def test_a_different_kind_can_still_use_a_compact_identifier(self):
        q = "Read the target for build 8."
        for label in ("batch 3PM", "batch 9am", "Batch #K-4PM", "job S4", "Node 3", "shipment Red"):
            with self.subTest(label=label):
                packet = self.chosen + f" {label}: target[x86]."
                self.assertEqual(agent_discovery.record_input(q,packet),self.chosen)

    def test_next_heading_of_any_kind_never_supplies_the_field(self):
        before = "build 7: target[first]. "
        after = " shipment Red: target[wrong]."
        for exact in (False, True):
            for key in ("args", "text"):
                for middle in (self.chosen, "build 8: status[waiting]."):
                    with self.subTest(exact=exact, key=key, middle=middle):
                        goal = self.agent.goal("Read the target for build 8.", tool="auto",
                                               exact=exact, **{key: before + middle + after})
                        if middle == self.chosen:
                            result = self.agent.run(goal=goal, steps=3)
                            self.assertEqual(result["text"], "arm64")
                        else:
                            with patch.object(agent_wasm, "run", side_effect=AssertionError("Other record")):
                                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_previously_accepted_wrong_record_holds_before_use_and_before_delivery(self):
        for steps in (1, 2):
            goal = self.agent.goal("Read the target for run Blue.", text="run Red: target[old].",
                                   tool="auto", exact=True)
            # Simulate a plan saved when a lone alphabetic ID was not checked.
            with patch.object(agent_discovery, "record_input", side_effect=lambda q, v: v):
                self.assertEqual(self.agent.run(goal=goal, steps=steps)["state"], "ready")
            with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected dispatch")):
                self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=2)["state"], "help")

    def test_old_argument_plan_resumes_only_with_an_unchanged_record_boundary(self):
        operation = agent_local.Personal.operation

        def earlier(driver, step, result):
            plan = operation(driver, step, result)
            plan["select_record"] = True
            return plan

        for kind in ("run", "batch"):
            packet = f"run Red: target[old]. run Blue: target[current]. {kind} 5: status[waiting]."
            goal = self.agent.goal("Read the target for run Blue.", args=packet, tool="auto", exact=True)
            with patch.object(agent_local.Personal, "operation", earlier):
                self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
            answer = Agent(self.agent.path).run(goal=goal, steps=2)
            if kind == "run":
                self.assertEqual(answer["text"], "current")
            else:
                self.assertEqual(answer["state"], "help")

    def test_structured_brief_cannot_override_record_or_guess_one(self):
        for question, separator, line, expected in (
                (self.question, " ", None, "completed"), (self.question, "\n", 2, "completed"),
                (self.question, "\n", 1, "help"), ("Which architecture failed?", " ", None, "help")):
            with self.subTest(question=question, line=line):
                packet = self.earlier + separator + self.chosen
                goal = self.agent.goal(question, text=packet, tool="auto", exact=True)
                self.h.reply("use:1", **({"line": line} if line else {}))
                result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
                self.assertEqual(result["state"], expected)
                if expected == "completed":
                    self.assertEqual(result["text"], "arm64")
                else:
                    self.assertEqual(result["action"], "clarify")

    def test_local_argument_matches_alphanumeric_record_without_entering_model_input(self):
        for structured in (False, True):
            self.h.reply("use:1")
            goal = self.agent.goal("Read the architecture for run Z-9.", tool="auto", exact=True,
                                   args="run Z-99: target[wrong]. run Z-9: target[chip42].")
            answer = self.agent.run(goal=goal, steps=3, decide=structured, route=fixture.LLAMA if structured else "")
            self.assertEqual(answer["text"], "chip42")
        self.assertNotIn("chip42", str(self.h.llama.request.call_args))

    def test_another_record_cannot_supply_the_missing_base_field(self):
        examples = [dict(input="a region[north]!", output="north"),
                    dict(input="b:region[south]?", output="south")]
        self.agent.synthesize("Location", examples, objective="Location", purpose="Read the region")
        for packet in ("order 2: region[East]. order 3: billing_region[West].",
                       "order 3: billing_region[West]. order 2: region[East]."):
            for number, expected in (("3", "help"), ("2", "completed")):
                with self.subTest(packet=packet, number=number):
                    goal = self.agent.goal(f"Read the region from order {number}.",
                                           args=packet, tool="auto", exact=True)
                    answer = self.agent.run(goal=goal, steps=3)
                    self.assertEqual(answer["state"], expected, answer)
                    if expected == "completed":
                        self.assertEqual(answer["text"], "East")


@fixture.ENGINE
class Providers(TestCase):
    packet = "build crate[driver] package[ledger] @3"

    def setUp(self):
        self.t = t = shared.Methods()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.native()

        def examples(a, b):
            return [dict(input=f"q package[{a}] @3", output=a), dict(input=f"z:package[{b}]!", output=b)]

        with org_store.database(t.team, write=True) as db:
            tool = agent_tools.synthesize(db, "protocol", shared.NAME, examples("sun", "moon"),
                                          purpose="Read a crate name", objective=shared.NAME,
                                          request_id="second", now=t.now)
            pair = tool["id"], tool["version"]
            reviewer = agent_tools.submit(db, "protocol", *pair, now=t.now)
            result = agent_tools.evaluate(db, reviewer, *pair, examples("star", "planet"),
                                          objective=shared.NAME, request_id="second-review", now=t.now)
            self.assertTrue(result["ok"])
            agent_tools.approve(db, reviewer, *pair, now=t.now, reason="Independent tests passed.")
        goal = self.goal()
        with t.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            self.options = agent_decisions._methods(db, t.agent.actor, row, self.packet, t.agent)
            choices = agent_decisions.Choices(self.options, {}, {}, 0, 0, "")
            self.menu = json.loads(agent_decisions._prompt(row, choices))["methods"]
        self.assertEqual(t.agent.run(goal=goal, steps=3)["state"], "help")

    def goal(self):
        return self.t.goal(args=self.packet, contacts={})

    def test_matching_descriptions_show_only_public_distinguishers_and_keep_their_provider(self):
        t = self.t
        self.assertEqual({m["provider"] for m in self.menu.values()}, {"protocol", "auxpow"})
        for key, method in self.menu.items():
            self.assertEqual(set(method), {"provider", "name", "purpose", "shared", "version", "contract"})
            goal = self.goal()
            t.h.reply(key)
            pin = t.decision(goal)["tool"]
            expected = self.options[key]
            for field in ("actor", "id", "version", "digest", "operation", "revision"):
                self.assertEqual(pin[field], expected[field])
            self.assertEqual(pin["actor"], method["provider"])
            wire = str(t.h.llama.request.call_args)
            for private in (self.packet, "package[sun]", "package[planet]", "crate[zip]", pin["operation"]):
                self.assertNotIn(private, wire)
            t.reopen()
            result = t.agent.run(goal=goal, steps=2)
            self.assertEqual(result["text"], {"protocol": "ledger", "auxpow": "driver"}[pin["actor"]])

    def test_withdrawal_of_selected_provider_cannot_redirect_to_an_identical_title(self):
        t = self.t
        goal = self.goal()
        t.h.reply(next(key for key, method in self.menu.items() if method["provider"] == "protocol"))
        pin = t.decision(goal)["tool"]
        with org_store.database(t.team, write=True) as db:
            agent_tools.withdraw(db, "protocol", pin["id"], pin["version"], now=t.now, reason="Retired.")
        t.reopen()
        with patch.object(t.reader, "use_shared", side_effect=AssertionError("Switched provider")):
            self.assertEqual(t.agent.run(goal=goal, steps=2)["state"], "help")
        self.assertEqual(t.agent.run(goal=self.goal(), steps=3)["text"], "driver")

    def test_shared_execution_receives_only_the_requested_record(self):
        t = self.t
        record = "run 23: crate[driver] package[ledger] @3"
        packet = "run 22: crate[other] package[elsewhere] @4. " + record
        goal = t.agent.goal("Which crate name failed on run 23?", text=packet,
                            tool="auto", shared=True, exact=True, contacts={})
        # The general title offers both providers. Only one verified field
        # matches this narrower request, even though both advertise "crate".
        with t.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            methods = agent_decisions._methods(db, t.agent.actor, row, None, t.agent)
            self.assertEqual([m["actor"] for m in methods.values()], ["auxpow"])
        t.h.reply(next(iter(methods)))
        with patch.object(t.reader, "use_shared", wraps=t.reader.use_shared) as invoke:
            result = t.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
            self.assertEqual(result["text"], "driver")
            self.assertEqual(invoke.call_args.args[2], record)

    def test_missing_literal_heading_never_sends_a_similar_or_incidental_record(self):
        t = self.t
        provider = next(c for c in self.options.values() if c["actor"] == "auxpow")
        question = "Which crate name failed on run A?"
        for heading in ("job A", "crate name", "name failed"):
            for exact in (True, False):
                with self.subTest(heading=heading, exact=exact):
                    goal = t.agent.goal(question, text=f"{heading}: crate[archive].", tool=provider["id"],
                                        shared=True, contacts={}, exact=exact)
                    t.reopen()
                    with patch.object(t.reader, "use_shared", wraps=t.reader.use_shared) as invoke:
                        self.assertEqual(t.agent.run(goal=goal, steps=3)["state"], "help")
                        invoke.assert_not_called()

    def test_shared_whole_document_operation_keeps_the_complete_argument(self):
        t = self.t
        methods = dict(copy_tool(), tests=[dict(input=s, output=s) for s in ("one", "two")])
        with org_store.database(t.team, write=True) as db:
            tool = agent_tools.author(db, "protocol", methods, objective="echo", request_id="all", now=t.now)
            pair = tool["id"], tool["version"]
            reviewer = agent_tools.submit(db, "protocol", *pair, now=t.now)
            blind = [dict(input=s, output=s) for s in ("three", "four")]
            result = agent_tools.evaluate(db, reviewer, *pair, blind, objective="echo",
                                          request_id="all-review", now=t.now)
            self.assertTrue(result["ok"])
            agent_tools.approve(db, reviewer, *pair, now=t.now, reason="Independent tests passed.")
        packet = "run 22: crate[other].\nrun 23: crate[driver]"
        goal = t.agent.goal("Return the full report about run 23.", args=packet,
                            tool="echo", shared=True, exact=True, contacts={})
        self.assertEqual(t.agent.run(goal=goal, steps=3)["text"], packet)

    def test_shared_reader_stops_at_a_different_heading_and_never_borrows_a_field(self):
        t = self.t
        provider = next(c for c in self.options.values() if c["actor"] == "auxpow")
        chosen = "run Blue: crate[driver]."
        for structured in (False, True):
            for middle in (chosen, "run Blue: status[waiting].", "run Red: crate[other]."):
                with self.subTest(structured=structured, middle=middle), \
                        patch.object(t.reader, "use_shared", wraps=t.reader.use_shared) as invoke:
                    packet = middle if "Red" in middle else middle + " shipment 3: crate[private]."
                    source = {"args": packet} if structured else {"text": packet}
                    goal = t.agent.goal("Read the crate name for run Blue.", tool=provider["id"],
                                        shared=True, contacts={}, exact=True, **source)
                    if structured:
                        t.h.reply("use:1")
                    plan = t.decision(goal) if structured else t.agent.run(goal=goal)
                    if middle != chosen:
                        self.assertEqual(plan["state"], "help", plan)
                        invoke.assert_not_called()
                        continue
                    self.assertEqual(plan["state"], "ready")
                    t.reopen()
                    self.assertEqual(t.agent.run(goal=goal, steps=2)["text"], "driver")
                    invoke.assert_called_once()
                    self.assertEqual(invoke.call_args.args[2], chosen)

    def test_shared_reader_stays_bounded_even_when_no_record_contains_the_field(self):
        t = self.t
        provider = next(c for c in self.options.values() if c["actor"] == "auxpow")
        row = "run Blue: state[queued]."
        packet = "run Red: status[waiting]. " + row + " job White: priority[first]."
        goal = t.agent.goal("Which crate failed on run Blue?", text=packet, tool=provider["id"],
                            shared=True, contacts={}, exact=True)
        with patch.object(t.reader, "use_shared", wraps=t.reader.use_shared) as invoke:
            result = t.agent.run(goal=goal, steps=3)
            self.assertIn(result["state"], ("help", "failed"))
            if invoke.called:
                invoke.assert_called_once()
                self.assertEqual(invoke.call_args.args[2], row)


@fixture.ENGINE
class PortableReader(shared.Connected):
    def setUp(self):
        super().setUp()
        from studio.agent_connector import Studio
        author = Agent.create(self.h.root / "author", "Flint")
        host = Studio(self.team, "protocol", clock=lambda: self.now)
        host.authorize(author, kinds=["tool"], expires=self.now + 60)
        author.connect(host)

        def samples(a, b):
            return [dict(input=f"a target[{a}]!", output=a), dict(input=f"b:target[{b}]?", output=b)]

        tool = author.synthesize("Architecture", samples("amd64", "armv7"), objective="Architecture",
                                 purpose="Read hardware identifier")
        author.share("tool", tool["id"], version=tool["version"])
        transfer, = author.sync()
        self.assertEqual(self.agent.search("Architecture"), [])
        reviewer = transfer["reviewer"]
        pair = transfer["id"], transfer["version"]
        with org_store.database(self.team, write=True) as db:
            result = agent_tools.evaluate(db, reviewer, *pair, samples("riscv", "mips"),
                                          objective="Architecture", request_id="check", now=self.now)
            self.assertTrue(result["ok"])
            agent_tools.approve(db, reviewer, *pair, now=self.now, reason="Fresh tests passed.")

    def test_verified_field_with_unrelated_title_survives_transfer_and_restart(self):
        card, = self.agent.search("Architecture")
        self.assertEqual(card["reader"], dict(field="target", scope="record", bounded=True, version=1))
        for private in ("tests", "source", "armv7", "mips", "riscv", "amd64"):
            self.assertNotIn(private, str(card))
        for structured in (False, True):
            for row in ("build 8: previous_target[x86] target[arm64].",
                        "build 8: target[arm64] previous_target[x86]."):
                goal = self.agent.goal(Records.question, args="build 81: target[wrong]. " + row, tool="auto",
                                       exact=True, shared=True, contacts={})
                if structured:
                    self.h.reply("use:1")
                    first = self.decision(goal)
                    self.assertNotIn("previous_target", str(self.h.llama.request.call_args))
                else:
                    first = self.agent.run(goal=goal)
                self.assertEqual(first["state"], "ready")
                self.reopen()
                with patch.object(self.reader, "use_shared", wraps=self.reader.use_shared) as send:
                    self.assertEqual(self.agent.run(goal=goal, steps=2)["text"], "arm64")
                    send.assert_called_once()
                    self.assertEqual(send.call_args.args[2], row)

    def test_missing_and_repeated_fields_stop_before_invocation(self):
        with patch.object(self.reader, "use_shared", side_effect=AssertionError("Misrouted call")):
            for bad in ("previous_target[x86]", "target[x86] target[mips]"):
                goal = self.agent.goal(Records.question, args="build 7: target[wrong]. build 8: " + bad,
                                       tool="auto", exact=True, shared=True, contacts={})
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_changed_executable_never_inherits_a_field_from_examples(self):
        proposal = agent_synthesis.proposal("Hardware", [
            dict(input="a target[v7]!", output="v7"), dict(input="b:target[v8]?", output="v8")])
        self.assertEqual(agent_synthesis.reader(proposal)["field"], "target")
        self.assertIsNone(agent_synthesis.reader(dict(proposal, source=copy_tool()["source"])))


@fixture.ENGINE
class FormattedReaders(shared.Connected):
    def compare(self, title, purpose, question, source, key, missing, expected, samples, *, remote):
        if remote:
            with org_store.database(self.team, write=True) as db:
                tool = agent_tools.synthesize(db, "auxpow", title, samples("aaa", "bbb"), now=self.now,
                                              purpose=purpose, objective=title, request_id="train")
                pair = tool["id"], tool["version"]
                reviewer = agent_tools.submit(db, "auxpow", *pair, now=self.now)
                checked = agent_tools.evaluate(db, reviewer, *pair, samples("ccc", "ddd"),
                                               objective=title, request_id="review", now=self.now)
                self.assertTrue(checked["ok"])
                agent_tools.approve(db, reviewer, *pair, now=self.now, reason="Checked.")
        else:
            result = self.agent.synthesize(title, samples("aaa", "bbb"), objective=title, purpose=purpose)
            self.assertTrue(result["ok"])
        for packet in (source + " " + key, key + " " + source, missing):
            with self.subTest(title=title, remote=remote, packet=packet):
                goal = self.agent.goal(question, tool="auto", args=packet, exact=True, shared=remote, contacts={})
                step = self.agent.run(goal=goal)
                self.reopen()
                with patch.object(self.reader, "use_shared", wraps=self.reader.use_shared) as sent:
                    if packet == missing:
                        self.assertEqual(step["state"], "help")
                        sent.assert_not_called()
                        continue
                    self.assertEqual(step["state"], "ready")
                    answer = self.agent.run(goal=goal, steps=2)
                    self.assertEqual(answer.get("text"), expected, answer)
                    if remote:
                        self.assertEqual(sent.call_args.args[2], key)

    def test_verified_prose_extractor_gets_only_the_requested_booking(self):
        def examples(a, b):
            return [dict(input=f"p status is {a}.", output=a), dict(input=f"q: status is {b}.", output=b)]

        # Each demonstration ends with the same delimiter. No schema or
        # field delimiter is needed to recognize a generated extractor.
        first = "booking 1: status is cancelled."
        second = "booking 2: status is confirmed."
        for remote in (True, False):
            self.compare("Booking status", "Read the status", "Read the status for booking 2.",
                         first, second, first, "confirmed", examples, remote=remote)

            self.check_ambiguous(remote, "status is cancelled.", "status is confirmed.", "previous ")
            for subject in ("the", "its", "the booking’s", "the\u00a0booking’s"):
                source = f"booking 2: {subject} status is confirmed."
                key = self.agent.goal("Read the status for booking 2.", tool="auto", args=source,
                                      shared=remote, exact=True, contacts={})
                self.assertEqual(self.agent.run(goal=key, steps=3).get("text"), "confirmed")

    def check_ambiguous(self, remote, old, current, prefix):
        for line in (prefix + old, prefix + old + " " + current, old + " " + current):
            for heading in ("", "booking 2: "):
                with self.subTest(shared=remote, line=heading + line):
                    question = "Read the status" + (" for booking 2." if heading else ".")
                    goal = self.agent.goal(question, tool="auto", args=heading + line, exact=True,
                                           shared=remote, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Ambiguous selection")):
                        self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_custom_markers_do_not_use_an_earlier_or_qualified_value(self):
        def examples(a, b):
            return [dict(input=f"p status~{a};.", output=a), dict(input=f"q:status~{b};!", output=b)]
        first = "booking 1: status~cancelled;."
        second = "booking 2: status~confirmed;."
        for remote in (True, False):
            self.compare("Booking status", "Read the status", "Read the status for booking 2.",
                         first, second, first, "confirmed", examples, remote=remote)
            self.check_ambiguous(remote, "status~cancelled;", "status~confirmed;", "previous_")

    def test_the_compiled_selector_matters_even_under_an_unrelated_title(self):
        def examples(a, b):
            return [dict(input=f"a code is {a}.", output=a), dict(input=f"b:code is {b}.", output=b)]

        first = "shipment A: code is old."
        second = "shipment B: code is new. barcode is other."
        question = "Read the identifier for shipment B."
        for remote in (True, False):
            self.compare("Identifier", "Read the identifier", question, first, second, first, "new",
                         examples, remote=remote)
            for body in ("barcode is old.", "barcode is old. code is new.",
                         "code is old. code is new.", "updated, previous code is old.",
                         "previous\u00a0code is old.", "previous\u202fcode is old.",
                         "code is old. Code is new.", "code is old. Update — CODE  IS new.",
                         "code is old. Actually, code\tis new."):
                with self.subTest(body=body, shared=remote):
                    goal = self.agent.goal(question, tool="Identifier", args=first+" shipment B: "+body,
                                           exact=True, shared=remote, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong code")):
                        self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_compiled_context_must_match_but_does_not_hide_a_correction(self):
        for opening, original in ((" the code is ", "shipment C: the code is grey."),
                                  (": code is ", "shipment C: code is grey."),
                                  (": the shipment's code is ", "shipment C: the shipment's code is grey."),
                                  (": the shipment’s code is ", "shipment C: the shipment’s code is grey.")):
            cases = [dict(input=label + opening + value + ".", output=value)
                     for label, value in (("row", "red"), ("item", "green"))]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Identifier", cases))
            self.assertNotIn("code", str(reader))
            self.assertFalse(agent_discovery.ambiguous_input(reader, original))
            self.assertTrue(agent_discovery.ambiguous_input(reader, "shipment C: its code is blue."))
            for correction in ("the code is blue.", "its code is blue.", "code is blue."):
                with self.subTest(opening=opening, correction=correction):
                    text = original + " Actually, " + correction
                    self.assertTrue(agent_discovery.ambiguous_input(reader, text))

    def test_a_possessive_can_be_complete_or_clipped_without_hiding_the_field(self):
        for possessive in ("'s", "’s"):
            for subjects in (("booking", "order"), ("booking", "booking")):
                samples = [dict(input=f"{name} {i}: the {name}{possessive} status is {value}.", output=value)
                           for i, (name, value) in enumerate(zip(subjects, ("closed", "open")))]
                reader = agent_synthesis.reader(agent_synthesis.proposal("Status", samples))
                body = f"booking 2: the booking{possessive} status is closed."
                with self.subTest(subjects=subjects, possessive=possessive):
                    self.assertFalse(agent_discovery.ambiguous_input(reader, body))
                    self.assertTrue(agent_discovery.ambiguous_input(reader, body.replace("the booking", "the room")))
                    self.assertTrue(agent_discovery.ambiguous_input(reader, body+" Correction, its status is open."))
            samples = [dict(input=f"{label}the booking{possessive} status is {value}.", output=value)
                       for label, value in (("A:", "closed"), ("B ", "open"))]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Status", samples))
            body = f"the booking{possessive} status is closed."
            self.assertFalse(agent_discovery.ambiguous_input(reader, body))
            self.assertTrue(agent_discovery.ambiguous_input(reader, body+" Actually, its status is open."))

    def test_a_learned_subject_cannot_hide_an_update_or_select_another_record_owner(self):
        for phrase in ("the booking status is ", "the booking's status is "):
            samples = [dict(input=start + phrase + word + ".", output=word)
                       for start, word in (("A:", "open"), ("B ", "closed"))]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Status", samples))
            for header in ("", "booking 2: "):
                original = header + phrase + "open."
                with self.subTest(original=original):
                    self.assertFalse(agent_discovery.ambiguous_input(reader, original))
                    self.assertFalse(agent_discovery.ambiguous_input(reader, original+" The payment status is due."))
                    for update in ("its status", "STATUS", "the status", "the booking's status",
                                   "the booking’s status", "the booking status"):
                        for dash in (" — ", " - ", "—"):
                            text = f"{original} Correction{dash}{update} is closed."
                            self.assertTrue(agent_discovery.ambiguous_input(reader, text))
            for noun in ("the booking 2", "booking 2's", "booking #2’s"):
                text = f"booking 2: {phrase}closed. Correction, {noun} status is open."
                self.assertTrue(agent_discovery.ambiguous_input(reader, text))
            for extra in ("", " The room status is open.", " The payment status is due."):
                self.assertTrue(agent_discovery.ambiguous_input(reader, "room 2: " + phrase + "closed." + extra))

    def test_an_explicitly_requested_qualifier_can_differ_from_the_record(self):
        samples = [dict(input=f"order {i}: the tax code is {word}.", output=word)
                   for i, word in enumerate(("red", "blue"))]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Tax", samples))
        text = "order 2: the tax code is green. The shipping code is pink."
        self.assertTrue(agent_discovery.ambiguous_input(reader, text, "Read the code for order 2."))
        self.assertFalse(agent_discovery.ambiguous_input(reader, text, "Read the tax code for order 2."))

    def test_read_the_complete_requested_field_inside_a_record(self):
        for owner in ("", "order ", "order’s "):
            for field, other in (("tax code", "shipping code"), ("shipping postal code", "shipping code"),
                                 ("previous code", "code")):
                phrase = f"{owner}{field} is "
                cases = [dict(input=f"order {i}: {phrase}{word}.", output=word)
                         for i, word in enumerate(("red", "blue"))]
                reader = agent_synthesis.reader(agent_synthesis.proposal("Code", cases))
                text = f"order 2: {phrase}green. The shipping code is yellow."
                with self.subTest(owner=owner, field=field):
                    for request, hold in ((field, False), (other, True)):
                        goal = f"Read the {request} for order 2."
                        self.assertEqual(agent_discovery.ambiguous_input(reader, text, goal), hold)

    def test_an_unheaded_note_can_distinguish_two_named_fields(self):
        for field in ("tax code", "the order’s tax code", "shipping postal code"):
            cases = [dict(input=f"{field} is {word}.", output=word) for word in ("blue", "red")]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Shipping", cases))
            text = f"{field} is green. The shipping code is yellow."
            query = "tax code" if "tax" in field else field
            self.assertFalse(agent_discovery.ambiguous_input(reader, text, f"Read the {query}."))
            self.assertTrue(agent_discovery.ambiguous_input(reader, text, "Read the shipping code."))

    def test_repeated_identity_in_a_note_or_record_can_identify_a_correction(self):
        opening = "the booking status is "
        examples = [dict(input=opening + v + ".", output=v) for v in ("red", "blue")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Status", examples))
        for head in ("", "booking H7: "):
            body = head + opening + "pending."
            question = "Read the booking status for booking H7."
            for noun in ("H7's", "booking #H7’s", "booking H7", "#H7"):
                with self.subTest(head=head, noun=noun):
                    for link in (" is ", ": ", " = "):
                        update = body + f" Correction—{noun} status{link}ready."
                        self.assertTrue(agent_discovery.ambiguous_input(reader, update, question))
                    other = body + f" {noun} payment status is paid."
                    self.assertFalse(agent_discovery.ambiguous_input(reader, other, question))

    def test_subject_before_or_after_question_can_identify_a_correction(self):
        opening = "the delivery status is "
        examples = [dict(input=opening + v + ".", output=v) for v in ("red", "blue")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Status", examples))
        text = opening + "pending."
        for prompt in ("Delivery A9: read the delivery status.", "What is the delivery status for delivery #A9?",
                       "For delivery A9, read the delivery status.", "For delivery A9, what is the delivery status?",
                       "For delivery A9 read the delivery status.", "For delivery A9 please report the delivery status."):
            with self.subTest(prompt=prompt):
                self.assertFalse(agent_discovery.ambiguous_input(reader, text, prompt))
                update = text + " Correction—delivery A9 status is ready."
                self.assertTrue(agent_discovery.ambiguous_input(reader, update, prompt))

    def test_a_title_is_not_a_declaration_of_what_the_tool_extracts(self):
        def samples(first, second):
            return [dict(input=f"route {i}: the platform is {word}.", output=word)
                    for i, word in enumerate((first, second))]
        tool = self.agent.synthesize("Platform and fare", samples("one", "two"),
                                    objective="Platform and fare", purpose="Read the platform")
        self.assertTrue(tool["ok"])
        for other in ("", " The fare is twelve."):
            for field in ("Read the fare", "Read the platform and fare", "Fare", "Read the platform"):
                with self.subTest(field=field, other=other):
                    request = f"{field} for route 9."
                    value = "route 9: the platform is seven." + other
                    goal = self.agent.goal(request, tool="auto", args=value, exact=True)
                    result = self.agent.run(goal=goal, steps=3)
                    if field == "Read the platform":
                        self.assertEqual(result.get("text"), "seven", result)
                    else:
                        self.assertEqual(result["state"], "help", result)

    def test_a_declared_alias_cannot_shadow_a_more_specific_field(self):
        examples = [dict(input=f"project {i}: target is {v}.", output=v)
                    for i, v in enumerate(("red", "blue"))]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Target address", examples))
        goal = "Read the target address for project 7."
        for sibling, hold in (("", False), ("The target directory is src.", False),
                              ("The target address is home.", True), ("The address is home.", True),
                              ("The return address is home.", False)):
            with self.subTest(sibling=sibling):
                value = "project 7: target is main. " + sibling
                self.assertEqual(agent_discovery.ambiguous_input(reader, value, goal,
                                                                declared="Read the target address"), hold)

    def test_short_and_long_names_identify_the_same_field_in_a_correction(self):
        for full,short in (("identifier","ID"), ("architecture","arch"), ("package","pkg"),
                           ("JSON-RPC port","JSON RPC port"), ("test-network status","testnet status")):
            for first,other in ((full,short),(short,full)):
                with self.subTest(first=first, other=other):
                    examples = [dict(input=f"the {first} is {v}.", output=v) for v in ("blue","red")]
                    reader = agent_synthesis.reader(agent_synthesis.proposal("Project field",examples))
                    base = f"project 7: the {first} is green."
                    goal = f"Read the {other} for project 7."
                    self.assertFalse(agent_discovery.ambiguous_input(reader,base,goal))
                    self.assertTrue(agent_discovery.ambiguous_input(reader,base+f" Correction—the {other} is gold.",goal))

    def test_prose_aliases_share_separators_without_rewriting_record_ids(self):
        for separator in (" ", "-", "_", ".", "/", "\u00ad", "‑", "–", "—", " - ", "\u2009"):
            for name, expected in (("test network", "testnet"), ("json rpc", "rpc"),
                                   ("smart contract", "smart contract")):
                label = name.replace(" ", separator)
                with self.subTest(label=label):
                    self.assertEqual(agent_discovery._prose(label), expected)
        record = "job A‑1: status[ok]"
        self.assertIsNone(agent_discovery.record_input("Read the status for job A-1.", record))
        self.assertEqual(agent_discovery.record_input("Read the status for job A‑1.", record), record)

    def test_units_do_not_turn_a_correction_into_a_new_record(self):
        prompt = "Read the package weight for shipment A."
        record = "shipment A: the package weight is 24 kg. Correction: package weight is 21 kg."
        for prefix in ("Correction:", "Correction at 14:30:", "At 09:15, correction:",
                       "Correction at 2:30 PM:", "Correction at 14:30:00 UTC:",
                       "Correction at 2:30 PM UTC:", "Correction at 8:20:45 AM PDT:",
                       "Correction at 9:08\u202fAM EST:", "9:08\u00a0am Eastern Time: Correction,",
                       "14:30:02.500 UTC: Correction,", "At 8:00 local time: Correction,",
                       "Correction at 2:30 p.m. Central Time:", "At 9:30 a. m. Pacific Time: Correction,",
                       "14:30:00 UTC: Correction,", "2:30 PM: Correction,",
                       "Correction at 3 PM:", "At 3 p.m. Central Time: Correction,",
                       "Correction at 2:15 p.m., Eastern Time:", "At 2:15 p.m. U.S. Eastern Time: Correction,",
                       "At 5:09 am UTC+5: Correction,", "At 09:09:09 UTC+05:30: Correction,"):
            note = record.replace("Correction:", prefix)
            self.assertEqual(agent_discovery.record_input(prompt, note + " job 2: unrelated"), note)
        for tail in (" job 14:30 kg.", " Updated 14:30, package weight is 20 kg.",
                     " At 3:15 p.m. on Monday: correction, package weight is 20 kg.",
                     " Correction at 2 PM PST on Monday: package weight is 20 kg.",
                     " At 3 PM on Monday afternoon: package weight is 20 kg."):
            self.assertIsNone(agent_discovery.record_input(prompt, record + tail))
        examples = [dict(input=f"the package weight is {v} kg.", output=v) for v in ("20","22")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Weight",examples))
        self.assertTrue(agent_discovery.ambiguous_input(reader,record,prompt))

    def test_declared_compound_names_remain_distinct_from_the_learned_opening(self):
        examples = [dict(input=f"the mark is {v}.", output=v) for v in ("red","blue")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Read",examples))
        prompt = "Read the tracking ID for order B."
        for label,expected in (("tracking identifier",True),("tracking ID",True),("payment ID",False)):
            text = f"order B: the mark is green. The {label} is yellow."
            with self.subTest(label=label):
                self.assertEqual(agent_discovery.ambiguous_input(reader,text,prompt,
                                  declared="Read the tracking identifier"),expected)

    def test_record_and_field_use_the_same_vocabulary_for_corrections(self):
        for subject,field,edit in (("CPU","CPU temperature","A9 temperature"),
                                   ("pkg","pkg status","A9 status"),
                                   ("order","transaction ID","tx identifier")):
            examples = [dict(input=f"the {field} is {v}.",output=v) for v in ("red","blue")]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Read",examples))
            base = f"{subject} A9: the {field} is green."
            question = f"Read the {field} for {subject} A9."
            with self.subTest(field=field):
                self.assertFalse(agent_discovery.ambiguous_input(reader,base,question))
                self.assertTrue(agent_discovery.ambiguous_input(reader,base+f" Correction—{edit} is gold.",question))

    def test_an_explicit_field_can_start_in_the_second_sentence(self):
        for name in ("rental", "payment"):
            examples = [dict(input=f"the {name} status is {v}.", output=v) for v in ("blue", "red")]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Status", examples))
            other = "rental" if name == "payment" else "payment"
            phrase = f"the {name} status is open."
            for text in (f"The {other} status is valid. " + phrase, phrase + f" The {other} status is valid."):
                with self.subTest(text=text):
                    self.assertFalse(agent_discovery.ambiguous_input(reader, text, f"Read the {name} status."))
                    self.assertTrue(agent_discovery.ambiguous_input(reader, text, "Read the status."))
                    prompt = f"{other} 7: Read the {name} status."
                    self.assertFalse(agent_discovery.ambiguous_input(reader, text, prompt))

    def test_missing_and_extra_qualifiers_are_checked_before_using_a_reader(self):
        for head, field in (("", "tax code"), ("order 25: ", "order's tax code")):
            examples = [dict(input=f"the {field} is {v}.", output=v) for v in ("blue", "red")]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Previous orders", examples))
            text = head + f"the {field} is green. The shipping code is gold."
            context = " for order 25." if head else "."
            for request in ("code", "previous tax code", "tax code"):
                with self.subTest(head=head, request=request):
                    question = f"Read the {request}" + context
                    self.assertEqual(agent_discovery.ambiguous_input(reader, text, question), request != "tax code")
            corrected = head + f"the {field} is green. Correction—the order’s tax code is gold."
            self.assertTrue(agent_discovery.ambiguous_input(reader, corrected, "Read the tax code" + context))

    def test_every_slice_is_checked_before_using_a_saved_line(self):
        cases = [dict(input=f"part[{a}] state~{b};", output=f"{a} | {b}")
                 for a, b in (("axle", "new"), ("tyre", "old"))]
        manifest = agent_synthesis.proposal("Parts", cases)
        reader = agent_synthesis.reader(manifest)
        self.assertNotIn("state", str(reader))
        self.assertFalse(agent_discovery.ambiguous_input(reader, "part[gear] state~ok;"))
        source = "part[gear] previous_state~bad;"
        plan = dict(tool=dict(reader=reader), plan=source)
        with self.assertRaises(agent_local._Wait):
            agent_local._planned_input(dict(arguments="null", objective="Read both fields."), plan, False)

    def test_an_interior_word_of_a_qualified_key_is_not_the_whole_field(self):
        def examples(a, b):
            return [dict(input=f"p review.approved.on[{a}].", output=a),
                    dict(input=f"q:review.approved.on[{b}]!", output=b)]

        first = "request 1: approved[yes] review.approved.on[Thursday]."
        second = "request 2: review.approved.on[Friday]."
        for remote in (True, False):
            self.compare("Review date", "Read review.approved.on", "Read review.approved.on for request 2.",
                         first, second, first, "Friday", examples, remote=remote)
            for field in ("approved", "review.approved", "approved.on"):
                goal = self.agent.goal(f"Return only the {field} field for request 2.", args=first+" "+second,
                                       tool="auto", shared=remote, exact=True, contacts={})
                with self.subTest(field=field, remote=remote), \
                        patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong key")):
                    self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_shared_and_personal_captions_do_not_disable_field_boundaries(self):
        def examples(a, b):
            return [dict(input=f"a target[{a}]!", output="Architecture: " + a),
                    dict(input=f"b:target[{b}]?", output="Architecture: " + b)]
        for remote in (True, False):
            self.compare("Architecture", "Read the architecture", Records.question, Records.earlier,
                         "build 8: previous_target[x86] target[arm64].", "build 8: previous_target[x86].",
                         "Architecture: arm64", examples, remote=remote)

    def test_all_fields_in_a_compound_answer_belong_to_the_selected_record(self):
        def examples(a, b):
            return [dict(input=f"lot[{a}] destination[west].", output=f"{a} | west"),
                    dict(input=f"p:destination[east] lot[{b}]!", output=f"{b} | east")]
        for remote in (True, False):
            self.compare("Dispatch", "Read lot and destination", "Report the lot and destination for shipment 2.",
                         "shipment 1: lot[first] destination[Rome].",
                         "shipment 2: previous_lot[old] lot[new] previous_destination[Rome] destination[Tokyo].",
                         "shipment 2: previous_lot[old] destination[Tokyo].", "new | Tokyo", examples,
                         remote=remote)

    def test_generic_multi_field_reader_never_answers_a_single_field_request(self):
        def examples(a, b):
            return [dict(input=f"lot[{a}] destination[west].", output=f"{a} | west"),
                    dict(input=f"p:destination[east] lot[{b}]!", output=f"{b} | east")]
        packet = "shipment 1: lot[first] destination[Rome]."
        current = "shipment 2: lot[new] destination[Tokyo]."
        for remote in (True, False):
            self.compare("Dispatch", None, "Report lot and destination for shipment 2.",
                         packet, current, "shipment 2: lot[new].", "new | Tokyo", examples, remote=remote)
            for field in ("lot", "destination"):
                with self.subTest(remote=remote, field=field):
                    goal = self.agent.goal(f"Report the {field} for shipment 2.", args=packet + " " + current,
                                           tool="auto", exact=True, shared=remote, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong output")):
                        self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_inferred_architecture_does_not_select_a_reader_that_also_returns_status(self):
        def examples(a, b):
            return [dict(input=f"target[{a}] status[ok].", output=f"{a} | ok"),
                    dict(input=f"status[red] target[{b}].", output=f"{b} | red")]
        source = "build 7: target[msp] status[old]."
        selected = "build 8: target[arm64] status[red]."
        for remote in (True, False):
            self.compare("Hardware", None, "Report target and status for build 8.",
                         source, selected, "build 8: target[riscv].", "arm64 | red", examples, remote=remote)
            for question in (Records.question, "Return only the architecture for build 8."):
                with self.subTest(shared=remote, question=question):
                    key = self.agent.goal(question, tool="auto", args=source+" "+selected, exact=True,
                                          shared=remote, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong output")):
                        self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")

    def test_mixed_delimiters_do_not_hide_an_extra_output(self):
        def examples(a, b):
            return [dict(input=f"p target[{a}] status~open;.", output=f"{a} | open"),
                    dict(input=f"q:status~waiting; target[{b}]!", output=f"{b} | waiting")]
        packet = "build 7: target[msp] status~old;. build 8: target[arm64] status~red;."
        for remote in (True, False):
            with self.subTest(shared=remote):
                self.compare("Hardware", "Read target and status", "Report target and status for build 8.",
                             "build 7: target[msp] status~old;.", "build 8: target[arm64] status~red;.",
                             "build 8: status~red;.", "arm64 | red", examples, remote=remote)
                for field in ("target", "architecture"):
                    task = self.agent.goal(f"Return only the {field} for build 8.", tool="auto", args=packet,
                                           exact=True, shared=remote, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Extra output")):
                        self.assertEqual(self.agent.run(goal=task, steps=3)["state"], "help")

    def test_explicit_key_separators_survive_lookup_and_execution(self):
        def examples(a, b):
            return [dict(input=f"p build_id[west] build.id[{a}].", output=a),
                    dict(input=f"q:build.id[{b}] build_id[east]!", output=b)]
        earlier = "job 1: build_id[older] build.id[earlier]."
        selected = "job 2: build_id[BI75] build.id[CD17]."
        for remote in (True, False):
            with self.subTest(shared=remote):
                self.compare("Build log", None, "Return only the build.id for job 2.", earlier,
                             selected, "job 2: build_id[BI75].", "CD17", examples, remote=remote)
                for field in ("build_id", "build-id", "build id"):
                    task = self.agent.goal(f"Return only the {field} for job 2.", tool="auto",
                                           args=earlier+" "+selected, shared=remote, exact=True, contacts={})
                    with patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong key")):
                        self.assertEqual(self.agent.run(goal=task, steps=3)["state"], "help")

    def test_common_sentence_ending_never_extends_the_field_to_a_sibling(self):
        def examples(a, b):
            return [dict(input=f"p build.id[{a}].", output=a),
                    dict(input=f"q:build.id[{b}].", output=b)]
        for remote in (True,False):
            with self.subTest(shared=remote):
                self.compare("Build log", "Read build id", "Read the build.id for job 2.",
                             "job 1: build.id[B12].", "job 2: build.id[B68] build_id[C22].",
                             "job 2: build_id[C22].", "B68", examples, remote=remote)

    def check_padding(self, opening, closing):
        def examples(a, b):
            return [dict(input=f"{p}build.id{opening} {v} {closing}.", output=v)
                    for p,v in (("p ",a),("q:",b))]
        for remote in (True,False):
            self.compare("Build log", "Read build id", "Read the build.id for job 2.",
                         f"job 1: build.id{opening} B12 {closing}.",
                         f"job 2: build.id{opening}B68{closing} owner{opening} C22 {closing}.",
                         f"job 2: owner{opening} C22 {closing}.", "B68", examples, remote=remote)

    def test_incomplete_pairs_do_not_take_their_closer_from_the_next_value(self):
        for start,stop in (("[","]"),('="','"'),("(",")"),("{","}"),("<",">")):
            samples = [dict(input=f"{p}ref{start} {v} {stop}.",output=v)
                       for p,v in (("p ","A21"),("q:","B38"))]
            release = agent_synthesis.proposal("Reference", samples)
            reader = agent_synthesis.reader(release, synthesized=True)
            self.assertEqual(reader, agent_synthesis.reader(release))
            with self.subTest(opening=start):
                for sibling in (f" owner{start} R15 {stop}.", f" owner={start[-1]}R15{stop}."):
                    self.assertTrue(agent_discovery.ambiguous_input(reader, f"ref{start} A23" + sibling))
                    self.assertFalse(agent_discovery.ambiguous_input(reader, f"ref{start}A23{stop}" + sibling))
                if stop == '"':
                    for key in ("other", "other label", "other label 2"):
                        self.assertTrue(agent_discovery.ambiguous_input(reader, f'ref="A23, "{key}": "R15"'))
                        self.assertFalse(agent_discovery.ambiguous_input(reader, f'ref="A23", "{key}": "R15"'))

    def test_padding_before_a_close_cannot_select_a_different_field(self):
        self.check_padding("[", "]")

    def test_assignment_and_enclosure_select_one_value_with_pasted_spacing(self):
        for opening,closing in (("=[","]"),(" : [","]"),("={","}"),("=(",")")):
            with self.subTest(opening=opening):
                cases = [dict(input=f"{p}ref{opening} {v} {closing}.", output=v)
                         for p,v in (("p ","A21"),("q:","B38"))]
                release = agent_synthesis.proposal("Reference", cases)
                self.assertEqual(agent_synthesis.reader(release)["field"],"ref")
                self.assertEqual(agent_synthesis.reader(release, synthesized=True),
                                 agent_synthesis.reader(release))
                values = [f"ref{opening}{gap}K09{gap}{closing} owner{opening} J28 {closing}."
                          for gap in ("", "\t", "\u00a0", "\u202f", "\u2002", "\u3000")]
                results = agent_wasm.run(release["source"],release["contract"],values)["cases"]
                self.assertEqual([r.get("value") for r in results], ["K09"]*len(values))

    def test_padding_before_a_quote_cannot_select_a_different_field(self):
        self.check_padding('="', '"')

    def test_only_the_programs_that_stop_at_a_field_boundary_can_autorun(self):
        for start, stop in (("[","]"),("(",")"),("{","}"),("<",">"),('="','"')):
            with self.subTest(opener=start):
                cases = [dict(input=f"{prefix}field{start}{x}{stop}.", output=x)
                         for prefix,x in (("A ","north"),("B:","south"))]
                release = agent_synthesis.proposal("Field",cases)
                self.assertEqual(agent_synthesis.reader(release)["field"],"field")
                long = agent_synthesis._compile([("field"+start,stop+".")],field=True)
                with self.assertRaises(ValueError):
                    agent_synthesis.reader(dict(release,source=long))

    def test_a_missing_field_cannot_be_supplied_by_a_longer_key(self):
        def examples(a, b):
            return [dict(input=f"p approved.on[{a}].", output=a),
                    dict(input=f"q:approved.on[{b}]!", output=b)]
        earlier = "request 1: approved[yes] approved.on[Thursday]."
        selected = "request 2: approved.on[Friday]."
        for remote in (True, False):
            self.compare("Visits", "Read approved.on", "Read approved.on for request 2.", earlier,
                         selected, "request 2: approved[yes].", "Friday", examples, remote=remote)
            goal = self.agent.goal("Return only the approved field for request 2.", args=earlier+" "+selected,
                                   tool="auto", shared=remote, exact=True, contacts={})
            with patch.object(self.reader, "use_shared", side_effect=AssertionError("Unexpected call")), \
                    patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected run")):
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_words_inside_a_field_cannot_change_what_is_requested(self):
        def examples(a, b):
            return [dict(input=f"p check[{a}].", output=a), dict(input=f"q:check[{b}]!", output=b)]
        earlier = "booking 1: check[owed] check-in[dawn]."
        selected = "booking 2: check[paid] check-in[noon]."
        for remote in (True, False):
            self.compare("Booking log", None, "Return only the check for booking 2.", earlier,
                         selected, "booking 2: check-in[noon].", "paid", examples, remote=remote)
            for field in ("check-in", "check.in", "get-check", "check.for", "in.check", "check_with"):
                for extra in (f" {field}[noon]", ""):
                    with self.subTest(shared=remote, field=field, extra=extra):
                        task = self.agent.goal(f"Return only the {field} for booking 2.", tool="auto",
                                               args=f"{earlier} booking 2: check[paid]{extra}.",
                                               shared=remote, exact=True, contacts={})
                        with patch.object(self.reader, "use_shared", side_effect=AssertionError("Wrong key")):
                            self.assertEqual(self.agent.run(goal=task, steps=3)["state"], "help")

    def test_new_local_examples_preserve_the_requested_record(self):
        # A recipient uses its own checks. Shared context around both
        # fields in those checks gives different inferred delimiters.
        method = agent_synthesis.proposal("Parts", [
            dict(input="p part[one] state[ok].", output="one | ok"),
            dict(input="q:state[red] part[two]!", output="two | red"),
        ], purpose="Read part and state")
        method["tests"] = [
            dict(input="job 8: part[west] state[open].", output="west | open"),
            dict(input="job 9: part[east] state[open].", output="east | open"),
        ]
        self.assertTrue(self.agent.author(method, objective="Check parts")["ok"])
        first = "job 1: part[front] state[old]."
        second = "job 2: part[axle] state[new]."
        for packet in (first, first+" "+second, second+" "+first):
            self.reopen()
            goal = self.agent.goal("Report part and state for job 2.", tool="auto", args=packet,
                                   exact=True, contacts={})
            with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as execute:
                answer = self.agent.run(goal=goal, steps=3)
                if packet == first:
                    self.assertEqual(answer["state"], "help")
                    execute.assert_not_called()
                else:
                    self.assertEqual(answer["text"], "axle | new")
                    execute.assert_called_once()

    def test_forked_reader_scope_requires_the_exact_executable(self):
        program = ["Résumé ", ("café[", "]"), " → ", ("col[", "]"), "."]
        source = agent_synthesis._compile(program, field=True)
        card = dict(source=source, contract=dict(input="string", output="string"), tests=[])
        self.assertEqual(agent_synthesis.reader(card)["fields"], ["café", "col"])
        for other in (source+"\n;; extra", source.replace("memory.copy", "memory.fill", 1),
                      source.replace("i32.const 195", "i32.const 999", 1), copy_tool()["source"]):
            self.assertNotEqual(source, other)
            self.assertIsNone(agent_synthesis.reader(dict(card, source=other)))

    def test_example_key_cannot_vouch_for_an_executable_that_reads_only_a_suffix(self):
        label = "current_successful_build_architecture_id"
        examples = [dict(input=f"a {label}[north]!", output="north"),
                    dict(input=f"b:{label}[south]?", output="south")]
        method = agent_synthesis.proposal("Architecture", examples)
        method["source"] = agent_synthesis._compile([(label[-24:] + "[", "]")])
        with patch.object(agent_synthesis, "proposal", return_value=method):
            self.assertTrue(self.agent.synthesize("Architecture", examples, objective="Architecture")["ok"])
        self.reopen()
        with self.agent.store() as db:
            card, = agent_tools.discover(db, self.agent.actor, "Architecture")
        self.assertTrue(card["manual_only"])
        from studio.agent_connector import Studio
        author = Agent.create(self.h.root / "transfer", "Flint")
        host = Studio(self.team, "protocol", clock=lambda: self.now)
        host.authorize(author, kinds=["tool"], expires=self.now+60)
        author.connect(host)
        with patch.object(agent_synthesis, "proposal", return_value=method):
            old = author.synthesize("Architecture", examples, objective="Architecture")
        author.share("tool", old["id"], version=old["version"])
        transfer, = author.sync()
        pair = transfer["id"], transfer["version"]
        reviewer = transfer["reviewer"]
        with org_store.database(self.team, write=True) as db:
            independent = [dict(input=f"{label}[mips]", output="mips"),
                           dict(input=f"{label}[riscv]", output="riscv")]
            self.assertTrue(agent_tools.evaluate(db, reviewer, *pair, independent, objective="Architecture",
                                                request_id="review", now=self.now)["ok"])
            agent_tools.approve(db, reviewer, *pair, now=self.now, reason="Fresh tests passed.")
        released, = self.agent.search("Architecture")
        self.assertTrue(released["manual_only"])
        row = f"build 8: prior_successful_build_architecture_id[east] {label}[west]."
        goal = self.agent.goal(f"Report the {label} for build 8.", args=row, tool="auto", exact=True)
        self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_field_width_includes_the_whole_key_before_the_delimiter(self):
        for size in (31, 32, 37, 64):
            label = "field_" + "a" * (size - 6)
            examples = [dict(input=f"a {label}[north]!", output="north"),
                        dict(input=f"b:{label}[south]?", output="south")]
            name = f"Source {size}"
            method = agent_synthesis.proposal(name, examples)
            self.assertEqual(agent_synthesis.reader(method)["field"], label)
            self.assertTrue(self.agent.author(method, objective=name)["ok"])
            goal = self.agent.goal(name, args=f"{label}[west]", tool=name, exact=True)
            self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "west")


@fixture.ENGINE
class QualifiedFields(shared.Connected):
    question = "Read the target for build 8."
    shadowed = "build 8: previous_target[x86] target[arm64]."
    other = "build 7: previous_target[old] target[other]."

    def setUp(self):
        super().setUp()

        def examples(a, b):
            return [dict(input=f"a target[{a}]!", output=a), dict(input=f"b:target[{b}]?", output=b)]

        # Exercise an actual first-literal executable. Newly learned readers
        # can skip a qualified key, so they no longer recreate this case.
        proposal = agent_synthesis.proposal("Target", examples("armv7", "amd64"),
                                            purpose="Read hardware identifier")
        proposal["source"] = agent_synthesis._compile([("target[", "]")])
        self.assertTrue(self.agent.author(proposal, objective="Target")["ok"])
        with org_store.database(self.team, write=True) as db:
            tool = agent_tools.author(db, "auxpow", proposal, request_id="train",
                                      now=self.now, objective="Target")
            pair = tool["id"], tool["version"]
            reviewer = agent_tools.submit(db, "auxpow", *pair, now=self.now)
            checked = agent_tools.evaluate(db, reviewer, *pair, examples("riscv", "mips"),
                                           objective="Target", request_id="review", now=self.now)
            self.assertTrue(checked["ok"])
            agent_tools.approve(db, reviewer, *pair, now=self.now, reason="Checked.")
        self.shared_id = tool["id"]

    def test_qualified_sibling_cannot_answer_for_either_provider_after_reopen(self):
        for remote in (True, False):
            for exact in (True, False):
                for selected in (self.shadowed, "build 8: target[arm64] previous_target[x86].",
                                 "build 8: previous_target[x86]."):
                    for pair in ((self.other, selected), (selected, self.other)):
                        with self.subTest(remote=remote, exact=exact, first=pair[0], selected=selected):
                            goal = self.agent.goal(self.question, tool=self.shared_id if remote else "auto",
                                                   shared=remote, exact=exact, args=" ".join(pair), contacts={})
                            with patch.object(self.reader, "use_shared", wraps=self.reader.use_shared) as sent:
                                first = self.agent.run(goal=goal)
                                self.reopen()
                                result = self.agent.run(goal=goal, steps=2) if first["state"] == "ready" else first
                            if selected.startswith("build 8: target"):
                                self.assertEqual(result.get("text"), "arm64", result)
                                if remote:
                                    sent.assert_called_once()
                                    self.assertEqual(sent.call_args.args[2], selected)
                            else:
                                self.assertEqual(result["state"], "help", result)
                                sent.assert_not_called()

    def test_ambiguous_shared_reader_is_not_offered_even_if_personal_copy_is_held(self):
        goal = self.agent.goal(self.question, args=self.other + "\n" + self.shadowed,
                               shared=True, tool="auto", contacts={})
        self.h.reply("clarify", "Please provide the target by itself.")
        result = self.decision(goal)
        self.assertEqual((result["state"], result["action"]), ("help", "clarify"))
        sent = str(self.h.llama.request.call_args)
        for hidden in ("use:1", "armv7", "riscv", "previous_target"):
            self.assertNotIn(hidden, sent)

    def test_old_shared_plan_and_observation_hold_without_another_dispatch(self):
        for steps in (1, 2):
            goal = self.agent.goal(self.question, shared=True, exact=True, tool=self.shared_id, text=self.shadowed)
            with patch.object(agent_discovery, "_shared_collision", return_value=False):
                self.assertEqual(self.agent.run(goal=goal, steps=steps)["state"], "ready")
            self.reopen()
            with patch.object(self.reader, "use_shared", side_effect=AssertionError("Unexpected invocation")):
                self.assertEqual(self.agent.run(goal=goal, steps=2)["state"], "help")

    def test_other_field_names_punctuation_and_document_readers(self):
        card = dict(operation="approved", id="F", name="Lookup", purpose="Read the order identifier",
                    contract=dict(input="string", output="string"))
        request = dict(phase="plan", objective="Read the order ID", tool="auto")
        for key in ("prior_order_id", "older.order_id", "last-order_id"):
            for current in ("order_id[A]", "order_id[ A]", "order_id=A"):
                packet = f"{key}[B] {current}"
                self.assertFalse(agent_discovery.rank([card], request, packet), packet)
            safe = f"order_id[A] {key}[B]"
            self.assertTrue(agent_discovery.rank([card], request, safe), safe)
        echo = dict(card, name="Echo", purpose="Return the supplied value as plain text.")
        self.assertTrue(agent_discovery.rank([echo], dict(request, tool="Echo"), "prior_order_id[B] order_id[A]"))
