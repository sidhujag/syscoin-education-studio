"""Resolve one record before using an extractor and one provider before dispatch."""
import json
from unittest import TestCase
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_decisions, agent_discovery, agent_local, agent_models, agent_tools, agent_wasm, org_store
from studio import agent_synthesis, source_ref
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

    def test_only_a_deliberate_record_choice_can_discard_unlabelled_context(self):
        field = "target[A1]"
        comment = "A second look gives B2."
        for edge in (" ", "\n"):
            for parts in ((field, comment), (comment, field), (field, comment, "other[X]")):
                packet = edge.join(parts)
                for place in ("text", "args"):
                    with self.subTest(place=place, packet=packet):
                        goal = self.agent.goal("Target", tool="auto", exact=True, **{place:packet})
                        with patch.object(agent_tools, "execute", side_effect=AssertionError("Unscoped read")):
                            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
                            self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["state"], "help")
        for record in (field, "other[X] " + field, field + " other[X]"):
            goal = self.agent.goal("Target", tool="auto", args=record, exact=True)
            self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "A1")

    def test_learned_labels_use_the_original_spelling_at_every_step(self):
        for i, field in enumerate(("me\u0301ter", "विक्रेता", "قِياس", "L‿ref", "Ａ－Ｂ", ".x", "-row")):
            with self.subTest(field=field):
                samples = [dict(input=f"p {field}[R5]!", output="R5"),
                           dict(input=f"q:{field}[S8].", output="S8")]
                self.assertTrue(self.agent.synthesize(f"Reader {i}", samples, objective=field)["ok"])
                for packet, expect in ((f'note="{field}[F1]" {field}[A4]', "A4"),
                                       (f"other{field}[F1]", None), (f"note({field}[F1])", None)):
                    goal = self.agent.goal(field, tool="auto", exact=True, args=packet)
                    answer = self.agent.run(goal=goal, steps=3)
                    self.assertEqual(answer["state"], "completed" if expect else "help")
                    if expect:
                        self.assertEqual(answer["text"], expect)
                    self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3), answer)
                suffix = field + "[F1]"
                full = "other" + suffix
                goal = self.agent.goal(field, tool="auto", exact=True, args=full,
                                       selection=source_ref.locate(full, suffix))
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_flat_input_does_not_reach_through_another_field(self):
        for nested in ('annotation="target[value]"', "annotation{target[value]}",
                       "other[x] annotation(target[value])"):
            goal = self.agent.goal("target", tool="auto", args=nested, exact=True)
            with self.subTest(nested=nested), patch.object(agent_tools, "execute", side_effect=AssertionError):
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_record_selection_preserves_field_boundaries_until_a_passage_is_selected(self):
        field = "target[R3]"
        for nested in (f'note="{field}"', f"note({field})", f"note[key[K] {field}]"):
            brief = "station " + nested
            for job in (source_ref.record(nested),
                        dict(text=brief, selection=source_ref.records(brief)),
                        dict(text=brief, selection=source_ref.records(brief, by_format=True))):
                with self.subTest(nested=nested, job=job):
                    key = self.agent.goal("station", tool="Target", exact=True, **job)
                    with patch.object(agent_tools, "execute", side_effect=AssertionError("Nested read")):
                        self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
            self.agent.replan(key, tool="Target", selection=source_ref.locate(brief, field))
            self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "R3")

    def test_compiled_input_is_bound_before_use_and_rechecked_at_delivery(self):
        field = "target[fresh]"
        note = 'note="target[old]"'
        for record in (note + " " + field, field + " " + note):
            for deciding in (False, True):
                with self.subTest(record=record, deciding=deciding):
                    goal = self.agent.goal("target", tool="auto", text=record, exact=True)
                    self.h.reply("select:1", body=record)
                    result = self.agent.run(goal=goal, steps=1, decide=deciding,
                                            route=fixture.LLAMA if deciding else "")
                    self.assertEqual(result["state"], "ready", result)
                    with self.agent.store() as db:
                        plan = agent_local.checkpoint(db, goal, 0)
                    expected = record if record.startswith(field) else field
                    ref = plan.get("input_ref")
                    self.assertEqual(source_ref.read(record, ref) if ref else record, expected)
                    with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as invoke:
                        answer = Agent(self.agent.path).run(goal=goal, steps=2)
                        self.assertEqual(answer["text"], "fresh")
                        self.assertEqual(answer, Agent(self.agent.path).run(goal=goal, steps=2))
                        invoke.assert_called_once()
                        self.assertEqual(invoke.call_args.args[4], expected)

    def test_record_label_is_distinct_from_a_field_value_or_a_longer_label(self):
        other, longer, exact = "Tag 5 memo[Tag 7] target[X]", "Tag 70 target[Z]", "Tag 7 target[Y]"
        for left, right, state in ((other, longer, "help"), (exact, longer, "completed"),
                                   (exact, other, "completed"), (exact, "Tag 7: target[Z]", "help")):
            for lines in ((left, right), (right, left)):
                log = "\n".join(lines)
                for route in agent_models.LOCAL:
                    key = self.agent.goal("Tag 7", tool="Target", text=log, exact=True,
                                          selection=source_ref.records(log))
                    with self.subTest(route=route, lines=lines):
                        result = self.agent.run(goal=key, route=route, steps=3)
                        self.assertEqual(result["state"], state)
                        if state == "completed":
                            self.assertEqual(result["text"], "Y")
                        else:
                            self.assertEqual(Agent(self.agent.path).run(goal=key, decide=True), result)

    def test_demonstrated_pair_ends_at_the_delimiter(self):
        for opening, closing in ("[]", "［］", "﹛﹜", "「」", "⟨⟩", "“”", "«»"):
            def field(value):
                return f"mass{opening}{value}{closing}"

            with self.subTest(delimiters=(opening, closing)):
                examples = [dict(input=prefix + field(value) + ".", output=value)
                            for prefix, value in (("r ", "cyan"), ("w:", "blue"))]
                method = self.agent.synthesize("Sample " + opening, examples, objective="Read mass")
                text = f"{field('gold')} {opening}large{closing}."
                task = self.agent.goal("Read mass", tool=method["id"], exact=True, **source_ref.record(text))
                self.assertEqual(self.agent.run(goal=task, steps=3).get("text"), "gold")
                text = f"other{opening}raw{closing} " + field("indigo")
                task = self.agent.goal("Read mass", tool=method["id"], exact=True, **source_ref.record(text))
                self.assertEqual(self.agent.run(goal=task, steps=3).get("text"), "indigo")

    def test_selection_preserves_the_complete_key(self):
        for join in ("_", "-", ".", "‿", "‐", "‑", "—", "－", "'", "’", "＇", "\u0301’"):
            name = f"rack{join}target"
            text = f"entry {name}[violet]"
            with self.subTest(name=name):
                self.assertEqual(agent_synthesis.label(name+"["), (0, name))
                self.assertTrue(agent_synthesis.cuts_key(text, text.index("target")))
                self.assertTrue(agent_synthesis.cuts_key(text, len("entry rack")))
                for selected in (text, "target[violet]"):
                    goal = self.agent.goal("Target", tool="Target", exact=True, args=text,
                                           selection=source_ref.locate(text, selected))
                    with patch.object(agent_tools, "execute", side_effect=AssertionError("Partial key")):
                        self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
                paired = text + " target[gold]"
                goal = self.agent.goal("Target", tool="Target", exact=True, **source_ref.record(paired))
                self.assertEqual(self.agent.run(goal=goal, steps=3).get("text"), "gold")

    def test_a_later_delimiter_cannot_grant_a_partial_key(self):
        for left, right in ("‘’", "“”", "«»"):
            name = f"rack{left}target"
            prefix = name + "[violet]"
            for extension in (f" note[teams{right} priority]", f' note="teams{right} priority"',
                              f"\r\nteams{right} priority", f" teams{right} priority"):
                text = prefix + extension
                with self.subTest(text=text):
                    cut = text.index("target")
                    self.assertTrue(agent_synthesis.cuts_key(text, cut))
                    self.assertTrue(agent_synthesis.cuts_key(text, cut-1))
                    task = self.agent.goal("Target", tool="Target", exact=True, args=text,
                                           selection=source_ref.locate(text, "target[violet]"))
                    self.assertEqual(self.agent.run(goal=task, steps=3)["state"], "help")
            # A choice of the entire delimited value is explicit, even when
            # the opener touches its key. A shorter choice above is not.
            text = prefix + right + " target[gold]"
            task = self.agent.goal("Target", tool="Target", exact=True, args=text,
                                   selection=source_ref.locate(text, "target[violet]"))
            self.assertEqual(self.agent.run(goal=task, steps=3).get("text"), "violet")
            paired = prefix + " target[gold]" + f" note[teams{right} priority]"
            self.assertEqual(agent_synthesis.label(name+"["), (0, name))
            task = self.agent.goal("Target", tool="Target", exact=True, **source_ref.record(paired))
            self.assertEqual(self.agent.run(goal=task, steps=3).get("text"), "gold")

    def test_declared_name_with_an_internal_quote_keeps_its_identity(self):
        for i,(left,right) in enumerate(("‘’","“”","«»")):
            field = "north"+left+"wing"
            samples = [dict(input=f"p {field}[R5]!",output="R5"), dict(input=f"q:{field}[S8].",output="S8")]
            title = f"Wing {i}"
            self.assertTrue(self.agent.synthesize(title,samples,objective=field)["ok"])
            for a,b in (("S1","T2"),("T2","S1")):
                text = f"{field}[{a}] {field}[{b}] members{right} log"
                goal = self.agent.goal(field, tool=title, exact=True, **source_ref.record(text))
                with patch.object(agent_tools,"execute",side_effect=AssertionError("Conflicting entries")):
                    self.assertEqual(self.agent.run(goal=goal,steps=3)["state"], "help")
                self.agent.replan(goal,tool=title,selection=source_ref.locate(text,f"{field}[{b}]"))
                self.assertEqual(self.agent.run(goal=goal,steps=3)["text"], b)
            unique = f'{field}[T2] members{right} log'
            goal = self.agent.goal(field, tool=title, exact=True, **source_ref.record(unique))
            self.assertEqual(self.agent.run(goal=goal,steps=3)["text"], "T2")

    def test_adjacent_identifiers_cannot_conceal_a_second_value(self):
        for count in (1, 2, 4):
            joined = "item‘code[old] " * count
            end = "authors’ comments " * count
            with self.subTest(count=count):
                text = "target[x] " + joined + "target[y] " + end
                task = self.agent.goal("Target", tool="auto", exact=True, **source_ref.record(text))
                with patch.object(agent_tools, "execute", side_effect=AssertionError("Ambiguous record")):
                    self.assertEqual(self.agent.run(goal=task, steps=3)["state"], "help")
                self.agent.replan(task, tool="Target", selection=source_ref.locate(text, "target[y]"))
                self.assertEqual(Agent(self.agent.path).run(goal=task, steps=3)["text"], "y")

    def test_row_names_use_the_same_boundary_as_field_names(self):
        label = "Row E"
        for suffix in ("\u0301", "‿8", "–8", "\u200d7", "7", "'K", "’K", ""):
            brief = f"{label}{suffix} target[North]\n{label} target[South]"
            goal = self.agent.goal(label, tool="Target", text=brief, exact=True,
                                   selection=source_ref.records(brief))
            answer = self.agent.run(goal=goal, steps=3)
            with self.subTest(suffix=suffix):
                if suffix:
                    self.assertEqual(answer.get("text"), "South", answer)
                else:
                    self.assertEqual(answer["state"], "help")

    def test_a_copy_within_another_value_is_not_an_extra_row(self):
        target = "Tag 8 target[Zulu]"
        other = "Tag 15 note[" + target + "]"
        for rows in ((target, other), (other, target), (target, target)):
            for by_format in (False, True):
                brief = "\r\n".join(rows)
                goal = self.agent.goal("Tag 8", tool="Target", text=brief, exact=True,
                                       selection=source_ref.records(brief, by_format=by_format))
                with self.subTest(rows=rows, by_format=by_format), patch.object(
                        agent_tools, "execute", wraps=agent_tools.execute) as run:
                    result = self.agent.run(goal=goal, steps=1)
                    if rows[0] == rows[1]:
                        self.assertEqual(result["state"], "help")
                        run.assert_not_called()
                        continue
                    self.assertEqual(result["state"], "ready")
                    with self.agent.store() as db:
                        plan = agent_local.checkpoint(db, goal, 1)  # Declaring rows records the input first.
                    self.assertEqual(plan["selection"], source_ref.line(brief, rows.index(target) + 1))
                    result = Agent(self.agent.path).run(goal=goal, steps=2)
                    self.assertEqual(result["text"], "Zulu")
                    self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3), result)
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[4], target)

    def test_quoted_punctuation_cannot_release_an_example_into_the_record(self):
        for name in ("Carriers’", "Engineers’", "Gärtner’"):
            note = f"remark=“{name} old target[R7]”"
            for text in (note, note + " target[G3]", "target[G3] " + note):
                key = self.agent.goal("target", tool="auto", exact=True, **source_ref.record(text))
                with self.subTest(text=text):
                    result = self.agent.run(goal=key, steps=3)
                    if text == note:
                        self.assertEqual(result["state"], "help")
                        self.agent.replan(key, tool="Target", selection=source_ref.locate(text, "target[R7]"))
                        self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "R7")
                    else:
                        self.assertEqual(result["text"], "G3")

    def test_a_name_cannot_reenable_an_unverifiable_binding(self):
        samples = [dict(input=f"{prefix}value［{v}］.", output=v)
                   for prefix, v in (("a ", "East"), ("b:", "West"))]
        old = agent_synthesis.proposal("Compass", samples)
        old["source"] = agent_synthesis._compile([("value［", "］.")], field=True)
        with patch.object(agent_synthesis, "proposal", return_value=old):
            item = self.agent.synthesize("Compass", samples, objective="Compass")
        self.assertTrue(item["ok"])
        for tool in ("Compass", item["id"], "auto"):
            goal = self.agent.goal("Compass", tool=tool, exact=True,
                                   **source_ref.record("value［South］ ［wet］."))
            with patch.object(agent_tools, "execute", side_effect=AssertionError):
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
                self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["state"], "help")

    def test_key_and_value_use_the_same_quotation_boundaries(self):
        examples = [dict(input="#[East]!", output="East"), dict(input="&[West]?", output="West")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Marker", examples))
        for left, right in ('""', '“”', '«»', '「」'):
            for name in ("captain’s text", "she said “hello”", "merchants’ code", "O'Neil", "N.　河"):
                sample = f"{left}{name}{right} : [Grey]"
                with self.subTest(sample=sample):
                    self.assertTrue(agent_discovery.ambiguous_input(reader, sample, scoped=True))
                    self.assertTrue(agent_discovery.ambiguous_input(reader, sample + " [Red]", scoped=True))
                    self.assertFalse(agent_discovery.ambiguous_input(reader, "[Red] " + sample, scoped=True))

    def test_anonymous_and_named_delimiters_have_different_owners(self):
        for left, right in ("<>", "[]", "{}"):
            def token(value):
                return left + value + right

            examples = [dict(input=prefix + token(v) + suffix, output=v)
                        for prefix, v, suffix in (("#", "red", "!"), ("&", "blue", "?"))]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Marker", examples))
            free, other = token("green"), token("grey")
            for sep in ("alias", '"alias" = ', "alias:", "“alias”:", "alias：", "“alias”＝"):
                named = sep + other
                for text in (named, named + " " + free, other + " " + free):
                    self.assertTrue(agent_discovery.ambiguous_input(reader, text, scoped=True), text)
                self.assertFalse(agent_discovery.ambiguous_input(reader, free + " " + named, scoped=True))

    def test_evidence_for_a_variable_slot_is_local_to_each_reader(self):
        def example(prefix, key, value):
            return dict(input=f"{prefix}{key}[{value}]", output=value)
        tool = agent_synthesis.proposal("My slot", [example("A ", "date", "one"), example("B:", "size", "two")])
        a = example("c ", "count", "yellow")
        b = example("d ", "mode", "green")
        for tests, compatible in (([a, b], True), ([a], False), ([a, dict(input="![blue]", output="blue")], False)):
            reader = agent_synthesis.reader(dict(tool, tests=tests))
            self.assertEqual(bool(reader.get("field_slot")), compatible)
            self.assertNotIn("count", json.dumps(reader))
            self.assertEqual(agent_discovery.ambiguous_input(reader, "rate[white]", scoped=True), not compatible)
            self.assertTrue(agent_discovery.ambiguous_input(reader, "rate[white] size[blue]", scoped=True))

    def test_prose_marker_keeps_word_boundaries_on_both_sides_of_selection(self):
        examples = [dict(input=f"light is {v}.", output=v) for v in ("gold", "lime")]
        self.agent.synthesize("Light", examples, objective="Extract hue")
        quote = "light is amber."
        for prefix, ok in (("day", False), ("d\u0301", False), ("x_", False),
                           ("entry.", True), ("entry—", True), ("two! ", True)):
            source = prefix + quote
            for passage in (quote, source):
                with self.subTest(prefix=prefix, passage=passage):
                    key = self.agent.goal("Extract hue", tool="Light", args=source, exact=True,
                                          selection=source_ref.locate(source, passage))
                    result = self.agent.run(goal=key, steps=3)
                    self.assertEqual(result.get("text") if ok else result["state"], "amber" if ok else "help")

    def test_an_excerpt_cannot_cut_the_leading_word_of_a_compiled_marker(self):
        examples = [dict(input="A active part[one]!", output="one"), dict(input="B:active part[two]?", output="two")]
        self.agent.synthesize("Active", examples, objective="Choose")
        quote = "active part[yellow]"
        for prefix, ok in (("in", False), ("non-", False), ("off‑", False), ("“in", False),
                           ("O‘", False), ("d’", False), ("own:", True), ("", True)):
            source = prefix + quote
            key = self.agent.goal("Choose", tool="Active", args=source, exact=True,
                                  selection=source_ref.locate(source, quote))
            with self.subTest(prefix=prefix), patch.object(agent_tools, "execute", wraps=agent_tools.execute) as call:
                result = self.agent.run(goal=key, steps=3)
                self.assertEqual(result.get("text") if ok else result["state"], "yellow" if ok else "help")
                self.assertEqual(call.call_count, int(ok))

    def test_opaque_marker_cannot_read_inside_a_group_or_quoted_name(self):
        examples = [dict(input="#<East>!", output="East"), dict(input="&<West>?", output="West")]
        reader = agent_synthesis.reader(agent_synthesis.proposal("Direction", examples))
        self.assertFalse(reader["fields"])
        for sample in ('"<North>"', '“<North>”', '(nested <North>)', 'doc[<North>]', '<other <North>>'):
            for suffix in ("", " <South>"):
                self.assertTrue(agent_discovery.ambiguous_input(reader, sample + suffix, scoped=True))
            self.assertFalse(agent_discovery.ambiguous_input(reader, "<South> " + sample, scoped=True))

    def test_delimiter_can_border_a_value_but_cannot_read_from_it(self):
        for tail in ("", "@x"):
            def sample(color, country):
                return dict(input=f"code[{color}{tail}] place[{country}]", output=country)
            examples = [sample("red", "Kenya"), sample("blue", "Italy")]
            reader = agent_synthesis.reader(agent_synthesis.proposal("Location", examples))
            record = sample("yellow", "Norway")["input"]
            self.assertEqual(agent_discovery.ambiguous_input(reader, record, scoped=True), bool(tail))
            self.assertTrue(agent_discovery.ambiguous_input(reader, "log(" + record + ")", scoped=True))

    def test_literal_reader_requires_its_own_opening_and_a_unique_complete_value(self):
        for body in ("target(x)", "target[]", "target[x] target[y]", "outer(inner(x) target[y])",
                     'target["x" note[y]', "target['x'"):
            for inputs in (dict(args=body), source_ref.record(body)):
                key = self.agent.goal("target", tool="auto", exact=True, **inputs)
                with self.subTest(inputs=inputs), patch.object(agent_tools, "execute", side_effect=AssertionError):
                    self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")

    def test_a_quote_in_another_token_cannot_change_the_chosen_key(self):
        part = "target[old]"
        for left, right in ("‘’", "“”", "«»"):
            for other in (f" A{right}B[id]", f" meta={left}old{right}", f" meta{left}old{right}"):
                body = f"A{left}{part}{other} target[new]"
                with self.subTest(body=body):
                    self.assertTrue(agent_synthesis.cuts_key(body, 2))
                    key = self.agent.goal("target", tool="auto", exact=True, **source_ref.record(body))
                    self.assertEqual(self.agent.run(goal=key, steps=3).get("text"), "new")
                    key = self.agent.goal("target", tool="auto", exact=True, args=body,
                                          selection=source_ref.locate(body, part))
                    with patch.object(agent_tools, "execute", side_effect=AssertionError):
                        self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
            body = f"note{left}{part}{right} target[new]"
            with self.subTest(body=body):
                key = self.agent.goal("target", tool="auto", exact=True, **source_ref.record(body))
                self.assertEqual(self.agent.run(goal=key, steps=3).get("text"), "new")

    def test_a_join_in_a_name_cannot_hide_a_separate_competing_field(self):
        for left, right in ("‘’", "“”", "«»"):
            for gap in (" ", "\r\n"):
                data = f"target[A] m{left}target[B] target[C]{gap}editors{right} notes"
                with self.subTest(data=data):
                    key = self.agent.goal("target", tool="auto", exact=True, **source_ref.record(data))
                    with patch.object(agent_tools, "execute", side_effect=AssertionError("Ambiguous input")):
                        self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
                    key = self.agent.goal("target", tool="auto", exact=True, args=data,
                                          selection=source_ref.locate(data, "target[C]"))
                    self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "C")

    def test_quoted_data_cannot_hide_a_second_value_or_create_a_surface_field(self):
        for body in ("owner[O'Neil] target[A] supplier[D'Arcy] target[B]",
                     'memo="other="inside" target[A]"', '"target[A]"', "(target[A])", '“target[A]”',
                     "memo=‘target[A]’", "〈target[A]〉", "（target[A]）"):
            for inputs in (dict(args=body), source_ref.record(body)):
                key = self.agent.goal("target", tool="auto", exact=True, **inputs)
                with self.subTest(body=body, inputs=inputs), patch.object(agent_tools, "execute", side_effect=AssertionError):
                    self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
        for data in ("owner[O'Neil]", "owner=“D’Arcy”", "height[6' 2\"]", r'memo="earlier \"target[B]\""'):
            key = self.agent.goal("target", tool="auto", args=data+" target[A]", exact=True)
            with self.subTest(data=data):
                self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "A")

    def test_contextual_reader_must_consume_the_selected_occurrence(self):
        examples = [dict(input=f"active unit[{v}]", output=v) for v in ("East", "West")]
        self.assertTrue(self.agent.synthesize("Unit", examples, objective="Unit", purpose="Read unit")["ok"])
        visible, quoted = "active unit[South]", 'note="active unit[North]"'
        for packet in ("unit[West]", "inactive unit[South]", "unit[West] "+quoted, quoted+" "+visible):
            key = self.agent.goal("unit", tool="auto", exact=True, **source_ref.record(packet))
            with self.subTest(packet=packet), patch.object(agent_tools, "execute", side_effect=AssertionError):
                self.assertEqual(self.agent.run(goal=key, steps=3)["state"], "help")
        for passage in (visible, visible+" "+quoted):
            key = self.agent.goal("unit", tool="auto", exact=True, **source_ref.record(passage))
            self.assertEqual(self.agent.run(goal=key, steps=3)["text"], "South")

    def test_declared_format_ignores_row_order_and_lexical_score(self):
        rows = ["target[X2]", "Measurement reference"]
        for order in (rows, rows[::-1]):
            brief = "\r\n".join(order)
            for route in agent_models.LOCAL:
                key = self.agent.goal("Read measurement", tool="Target", exact=True, text=brief,
                                      selection=source_ref.records(brief, by_format=True))
                with self.subTest(order=order, route=route):
                    self.assertEqual(self.agent.run(goal=key, route=route, steps=3)["text"], "X2")
                    self.assertEqual(Agent(self.agent.path).run(goal=key, steps=3)["text"], "X2")

    def test_a_ranked_record_needs_unambiguous_support_before_invoking(self):
        for route in agent_models.LOCAL:
            for query, competing in (("Rack Z", "Rack B"), ("Rack A", "Rack A")):
                records = ["Rack A target[C1]", competing + " target[C2]"]
                for order in (records, records[::-1]):
                    brief = "\n".join(order)
                    goal = self.agent.goal(query, text=brief, tool="Target", exact=True,
                                           selection=source_ref.records(brief))
                    with self.subTest(brief=brief, route=route, query=query):
                        for a in (self.agent, Agent(self.agent.path)):
                            self.assertEqual(a.run(goal=goal, route=route, steps=3)["state"], "help")
                        self.agent.replan(goal, tool="Target", selection=source_ref.line(brief, 2))
                        self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], order[1][-3:-1])

    def test_format_is_a_caller_choice_and_must_identify_one_row(self):
        rows = "info ready\nreading target[X2]"
        declared = source_ref.records(rows, by_format=True)
        with self.assertRaises(ValueError):
            source_ref.resolve(rows, None, dict(declared, match="unknown"))
        for brief, match, expected in ((rows, True, "X2"), (rows, False, None),
                                       (rows + "\nreading target[Z2]", True, None),
                                       ("info ready\nother[X2]", True, None)):
            with self.subTest(brief=brief, match=match):
                key = self.agent.goal("Which reading?", tool="Target", exact=True, text=brief,
                                      selection=source_ref.records(brief, by_format=match))
                with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as run:
                    for person in (self.agent, Agent(self.agent.path)):
                        result = person.run(goal=key, steps=3)
                        self.assertEqual(result["state"], "completed" if expected else "help", result)
                        self.assertEqual(result.get("text"), expected)
                    self.assertEqual(run.call_count, int(bool(expected)))

    def test_an_authoring_objective_cannot_resolve_a_missing_or_repeated_subject(self):
        objective = "Read grade for reel 59"
        samples = [dict(input=f"{p} grade[{v}]", output=v) for p, v in (("reel 59", "X"), ("b", "Y"))]
        self.agent.synthesize("Grade", samples, objective=objective)
        for query, packet in ((objective, "reel 51 grade[B]"), ("reel 59", "reel 590 grade[C]"),
                              ("reel 59", "reel 59 grade[D]\nreel 59: grade[A]")):
            goal = self.agent.goal(query, tool="Grade", text=packet, exact=True,
                                   selection=source_ref.records(packet))
            with self.subTest(packet=packet), patch.object(agent_tools, "execute", side_effect=AssertionError):
                self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")

    def test_record_declaration_runs_only_the_chosen_line_and_stays_bound(self):
        record = "Target failure target[C2]"
        log = "Unrelated target[A1]\r\n" + record
        with self.assertRaises(ValueError):
            source_ref.records(" \r\n")
        options = dict(tool="Target", exact=True, selection=source_ref.records(log))
        with self.assertRaises(ValueError):
            self.agent.goal("Target", text=log + "!", **options)
        with self.assertRaises(ValueError):
            self.agent.goal("Target", args=log, **options)
        goal = self.agent.goal("Target failure", text=log, **options)
        with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as run:
            self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
            agent = Agent(self.agent.path)
            self.assertEqual(agent.run(goal=goal, steps=2)["text"], "C2")
            self.assertEqual(Agent(self.agent.path).run(goal=goal)["text"], "C2")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[4], record)

    def test_preserve_distinct_keys_in_either_order_even_on_reopen(self):
        examples = [dict(input=f"{i} TARGET[{v}]", output=v) for i, v in enumerate(("X", "Z"))]
        self.assertTrue(self.agent.synthesize("Second", examples, objective="Second")["ok"])
        for packet in ("TARGET[X] target[Y]", "target[Y] TARGET[X]"):
            for name, expected in (("target","Y"), ("TARGET","X")):
                goal = self.agent.goal(name, tool="auto", args=packet, exact=True)
                self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], expected)
                self.assertEqual(Agent(self.agent.path).run(goal=goal)["text"], expected)

    def test_source_is_part_of_the_original_independent_evaluation(self):
        text = "target[one]\ntarget[two]"
        def task(n):
            return self.agent.goal("Target", text=text, tool="Target", exact=True,
                                   selection=source_ref.line(text, n),
                                   evaluation=dict(reviewer="auditor", check_id="start", expected="one"))
        original = task(1)
        with self.assertRaises(ValueError):
            task(2)
        self.assertEqual(self.agent.run(goal=original, steps=3)["text"], "one")

    def test_both_orders_and_deliveries_pin_only_the_selected_record_after_reopen(self):
        for exact in (True, False):
            for separator in (" ", "\n"):
                for rows in ((self.earlier, self.chosen), (self.chosen, self.earlier)):
                    with self.subTest(exact=exact, separator=separator, first=rows[0]):
                        packet = separator.join(rows)
                        part = source_ref.locate(packet, self.chosen)
                        goal = self.agent.goal(self.question, text=packet, tool="Target", selection=part, exact=exact)
                        self.assertEqual(self.agent.run(goal=goal)["next"], "tool")
                        with self.agent.store() as db:
                            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
                            self.assertEqual(agent_discovery.argument(db, row), self.chosen)
                        answer = Agent(self.agent.path).run(goal=goal, steps=2)
                        self.assertEqual(answer["text"], "arm64")

    def test_revised_record_can_be_chosen_without_changing_the_packet(self):
        for subject,sibling in (("7", "70"), ("A","A-3"), ("Q—β","Q"), ("A+B","AA"), ("Ō", "Ω")):
            for current in ("title", "12", "C/4"):
                packet = f"{subject}: target[old]. {sibling}: target[peer]. ✓ {subject} → target[{current}]."
                question = f"What's current for {subject}?"
                goal = self.agent.goal(question, args=packet, tool="Target", exact=True)
                self.assertEqual(self.agent.run(goal=goal)["state"], "help")
                self.agent.replan(goal, tool="Target", selection=source_ref.locate(packet, packet[packet.index("✓"):]))
                with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as invoke:
                    self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=3)["text"], current)
                    self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], current)
                    invoke.assert_called_once()
                    self.assertNotIn("target[old]", invoke.call_args.args[4])
                    self.assertNotIn("target[peer]", invoke.call_args.args[4])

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
                goal=self.agent.goal(q, args=packet, tool="auto", exact=True)
                result=self.agent.run(goal=goal, steps=3)
                self.assertEqual(result["state"], "help")

    def test_open_assignment_needs_explicit_scope_even_with_literal_method(self):
        for label in ("memo", "τ9", "payload"):
            passage = "target[amd64]"
            document = f"{label}: {passage}"
            goal = self.agent.goal("Target", args=document, tool="Target", exact=True)
            self.assertEqual(self.agent.run(goal=goal, steps=3)["state"], "help")
            self.agent.replan(goal, tool="Target", selection=source_ref.locate(document, passage))
            self.assertEqual(self.agent.run(goal=goal, steps=3)["text"], "amd64")

    def test_syntax_consumed_by_the_learned_marker_is_not_another_field(self):
        for separator in (": select ", "= metric ", ": numéro "):
            def example(tag, value):
                return dict(input=f"{tag}{separator}{value}!", output=value)
            program = agent_synthesis.proposal("Reader", [example("r", "brown"), example("x", "jade")])
            contract = agent_synthesis.reader(program)
            text = example("z", "plum")["input"]
            self.assertFalse(agent_discovery.ambiguous_input(contract, text))
            for other in ("memo: " + text, text + " next=other", text + " " + text):
                self.assertTrue(agent_discovery.ambiguous_input(contract, other))

    def test_legacy_guessed_boundary_holds_before_spending_or_delivery(self):
        # Start from an otherwise executable, unambiguous checkpoint. The
        # legacy flag must independently stop both execution and delivery.
        for steps in (1, 2):
            goal = self.agent.goal("Target", args="target[amd64]", tool="Target", exact=True)
            self.assertEqual(self.agent.run(goal=goal, steps=steps)["state"], "ready")
            # A migration must be safe even if the old reader ran just before shutdown.
            with self.agent.store(write=True) as db:
                plan = agent_local.checkpoint(db, goal, 0)
                db.execute("UPDATE checkpoints SET value=? WHERE goal=? AND step=0",
                           (json.dumps(dict(plan, select_record=True)), goal))
            with patch.object(agent_wasm, "run", side_effect=AssertionError("Unexpected dispatch")):
                self.assertEqual(Agent(self.agent.path).run(goal=goal, steps=2)["state"], "help")

    def test_model_must_supply_a_verbatim_passage_to_choose_part_of_the_brief(self):
        for separator in (" ", "\r\n"):
            packet = self.earlier + separator + self.chosen
            for quote, expected in ((self.chosen, "completed"), ("target[invented]", "help"),
                                    ("Build 8:", "help"), (packet,"help")):
                with self.subTest(separator=separator, quote=quote):
                    goal = self.agent.goal(self.question, text=packet, tool="auto", exact=True)
                    choice = {"line":2} if separator != " " else {}
                    self.h.reply("select:1", body=quote, **choice)
                    with patch.object(agent_tools, "execute", wraps=agent_tools.execute) as invoke:
                        result = self.agent.run(goal=goal, route=fixture.LLAMA, decide=True, steps=3)
                        self.assertEqual(result["state"], expected, result)
                        if expected == "completed":
                            self.assertEqual(result["text"], "arm64")
                            self.assertEqual(invoke.call_args.args[4], self.chosen)
                        else:
                            invoke.assert_not_called()

    def test_local_argument_matches_alphanumeric_record_without_entering_model_input(self):
        for structured in (False, True):
            self.h.reply("use:1")
            goal = self.agent.goal("Read the architecture for run Z-9.", tool="Target", exact=True,
                                   args=(doc := "run Z-99: target[wrong]. run Z-9: target[chip42]."),
                                   selection=source_ref.locate(doc,"target[chip42]"))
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
                                           args=packet, tool="Location", exact=True,
                                           selection=source_ref.locate(packet, "order 2: region[East]." if number=="2"
                                                                       else "order 3: billing_region[West]."))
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
            sign_release(db, reviewer, *pair, now=t.now, reason="Independent tests passed.")
        goal = self.goal()
        with t.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            self.options = agent_decisions._methods(db, t.agent.actor, row, self.packet, t.agent)
            choices = agent_decisions.Choices(self.options, {}, {}, 0, 0, "")
            self.menu = json.loads(agent_decisions._prompt(row, choices))["methods"]
        self.assertEqual(t.agent.run(goal=goal, steps=3)["state"], "help")

    def goal(self):
        return self.t.goal(**source_ref.record(self.packet), contacts={})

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

    def test_shared_execution_receives_only_the_verified_model_selection(self):
        t = self.t
        record = "run 23: crate[driver] package[ledger] @3"
        packet = "run 22: crate[other] package[elsewhere] @4. " + record
        goal = t.agent.goal("Which crate name failed on run 23?", text=packet,
                            tool="auto", shared=True, exact=True, contacts={})
        with t.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            methods = agent_decisions._methods(db, t.agent.actor, row, None, t.agent)
        self.assertEqual({m["actor"] for m in methods.values()}, {"protocol", "auxpow"})
        action = next(k for k, m in methods.items() if m["actor"] == "auxpow")
        t.h.reply(action.replace("use:", "select:"), body=record)
        decision = t.decision(goal)
        self.assertEqual(decision["state"], "ready", decision)
        t.reopen()
        with patch.object(t.reader, "use_shared", wraps=t.reader.use_shared) as invoke:
            result = t.agent.run(goal=goal, steps=2)
            self.assertEqual(result["text"], "driver")
            invoke.assert_called_once()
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
            sign_release(db, reviewer, *pair, now=t.now, reason="Independent tests passed.")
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
                                        shared=True, contacts={}, exact=True, **source,
                                        selection=source_ref.locate(packet, chosen) if middle==chosen else None)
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
            sign_release(db, reviewer, *pair, now=self.now, reason="Fresh tests passed.")

    def test_verified_field_with_unrelated_title_survives_transfer_and_restart(self):
        card, = self.agent.search("Architecture")
        self.assertEqual(card["reader"], dict(field="target", scope="record", bounded=True,
                                              version=2, forms=[["target[", "]"]]))
        for private in ("tests", "source", "armv7", "mips", "riscv", "amd64"):
            self.assertNotIn(private, str(card))
        for structured in (False, True):
            for row in ("build 8: previous_target[x86] target[arm64].",
                        "build 8: target[arm64] previous_target[x86]."):
                goal = self.agent.goal(Records.question, args=(doc := "build 81: target[wrong]. " + row),
                                       tool=card["id"], selection=source_ref.locate(doc,row),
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
                sign_release(db, reviewer, *pair, now=self.now, reason="Checked.")
        else:
            result = self.agent.synthesize(title, samples("aaa", "bbb"), objective=title, purpose=purpose)
            self.assertTrue(result["ok"])
        for packet in (source + " " + key, key + " " + source, missing):
            with self.subTest(title=title, remote=remote, packet=packet):
                goal = self.agent.goal(question, tool=title, args=packet, exact=True, shared=remote, contacts={},
                                       selection=source_ref.locate(packet,key) if packet!=missing else None)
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
                key = self.agent.goal("Read the status for booking 2.", tool="Booking status", args=source,
                                      selection=source_ref.locate(source,source),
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
            goal = self.agent.goal("Report part and state for job 2.", tool="Parts", args=packet,
                                  selection=source_ref.locate(packet,second) if packet!=first else None,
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
            sign_release(db, reviewer, *pair, now=self.now, reason="Fresh tests passed.")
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
            sign_release(db, reviewer, *pair, now=self.now, reason="Checked.")
        self.shared_id = tool["id"]

    def test_qualified_sibling_cannot_answer_for_either_provider_after_reopen(self):
        for remote in (True, False):
            for exact in (True, False):
                for selected in (self.shadowed, "build 8: target[arm64] previous_target[x86].",
                                 "build 8: previous_target[x86]."):
                    for pair in ((self.other, selected), (selected, self.other)):
                        with self.subTest(remote=remote, exact=exact, first=pair[0], selected=selected):
                            goal = self.agent.goal(self.question, tool=self.shared_id if remote else "Target",
                                               selection=source_ref.locate(" ".join(pair),selected),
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

    def test_offered_reader_never_discloses_its_training_data_or_private_input(self):
        goal = self.agent.goal(self.question, args=self.other + "\n" + self.shadowed,
                               shared=True, tool="auto", contacts={})
        self.h.reply("clarify", "Please provide the target by itself.")
        result = self.decision(goal)
        self.assertEqual((result["state"], result["action"]), ("help", "clarify"))
        sent = str(self.h.llama.request.call_args)
        self.assertIn("use:1",sent)
        for hidden in ( "armv7", "riscv", "previous_target"):
            self.assertNotIn(hidden, sent)

    def test_old_shared_plan_and_observation_hold_without_another_dispatch(self):
        for steps in (1, 2):
            goal = self.agent.goal(self.question, shared=True, exact=True, tool=self.shared_id, text=self.shadowed)
            with patch.object(agent_discovery, "projection", return_value=slice(None)):
                self.assertEqual(self.agent.run(goal=goal, steps=steps)["state"], "ready")
            self.reopen()
            with patch.object(self.reader, "use_shared", side_effect=AssertionError("Unexpected invocation")):
                self.assertEqual(self.agent.run(goal=goal, steps=2)["state"], "help")
