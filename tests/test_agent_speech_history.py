"""Authorized historical speech recall and current worker-owned voice, no central new speech."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_history, cloud_captions, cloud_voice
from studio import org_attendance, org_dialogue, org_knowledge, org_spoken, org_store, org_voice_access, org_voice_followup, org_peer_access
from tests import test_agent_memory_mail as mail, meet_fixtures as attendance
from tests.test_agent_mail_context import decision
from tests.native_signed_checks import reopen, unvalidated_fks


class Speech(TestCase):
    def setUp(self):
        worker = self.worker = mail.OwnerMemory()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        self.p, self.f, self.model = worker.p, worker.f, worker.model
        self.service = self.p.service
        clock = self.enterContext(patch.object(cloud_voice, "time", wraps=cloud_voice.time))
        clock.time.side_effect = lambda: self.p.now
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        self.assertTrue(agent_arrival.voice(self.f.a, self.p.exchange, enabled=True, worker=True)["enabled"])

    def say(self, *words, meeting=False, label=None):
        self.p.now += 1
        actor = self.f.member
        ticket = f"archived-worker-voice-{self.p.now}"
        # Historical pre-private-policy archive. Keep the exact current signer
        # pin for authorized read/withdraw. No new provider or central ingestion.
        lines = [{"id": str(i), "role": speaker, "from": i*1000, "to": i*1000+900, "text": text}
                 for i, (speaker, text) in enumerate(words)]
        with self.p.db() as db:
            org_spoken.install(db)
            who = org_store.member(db, actor)
            deployment = self.service.config.deployment
            pin = org_voice_access.require(db, actor, deployment)
            call_id = db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                remote,deployment,room) VALUES(%s,%s,%s,%s,%s,%s,'live',%s,'archived-receipt',%s,%s) RETURNING id""",
                (ticket, actor, "Meet" if meeting else "Studio call", who["sector"], self.p.now,
                 self.p.now + max(60,len(lines)+5), pin[1], deployment, "historical-meet" if meeting else "")).fetchone()[0]
            org_voice_access.bind(db, call_id, pin)
            call = db.execute("SELECT * FROM org_calls WHERE id=%s", (call_id,)).fetchone()
            self.p.now += len(lines)
            self.assertEqual(org_spoken.write(db,call,who,lines,self.p.now),len(lines))
        if label:
            captions = cloud_captions.Captions(None, "test", 0)
            captions.ingest([dict(speaker_uuid="a", speaker_name=label, timestamp_ms=0, duration_ms=900,
                                  transcription=dict(transcript=words[0][1]))], [], self.p.now)
            self.assertTrue(captions.reconcile(self.p.path, ticket))
        with self.p.db() as db:
            db.execute("UPDATE org_calls SET status='ended',finished=%s WHERE id=%s", (self.p.now,call_id))
        return call_id

    def history(self, query="", *, agent=None, **kwargs):
        data = agent_history.selector(query, **kwargs)
        return agent_arrival.call(agent or self.f.a, "history", data, self.p.exchange)["result"]

    def test_authorized_owner_and_self_reach_one_private_turn_after_restart(self):
        self.say(("user", "The compiler uses Magnolia."), ("assistant", "I checked the compiler on Arm."))
        event = self.worker.ask("What about the compiler?")
        self.model.return_value = mail.offer("Magnolia on Arm.", lesson="Check both targets.")
        self.worker.wake()
        cards = self.worker.packet()["your_memory"]["reminders"]
        speech, = [row["sources"] for row in cards if row["kind"] == "speech"]
        self.assertEqual({s["sender"] for s in speech}, {"you", "owner"})
        for item in speech:
            self.assertEqual(item["via"], "Studio call")
            self.assertRegex(item["ref"], r"^voice:[1-9][0-9]*$")
            self.assertLess(item["at"], self.p.now)
        self.assertIn("Magnolia", str(cards))
        sent, = self.worker.c.requests("deliver")
        self.assertEqual(sent["recall"], [event])
        self.assertNotIn("I checked the compiler", str(self.p.sent))
        self.assertNotIn(self.worker.secret, str(self.p.sent))
        self.assertNotIn("Magnolia", str(self.f.a.reflections()))
        self.assertIn("Magnolia on Arm.", str(self.f.history()))
        self.assertNotIn("Magnolia on Arm.", str(self.history()))
        self.worker.wake("idle")
        self.assertEqual(self.model.call_count, 1)

    def test_archived_speaker_names_remain_literal_and_private(self):
        entries=(("Esther","The review starts Monday."),("Astra","The van is parked."),
                 ("Astor","Bring the folder."),("Will","The train is early."),
                 ("İpek","The board is ready."),("Nia","Lunch is delayed."),
                 ("Ruth","Esther is checking the schedule."))
        for name,body in entries:
            self.say(("user",body),meeting=True,label=name)
        for name,body in entries[:5]:
            with self.subTest(name=name):
                result=self.history("What did "+name+" say?")["speech"]
                self.assertEqual((result[0]["display_name"],result[0]["text"]),(name,body))
                self.assertNotIn("speech",self.history(name,agent=self.p.agent))

    def test_incidental_speaker_name_cannot_displace_subject_evidence(self):
        topic="The orchid timetable moves to May."
        self.say(("user",topic),meeting=True,label="Nia")
        remarks=("The roof is painted.","Benches arrived.","Collect the samples.")
        for text in remarks:
            self.say(("user",text),meeting=True,label="Will")
        for query in ("Will the orchid timetable change?", "Could the orchid timetable change?"):
            with self.subTest(query=query):
                rows=self.history(query)["speech"]
                self.assertEqual((rows[0]["display_name"],rows[0]["text"]),("Nia",topic))
        rows=self.history("What did Will say?")["speech"]
        self.assertEqual([(r["display_name"],r["text"]) for r in rows],
                         [("Will",text) for text in reversed(remarks)])
        own="The orchid timetable moves to June."
        self.say(("user",own),meeting=True,label="Will")
        rows=self.history("What did Will say about the orchid timetable?")["speech"]
        self.assertEqual((rows[0]["display_name"],rows[0]["text"]),("Will",own))
        self.assertIn(("Nia",topic),[(r["display_name"],r["text"]) for r in rows])
        self.assertNotIn("speech",self.history("Will the orchid timetable change?",agent=self.p.agent))

    def test_natural_topic_and_deliberate_archived_speaker_selection(self):
        topic="The orchid timetable moves to May."
        alternate="The orchid timetable moves to June."
        self.say(("user",topic),meeting=True,label="Nia")
        self.say(("user",alternate),meeting=True,label="Ipek")
        self.say(("user","The orchid is lovely."),meeting=True,label="Will")
        competitors=(("Ruth","The orchid timetable postponement moves to June."),
                     ("Omar","The orchid timetable postponement needs review."),
                     ("Noor","The orchid timetable postponement was confirmed."))
        for name,text in competitors:
            self.say(("user",text),meeting=True,label=name)
        query="What did Nia say about the orchid timetable postponement?"
        for limit in (1,2,3):
            with self.subTest(limit=limit):
                rows=self.history(query,limit=limit)["speech"]
                self.assertEqual(len(rows),limit)
                self.assertTrue({r["display_name"] for r in rows}<={name for name,_ in competitors})
                selected=self.history(query,limit=limit,speakers=["Nia"])
                self.assertEqual(set(selected),{"items","before","speech"})
                self.assertEqual(selected["items"],[])
                self.assertEqual([(r["display_name"],r["text"]) for r in selected["speech"]],[("Nia",topic)])
        for limit in (1,3):
            rows=self.history("Will the orchid timetable postponement change?",limit=limit)["speech"]
            self.assertTrue({r["display_name"] for r in rows}<={name for name,_ in competitors})
        natural="What did Nia and Ipek say about the orchid timetable postponement?"
        rows=self.history(natural)["speech"]
        self.assertEqual({r["display_name"] for r in rows},{name for name,_ in competitors})
        selected=self.history(natural,speakers=["Nia","Ipek"])["speech"]
        self.assertEqual({(r["display_name"],r["text"]) for r in selected},{("Nia",topic),("Ipek",alternate)})
        self.assertEqual(len({r["ref"] for r in selected}),2)
        local=self.f.a.history(natural,transport=self.p.exchange,speakers=["Nia","Ipek"])
        self.assertEqual(set(local),{"studio"})
        self.assertEqual(local["studio"]["speech"],selected)
        self.assertEqual(agent_history.selector(natural),dict(action="history",query=natural,person="",group="",
                                                             direction="both",limit=10,before=0))
        self.assertEqual(self.history(speakers=["Unknown"]),{"items":[],"before":0})
        rows=self.history("What did Nia say?")["speech"]
        self.assertEqual((rows[0]["display_name"],rows[0]["text"]),("Nia",topic))
        self.assertNotIn("speech",self.history(query,speakers=["Nia"],agent=self.p.agent))
        for args in (dict(speakers=[]),dict(speakers=["Nia","nia"]),dict(speakers=["Nia","Ipek"],limit=1),
                     dict(speakers=["Nia"],person="owner"),dict(speakers=["Nia"],before=1),
                     dict(speakers=["Nia"],group="1"),dict(speakers=["Nia"],direction="sent")):
            with self.assertRaises(ValueError):
                agent_history.selector(**args)

    def test_explicit_speakers_keep_channel_words_in_the_archive_topic(self):
        retention = "DM retention lasts thirty days."
        agenda = "An agenda can shorten this call."
        for text in (retention, agenda, "Invoice retention lasts one year."):
            self.say(("user", text), meeting=True, label="Nia")
        self.say(("user", retention), meeting=True, label="Ipek")
        for query, expected in (("DM retention", retention), ("DM", retention),
                                ("how to shorten this call", agenda)):
            with self.subTest(query=query):
                page = self.history(query, speakers=["Nia"], limit=1)
                self.assertEqual(set(page), {"items", "before", "speech"})
                self.assertEqual(page["items"], [])
                row, = page["speech"]
                self.assertEqual((row["display_name"], row["text"]), ("Nia", expected))
                self.assertNotIn("speech", self.history(query))
        self.assertNotIn("speech", self.history("DM retention", speakers=["Unknown"]))
        self.assertNotIn("speech", self.history("DM retention", speakers=["Nia"], agent=self.p.agent))

    def test_speaker_selection_can_browse_without_a_search_term(self):
        lines=["The museum opens tomorrow.", "The artist has arrived."]
        for line in lines:
            self.say(("user", line), meeting=True, label="Emilia")
        self.say(("user", "A different attendee."), meeting=True, label="Blue")
        for options in ({}, {"query":""}, {"query":"   "}, {"query":"…"}):
            with self.subTest(options=options):
                rows=self.history(speakers=["Emilia"], **options)["speech"]
                self.assertEqual({(r["display_name"], r["text"]) for r in rows},
                                 {("Emilia",line) for line in lines})
        self.assertNotIn("speech", self.history(speakers=["Unknown"]))

    def test_speaker_scope_preserves_normalized_subject_over_later_question_words(self):
        earlier = "The harbour inspection changed colour."
        later = "What did we say about the parcel?"
        for text in (earlier, later):
            self.say(("user", text), meeting=True, label="Nia")
        self.say(("user", earlier), meeting=True, label="Pat")
        for query, expected in (("What did Nia say about the harbour inspection?", earlier),
                                ("color", earlier), ("parcel", later)):
            with self.subTest(query=query):
                row, = self.history(query, speakers=["Nia"], limit=1)["speech"]
                self.assertEqual((row["display_name"], row["text"]), ("Nia", expected))

    def test_speaker_topic_phrases_outrank_repeated_question_words(self):
        cases = (
            ("chat retention", "Chat retention lasts a month.",
             "What did we say about invoice retention?", "What did Mira say about chat retention?"),
            ("message color", "Set the message colour to green.",
             "What did we say about the canvas color?", "What did Mira say about message color?"),
            ("chat azul", "El chat azul abre mañana.",
             "¿Qué dijiste sobre el círculo azul?", "¿Qué dijiste sobre chat azul?"),
            ("registro del chat", "El registro del chat está listo.",
             "¿Qué dijiste del registro del taller?", "¿Qué dijiste del registro del chat?"),
        )
        for topic, expected, rival, question in cases:
            for text in (expected, rival):
                self.say(("user", text), meeting=True, label="Mira")
            for query in (topic, question):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=["Mira"], limit=1)["speech"]
                    self.assertEqual(row["text"], expected)
        row, = self.history("invoice retention", speakers=["Mira"], limit=1)["speech"]
        self.assertEqual(row["text"], cases[0][2])

    def test_selected_speaker_repeating_their_name_gets_no_extra_topic_credit(self):
        subject = "The meeting agenda is ready."
        question = "What did Alex say about the workshop agenda?"
        for text in (subject, question):
            self.say(("user", text), meeting=True, label="Alex")
        for query, expected in (("What did Alex say about the meeting agenda?", subject),
                                ("workshop agenda", question)):
            with self.subTest(query=query):
                row, = self.history(query, speakers=["Alex"], limit=1)["speech"]
                self.assertEqual(row["text"], expected)

    def test_complete_selected_label_filters_but_does_not_supply_a_topic(self):
        name = "Noël Park"
        lines = ["The park entrance opens at noon.", "Noël Park approved the exhibit."]
        for line in lines:
            self.say(("user", line), meeting=True, label=name)
        self.say(("user", "The ferry leaves at six."), meeting=True, label="Noel Park")
        for query in ("ferry", "Noël Park ferry", "What did Noël Park say about the ferry?"):
            with self.subTest(query=query):
                self.assertNotIn("speech", self.history(query, speakers=[name]))
        for query in ("", "Noël Park", "NOËL PARK…"):
            with self.subTest(query=query):
                rows = self.history(query, speakers=[name])["speech"]
                self.assertEqual([row["text"] for row in rows], lines[::-1])
        row, = self.history("park entrance", speakers=[name], limit=1)["speech"]
        self.assertEqual(row["text"], lines[0])
        labels = [name, "Noel Park"]
        rows = self.history("Noël Park and Noel Park", speakers=labels, limit=2)["speech"]
        self.assertEqual({row["display_name"] for row in rows}, set(labels))

    def test_subject_pairs_do_not_include_or_bridge_a_selected_label(self):
        expected = "La feria de libros empieza el martes."
        echo = "¿Qué dijo Amélie sobre la feria de flores?"
        plural = "The messages archive is ready."
        for line in (expected, echo, "El diario dijo feria de coches.", plural,
                     "What did Amélie say about the invoice archive?"):
            self.say(("user", line), meeting=True, label="Amélie")
        for query, answer in (("¿Qué dijo Amélie sobre la feria de libros?", expected),
                              ("feria de flores", echo),
                              ("What did Amélie say about the messages archive?", plural)):
            with self.subTest(query=query):
                row, = self.history(query, speakers=["Amélie"], limit=1)["speech"]
                self.assertEqual(row["text"], answer)

    def test_literal_qualifier_still_counts_when_a_longer_phrase_is_shared(self):
        expected = "The messages archive policy starts in July."
        rival = "What did Dani say about the invoice archive policy?"
        for line in (expected, rival):
            self.say(("user", line), meeting=True, label="Dani")
        for subject, answer in (("messages", expected), ("invoice", rival)):
            query = f"What did Dani say about the {subject} archive policy?"
            row, = self.history(query, speakers=["Dani"], limit=1)["speech"]
            self.assertEqual(row["text"], answer)

    def test_selected_name_can_also_be_a_literal_month_or_possessive(self):
        for name, first, second, queries, control in (
            ("May", "The orchid timetable moved to May.", "The orchid timetable moved to June.",
             ("May orchid timetable", "What was the orchid timetable in May?", "The orchid timetable in May",
              "What did May say about the May orchid timetable?"), "June orchid timetable"),
            ("May", "Our budget for May is approved.", "What did we say about the budget for June?",
             ("budget May", "What did we say about the budget for May?", "What was our budget in May?",
              "What's the budget for May?"), "June budget"),
            ("HTTP", "HTTP maintenance starts Sunday.", "Invoice maintenance starts Wednesday.",
             ("HTTP maintenance", "maintenance HTTP"), "invoice maintenance"),
            ("Pat", "The system tracks both Pat’s and Nia’s invoices.", "The system tracks Nia’s invoices.",
             ("Pat invoices", "What about Pat’s invoices?"), "Nia’s invoices"),
        ):
            for text in (first, second):
                self.say(("user", text), meeting=True, label=name)
            for query in (*queries, control, f"What did {name} say?"):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=[name], limit=1)["speech"]
                    self.assertEqual(row["text"], first if query in queries else second)
            self.assertNotIn("speech", self.history(f"{name} gazebo", speakers=[name]))

    def test_apostrophes_keep_names_intact_without_inventing_search_words(self):
        name = "O’Neill"
        lines = ["The invoices are for O'Neill.", "Nia’s invoices arrived.",
                 "Nia’s workshop begins Tuesday.", "S", "M"]
        for line in lines:
            self.say(("user", line), meeting=True, label=name)
        self.say(("user", "Different speaker."), meeting=True, label="O'Neill")
        for query in ("O'Neill's invoices", "What about O’Neill’s invoices?", "OʼNeill invoices"):
            with self.subTest(query=query):
                row, = self.history(query, speakers=[name], limit=1)["speech"]
                self.assertEqual((row["display_name"], row["text"]), (name, lines[0]))
        self.assertNotIn("speech", self.history("O’Neill’s telescope", speakers=[name]))
        for letter in ("S", "M"):
            row, = self.history(letter, speakers=[name])["speech"]
            self.assertEqual(row["text"], letter)
        for line in ("Our budget in May was approved.", "What’s the budget for June?"):
            self.say(("user", line), meeting=True, label="May")
        row, = self.history("What's the budget for May?", speakers=["May"], limit=1)["speech"]
        self.assertEqual(row["text"], "Our budget in May was approved.")

    def test_explicit_subject_can_consist_entirely_of_conversation_words(self):
        expected = "Los mensajes directos llegan mañana."
        rival = "¿Qué dijo Alex sobre las facturas?"
        for line in (expected, rival):
            self.say(("user", line), meeting=True, label="Alex")
        for query in ("mensajes directos", "¿Qué dijo Alex sobre los mensajes directos?", "facturas"):
            with self.subTest(query=query):
                row, = self.history(query, speakers=["Alex"], limit=1)["speech"]
                self.assertEqual(row["text"], rival if query == "facturas" else expected)

    def test_selected_marked_label_and_long_subject_use_whole_tokens(self):
        label = "عَلِيّ"
        line = f"{label} is leading the workshop."
        topic = "秋" * 92
        self.say(("user", line), meeting=True, label=label)
        self.say(("user", topic), meeting=True, label=label)
        self.say(("user", "Another person."), meeting=True, label="علي")
        for query in ("", label):
            rows = self.history(query, speakers=[label])["speech"]
            self.assertEqual([row["text"] for row in rows], [topic, line])
        for prefix in ("", label + " "):
            row, = self.history(prefix + topic, speakers=[label])["speech"]
            self.assertEqual(row["text"], topic)
            for miss in ("gazebo", "秋" * 65, "秋" * 91, "秋" * 93):
                with self.subTest(prefix=prefix, miss=miss):
                    self.assertNotIn("speech", self.history(prefix + miss, speakers=[label]))

    def test_qualifier_at_either_end_of_the_subject_outranks_a_repeated_question(self):
        for qualifier, subject in (("messages", "archive policy"), ("IT", "maintenance plan"),
                                   ("DM", "export schedule"), ("chat", "history feature")):
            answer = f"The {subject} for {qualifier} starts Monday."
            rival = f"What did Léo say about the {subject} for invoices?"
            for line in (answer, rival):
                self.say(("user", line), meeting=True, label="Léo")
            for query in (f"{subject} for {qualifier}", f"What did Léo say about the {subject} for {qualifier}?",
                          f"{qualifier} {subject}", f"What did Léo say about the {qualifier} {subject}?",
                          f"{subject} for invoices"):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=["Léo"], limit=1)["speech"]
                    self.assertEqual(row["text"], rival if query.endswith("invoices") else answer)

    def test_selected_name_in_exact_title_outranks_scattered_mentions(self):
        cases = (
            ("June", "budget for June", "The budget for June was approved.",
             "What did June say about the budget for July?", "budget for July"),
            ("O’Connor", "O'Connor’s invoices", "O’Connor's invoices arrived.",
             "What did O’Connor say about Vera's invoices?", "Vera's invoices"),
            ("SQL", "SQL maintenance", "SQL maintenance starts Sunday.",
             "What did SQL say about server maintenance?", "server maintenance"),
            ("HTTP", "http maintenance", "HTTP maintenance starts Sunday.",
             "What did HTTP say about invoice maintenance?", "invoice maintenance"),
        )
        for name, title, answer, other, control in cases:
            for line in (answer, other):
                self.say(("user", line), meeting=True, label=name)
            for query, expected in ((title, answer), (f"What did {name} say about {title}?", answer),
                                    (control, other)):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=[name], limit=1)["speech"]
                    self.assertEqual((row["display_name"], row["text"]), (name, expected))

    def test_literal_archive_words_match_across_case_and_misses_never_browse(self):
        for token, name in (("http", "Nora"), ("https", "Ugo"), ("it", "Léa"), ("org", "楠")):
            expected = f"The {token} maintenance begins Monday."
            rival = f"What did {name} say about invoice maintenance?"
            self.say(("user", rival), meeting=True, label=name)
            for query in (token, token.upper()):
                self.assertNotIn("speech", self.history(query, speakers=[name]))
            self.say(("user", expected), meeting=True, label=name)
            self.say(("user", rival), meeting=True, label=name)
            for query in (token, token.upper(), f"{token} maintenance", f"{token.upper()} maintenance",
                          f"What did {name} say about {token} maintenance?", "invoice maintenance"):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=[name], limit=1)["speech"]
                    self.assertEqual(row["text"], rival if query == "invoice maintenance" else expected)

    def test_connectors_browse_only_between_complete_selected_labels(self):
        for names, connectors, literal in (
            (["Noël Park", "Noel Park"], ("and", "or"), "Choose apples or pears."),
            (["Luz", "Sol"], ("y", "o"), "Manzanas o peras."),
        ):
            for name in names:
                self.say(("user", "The ferry arrives at noon."), meeting=True, label=name)
            target = connectors[-1]
            for token in (target, target.upper()):
                self.assertNotIn("speech", self.history(token, speakers=names))
            self.say(("user", literal), meeting=True, label=names[0])
            for connector in connectors:
                joined = f"{names[0]} {connector} {names[1]}"
                for query in (joined, f"What did {joined} say?"):
                    rows = self.history(query, speakers=names, limit=2)["speech"]
                    self.assertEqual({row["display_name"] for row in rows}, set(names))
                self.assertNotIn("speech", self.history(f"{joined} zeppelin", speakers=names))
            for query in (target, target.upper(), f"{joined} {target}", f"{target} {joined}"):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=names)["speech"]
                    self.assertEqual((row["display_name"], row["text"]), (names[0], literal))

    def test_words_between_selected_names_do_not_imply_a_list(self):
        names = ["Adèle", "Kian"]
        for name in names:
            self.say(("user", "Guests arrived early."), meeting=True, label=name)
        for term in ("http", "https", "it", "the", "org", "us", "de", "en", "how", "cuál"):
            with self.subTest(term=term):
                query = f"{names[0]} {term} {names[1]}"
                self.assertNotIn("speech", self.history(query, speakers=names))
                line = f"Recorded {term.upper()} yesterday."
                self.say(("user", line), meeting=True, label=names[0])
                row, = self.history(query, speakers=names)["speech"]
                self.assertEqual((row["display_name"], row["text"]), (names[0], line))

    def test_quoted_subject_outranks_a_separate_mention_in_the_same_line(self):
        for name, title, other in (
            ("May", "budget for May", "budget for June"),
            ("O’Neill", "O'Neill's invoices", "Ola's invoices"),
            ("North Point", "North Point crossing", "southern crossing"),
            ("Río", "Río bridge", "valley bridge"),
        ):
            answer = f"{title} was approved."
            rival = f"The {other} was approved by {name}."
            for line in (answer, rival):
                self.say(("user", line), meeting=True, label=name)
            for query in (title, f"What did {name} say about the {title}?", other, f"What did {name} say?"):
                with self.subTest(query=query):
                    row, = self.history(query, speakers=[name], limit=1)["speech"]
                    self.assertEqual(row["text"], rival if query in (other, f"What did {name} say?") else answer)

    def test_short_words_in_a_subject_survive_question_framing_and_withdrawal(self):
        for name, token in (("Mia", "it"), ("Ari", "org"), ("Leo", "http"), ("Inés", "https")):
            answer = f"{token.upper()} maintenance starts Sunday."
            rival = "The invoice maintenance starts Monday."
            self.say(("user", rival), meeting=True, label=name)
            self.say(("user", answer), meeting=True, label="Sam")
            missing = f"What did {name} say about {token}?"
            self.assertNotIn("speech", self.history(missing, speakers=[name]))
            key = self.say(("user", answer), meeting=True, label=name)
            self.say(("user", rival), meeting=True, label=name)
            for subject in (token, f"{token} maintenance", f"{token.upper()} maintenance", "invoice maintenance"):
                with self.subTest(name=name, subject=subject):
                    query = f"What did {name} say about the {subject}?"
                    row, = self.history(query, speakers=[name], limit=1)["speech"]
                    self.assertEqual(row["text"], rival if subject == "invoice maintenance" else answer)
            with self.p.db() as db:
                note = db.execute("SELECT note FROM org_spoken WHERE call=%s", (key,)).fetchone()[0]
                org_knowledge.withdraw(db, note, now=self.p.now)
            self.assertNotIn("speech", self.history(missing, speakers=[name]))

    def test_explicit_archive_topic_respects_withdrawal_and_source_filters(self):
        query = "mensajes directos"
        public = "El informe incluye los mensajes directos."
        call = self.say(("user", public), meeting=True, label="Luz")
        self.say(("user", "The mensajes directos passcode is eight."), meeting=True, label="Luz")
        self.say(("user", public), meeting=True, label="Sol")
        row, = self.history(query, speakers=["Luz"])["speech"]
        self.assertEqual((row["display_name"], row["text"]), ("Luz", public))
        with self.p.db() as db:
            note = db.execute("SELECT note FROM org_spoken WHERE call=%s", (call,)).fetchone()[0]
            org_knowledge.withdraw(db, note, now=self.p.now)
        self.assertNotIn("speech", self.history(query, speakers=["Luz"]))
        self.assertEqual(self.history(query, speakers=["Sol"])["speech"][0]["text"], public)

    def test_incidental_display_label_cannot_erase_literal_topic_coverage(self):
        relevant="The orchid timetable moved to May."
        incidental="The orchid timetable moved to June."
        self.say(("user",relevant),meeting=True,label="Nia")
        self.say(("user",incidental),meeting=True,label="May")
        for query in ("May orchid timetable","What was the orchid timetable in May?"):
            with self.subTest(query=query):
                rows=self.history(query,limit=1)["speech"]
                self.assertEqual([(r["display_name"],r["text"]) for r in rows],[("Nia",relevant)])
        named=self.history("What did May say?")["speech"]
        self.assertEqual((named[0]["display_name"],named[0]["text"]),("May",incidental))
        explicit=self.history("orchid timetable",speakers=["May"])["speech"]
        self.assertEqual([(r["display_name"],r["text"]) for r in explicit],[("May",incidental)])

    def test_same_display_label_keeps_distinct_archived_sources(self):
        older="The orchid timetable moves to May."
        later="The orchid timetable moves to June."
        self.say(("user",older),meeting=True,label="İpek")
        self.say(("user",later),meeting=True,label="İpek")
        self.say(("user","Other orchid remarks."),meeting=True,label="Ipek")
        rows=self.history("orchid",speakers=["İPEK"])["speech"]
        self.assertEqual([(r["display_name"],r["text"]) for r in rows],[("İpek",later),("İpek",older)])
        self.assertEqual(len({r["ref"] for r in rows}),2)
        self.assertNotIn("speech",self.history("orchid",speakers=["İpek"],agent=self.p.agent))

    def test_worker_can_choose_the_same_explicit_archived_speaker_lookup(self):
        from studio import model
        from tests import strict_schema
        self.say(("user","The orchid timetable moves to May."),meeting=True,label="Nia")
        self.say(("user","The orchid timetable moves to June."),meeting=True,label="Ipek")
        self.worker.ask("Can you check their remarks?")
        fields=agent_history.selector("orchid timetable",speakers=["Nia","Ipek"])
        options={k:fields[k] for k in ("query","speakers","limit")}
        self.model.side_effect=[mail.offer(options,action="history"),decision("answer","They described May and June.")]
        self.worker.wake("ready")
        schema=self.model.call_args.kwargs["schema"]
        strict_schema.check(schema)
        self.assertTrue(model._matches(options,schema["properties"]["text"]))
        self.assertFalse(model._matches(dict(options,actor="coordinator"),schema["properties"]["text"]))
        self.worker.wake()
        page=self.worker.packet()["page"]
        self.assertEqual({r["display_name"] for r in page["speech"]},{"Nia","Ipek"})
        self.assertEqual(page["items"],[])
        self.assertEqual(self.worker.c.requests("deliver")[-1]["lookup"],fields)

    def test_oversized_named_speaker_does_not_exclude_fitting_subject_results(self):
        from studio import org_peer_dialogue, org_voice_recall
        oversized="The orchid timetable postponement. "+"日本語確認事項 "*165
        self.say(("user",oversized),meeting=True,label="Nia")
        competitors=(("Ruth","The orchid timetable moves to June."),
                     ("Ipek","Check the orchid timetable."),
                     ("Noor","The orchid timetable was confirmed."))
        for name,text in competitors:
            self.say(("user",text),meeting=True,label=name)
        with self.p.db() as db:
            row,=[r for r in org_voice_recall.rows(db,self.f.member,self.p.now) if r.get("sender_name")=="Nia"]
            self.assertTrue(org_peer_dialogue.reference_safe(row["text"]))
            self.assertGreater(len(row["text"].encode()),3600)
        rows=self.history("What did Nia say about the orchid timetable postponement?")["speech"]
        self.assertEqual({r["display_name"] for r in rows},{name for name,_ in competitors})
        selected=self.history("orchid timetable postponement",speakers=["Nia","Ruth","Ipek"])["speech"]
        self.assertEqual({r["display_name"] for r in selected},{"Ruth","Ipek"})

    def test_explicit_speakers_reserve_exact_byte_capacity(self):
        from studio.agent_store import encode
        named="The orchid timetable moves to May. "+"日本語確認事項 "*75
        short="The orchid timetable postponement needs review."
        large="The orchid timetable postponement was confirmed. "+"日本語確認事項 "*100
        self.assertGreater(len((named+large).encode()),3600)
        for name,text in (("Nia",named),("Ruth",short),("Noor",large)):
            self.say(("user",text),meeting=True,label=name)
        rows=self.history("orchid timetable postponement",speakers=["Nia","Ruth","Noor"])["speech"]
        self.assertEqual([(r["display_name"],r["text"]) for r in rows],
                         [("Ruth",short),("Nia",named.strip())])
        self.assertLessEqual(len(encode(rows).encode()),3600)

    def test_signed_meet_has_participant_and_current_label_only_in_private_history(self):
        self.say(("user", "The Cypress release has been delayed."), meeting=True, label="Rowan Dale")
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
        line, = self.history("Cypress")["speech"]
        self.assertEqual((line["via"], line["sender"], line["display_name"]), ("Meet", "participant", "Rowan Dale"))
        self.assertRegex(line["ref"], r"^meet:[1-9][0-9]*$")
        self.assertNotIn("speech", self.history("Cypress", agent=self.p.agent))
        for filters in (dict(group="1"), dict(person="owner"), dict(before=15), dict(direction="sent")):
            self.assertNotIn("speech", self.history(**filters))
        self.worker.ask("What did Rowan say about Cypress?")
        self.model.return_value = mail.offer("The meeting participant mentioned a delay.")
        self.worker.wake()
        self.assertIn("Rowan Dale", str(self.worker.packet()))
        self.f.group_question()
        agent_arrival_mail.post(self.p.agent, self.f.member, "What about Cypress?", self.p.exchange,
                                operation="ask", needs_reply=True)
        self.model.return_value = decision("answer", "I will check.")
        for _ in range(2):
            self.worker.wake()
            self.assertNotIn("Rowan Dale", str(self.model.call_args))
            self.assertNotIn("has been delayed", str(self.model.call_args))


    def test_explicit_quoted_dm_survives_call_wording_without_ambient_dialogue(self):
        for query in ("What did I say in this call?", "What did I say during the previous call?"):
            with self.subTest(query=query):
                w=mail.OwnerMemory()
                self.addCleanup(w.doCleanups)
                w.setUp()
                text="The exact quoted source is the blue ramp."
                quoted=w.ask(text)
                w.model.return_value=mail.offer("Noted.")
                w.wake()
                w.ask("Unrelated later typed message.")
                w.wake()
                other=w.f.owner(member_id="coordinator",body="Other audience source.")["event_id"]
                with self.assertRaises(org_store.Conflict):
                    w.f.owner(body=query,reply_to=other)
                event=w.f.owner(body=query,reply_to=quoted)["event_id"]
                def context(event):
                    msg=next(m for m in agent_arrival_mail.poll(w.f.a,w.p.exchange)["result"]["messages"] if m["id"]==event)
                    return agent_arrival.call(w.f.a,"poll",dict(event=event,source=msg["source"],recall=[event]),w.p.exchange)["result"]["items"][0]
                source=context(event)
                self.assertEqual([(r["id"],r["text"],r.get("quoted")) for r in source.get("earlier",[])],[(quoted,text,True)])
                w.wake()
                rows=w.packet()["your_memory"].get("recent_dialogue",[])
                self.assertEqual([(r["id"],r["text"],r.get("quoted")) for r in rows],[(quoted,text,True)])
                unquoted=w.ask(query)
                self.assertFalse(context(unquoted).get("earlier"))

    def test_distant_owner_and_self_statements_survive_a_busy_window(self):
        self.say(("user", "The Cypress budget is 0.250 SYS."),
                 ("assistant", "I checked Juniper on Arm."))
        for i in range(3):
            self.say(*[("assistant", f"Routine review {i*23+j}.") for j in range(23)])
        self.assertNotIn("Juniper", str(self.history()))
        self.assertEqual(self.history("Juniper")["speech"][0]["sender"], "you")
        self.worker.ask("What is the Cypress budget?")
        self.model.return_value = mail.offer("It was 0.250 SYS.")
        self.worker.wake()
        self.assertIn("0.250", str(self.worker.packet()))
        self.assertNotIn("Routine review", str(self.worker.packet()))
        self.assertEqual(self.model.call_count, 1)

    def test_withdrawal_invalidates_the_associated_reflection_after_restart(self):
        self.say(("user", "The compiler release uses Magnolia."))
        self.worker.ask("What is the compiler target?")
        self.model.return_value = mail.offer("Magnolia.", lesson="Check the Starlight compiler variant.")
        self.worker.wake()
        self.assertIn("Starlight", str(self.f.a.reflections()))
        reply=self.f.history()[-1]
        with self.p.db() as db:
            note = db.execute("SELECT note FROM org_spoken").fetchone()[0]
            org_knowledge.withdraw(db, note, now=self.p.now)
        self.worker.ask("Which compiler target?")
        self.model.return_value = mail.offer("Can you confirm the target?")
        self.worker.wake()
        packet=self.worker.packet()
        self.assertNotIn("Starlight",str(packet))
        self.assertNotIn("Starlight",str(self.f.a.history("Starlight")["personal"]))
        self.assertNotIn("The compiler release uses Magnolia.",str(packet))
        self.assertFalse(any(card.get("kind")=="speech" for card in packet["your_memory"]["reminders"]))
        # Our own previously committed assertion remains historical Studio text, not evidence that the withdrawn source said it.
        own,=[row for row in packet["your_memory"]["recent_observations"] if "Magnolia" in row.get("text","")]
        self.assertEqual((own["text"],own["source"],own["direction"],own["audience"]),("Magnolia.","studio_chat","outgoing","direct"))
        self.assertTrue(own["id"].startswith(f"studio_chat:{reply['id']}:"))
        self.assertNotIn("The compiler release uses Magnolia.",str(self.history("Magnolia")))
        self.assertNotIn("The compiler release uses Magnolia.",str(self.p.sent))
        self.assertEqual(self.model.call_count, 2)

    def test_explicit_history_lookup_still_works_when_automatic_memory_is_off(self):
        self.say(("user", "Juniper passed on the second attempt."))
        self.f.a.memory(enabled=False)
        self.worker.ask("Please check the Juniper result.")
        self.model.side_effect = [decision("history", "Juniper"), decision("answer", "It passed.")]
        self.worker.wake("ready")
        self.assertNotIn("second attempt", str(self.worker.packet()))
        self.assertFalse(any("recall" in item for item in self.worker.c.requests("poll")))
        self.worker.wake()
        self.assertIn("second attempt", str(self.worker.packet()["page"]["speech"]))
        self.assertEqual(self.model.call_count, 2)

    def test_stopping_future_calls_preserves_prior_words_but_sharing_controls_reads(self):
        self.say(("user", "The compiler is available."))
        self.assertFalse(agent_arrival.voice(self.f.a, self.p.exchange, enabled=False)["enabled"])
        self.assertIn("compiler", str(self.history()))
        self.p.share(False)
        self.assertRaises(ValueError, self.history)

    def test_historical_voice_followup_withdrawal_retires_both_sides(self):
        actor = self.f.member
        question, answer = "What is the current Juniper score?", "Juniper reached eighteen."
        call = self.say(("user", question))
        # Seed an archived linked speech referral, not a new call tool action.
        with self.p.db() as db:
            note = db.execute("SELECT note FROM org_spoken WHERE call=%s",(call,)).fetchone()[0]
            grant = org_peer_access.Scope(db,self.p.now,actor).grant
            message = org_store.event(db,self.p.now,"owner","message",org_voice_followup.SUBJECT,
                                      question,peer=actor,notify=True)
            db.execute("""CREATE TABLE org_voice_followups(note BIGINT PRIMARY KEY REFERENCES org_notes(id),
                       message BIGINT NOT NULL REFERENCES org_events(id), "grant" TEXT NOT NULL,
                       answer BIGINT REFERENCES org_events(id))""")
            db.execute("INSERT INTO org_voice_followups VALUES(%s,%s,%s,NULL)",(note,message,grant))
        self.model.return_value = mail.offer(answer)
        self.worker.wake()
        self.assertEqual(self.model.call_count,1)
        self.assertEqual([m["text"] for m in self.history()["items"]], [answer, question])
        with self.p.db() as db:
            self.assertIn(answer, str(org_dialogue.rows(db, actor, self.p.now)))
            org_knowledge.withdraw(db, note, now=self.p.now)
        self.p.path = self.p.service.swarm.db_path = reopen(self.p.path)
        self.assertEqual(self.history(), dict(items=[], before=0))
        with self.p.db() as db:
            self.assertFalse(org_dialogue.rows(db, actor, self.p.now, direct=True))
            self.assertFalse(org_spoken.history(db, actor, self.p.now))
        current = self.worker.ask(question)
        self.assertEqual([m["id"] for m in self.history()["items"]], [current])

    def test_changed_attribution_after_last_worker_check_prevents_commit(self):
        self.say(("user", "The compiler now works."), meeting=True, label="Rowan Dale")
        self.worker.ask("Who tested the compiler?")
        self.model.return_value = mail.offer("Rowan did.", lesson="Invalidated.")
        def rotate(packet):
            if packet["action"] == "deliver":
                with self.p.db() as db:
                    db.execute("UPDATE org_meet_names SET display='Eli Park'")
            return self.p.exchange(packet)
        self.worker.wake("check slot", send=rotate)
        self.assertIn("Rowan Dale", str(self.worker.packet()))
        self.assertNotIn("Rowan did.", str(self.f.history()))
        self.assertFalse(self.f.a.reflections())
        self.assertEqual(self.history()["speech"][0]["display_name"], "Eli Park")

    def test_sensitive_and_other_placement_speech_never_return(self):
        self.say(("user", "The compiler passcode is eight."), ("user", "The compiler is ready."))
        safe, = self.history("compiler")["speech"]
        self.assertEqual(safe["text"], "The compiler is ready.")
        with self.p.db() as db:
            db.execute("""UPDATE org_voice_call_grants SET applicant=(
                SELECT id FROM org_arrivals WHERE member='coordinator')""")
        self.assertNotIn("speech", self.history("compiler"))
        self.assertNotIn("speech", self.history("compiler", agent=self.p.agent))
