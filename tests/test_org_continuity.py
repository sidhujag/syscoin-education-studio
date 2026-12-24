"""Private summary, evidence retrieval and commit checks on a disposable Studio."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import org_chat, org_continuity as dialogue, org_decisions, org_knowledge, org_spoken
from studio import org_store as store
from tests import seeded_roster


MEMBER="engineering"
NOW=1_800_000_000


class PrivateContinuity(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"studio.db"
        seeded_roster.init(self.path,NOW)
        self.db=self.enterContext(store.database(self.path,write=True))
        self.now=NOW

    def dm(self,body,*,actor=MEMBER,reply=None,unread=False):
        key=store.event(self.db,self.now,"owner","message","Owner direction",body,
                        peer=actor,notify=unread,reply_to=reply)
        dialogue.observe(self.db,actor,"event",key)
        return key

    def say(self,text,*,meet=False,role="user",through=0):
        org_spoken.install(self.db)
        who=store.member(self.db,MEMBER)
        ident=self.db.execute("SELECT count(*) FROM org_calls").fetchone()[0]+1
        call=self.db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
            status,revision,deployment,room,dm_cursor) VALUES(?,?,?,?,?,?,'live',1,'offline',?,?)
            RETURNING *""",(str(ident),MEMBER,"Meet" if meet else "Studio call",who["sector"],
                              self.now,self.now+120,"room" if meet else "",through)).fetchone()
        line={"id":"a","role":role,"from":0,"to":500,"text":text}
        self.assertEqual(org_spoken.write(self.db,call,who,[line],self.now),1)
        self.assertEqual(org_spoken.write(self.db,call,who,[line],self.now),0)
        self.db.execute("UPDATE org_calls SET status='ended',finished=? WHERE id=?",(self.now,call["id"]))
        key=self.db.execute("SELECT note FROM org_spoken WHERE call=?",(call["id"],)).fetchone()[0]
        dialogue.observe(self.db,MEMBER,"note",key,self.now)
        return key

    def read(self,query="",**kw):
        return dialogue.context(self.db,MEMBER,self.now,query,**kw)

    def find(self,ref,actor=MEMBER,**kw):
        return dialogue.lookup(self.db,actor,self.now,"@dialogue:"+ref,**kw)

    def test_thousand_messages_and_cold_read_have_small_anchored_summary(self):
        for i in range(20):
            self.dm(f"Will you review section {i}?")
        place=self.dm("My preferred meeting place is Cedar Cove.")
        earlier=self.say("I planned the Juniper dinner for Friday at Rosebank.")
        self.now+=1
        amended=self.dm("Correction. The Juniper dinner is Tuesday at Ashcroft instead.")
        cap=self.dm("The Mulberry illustration cap is 0.025 SYS.")
        self.dm("Actually use 0.0025 SYS instead.",reply=cap)
        for i in range(1000):
            self.now+=1
            self.dm(f"Will you review paragraph {i}?" if i%2 else f"Example {i} contains three headings.")
        self.db.commit()
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            summary,stamp=dialogue.context(db,MEMBER,self.now,"Where is supper and how much for the drawing?")
            text=store.compact(summary)
            self.assertLessEqual(len(text.encode()),1400)
            for expected in ("Cedar Cove","Tuesday at Ashcroft","0.0025 SYS","Mulberry"):
                self.assertIn(expected,text)
            for old in ("0.025 SYS","Friday at Rosebank"):
                self.assertNotIn(old,text)
            self.assertIn(place,[r["id"] for r in stamp.events])
            self.assertIn(amended,[r["id"] for r in stamp.events])
            self.assertIn(earlier,stamp.replaced_notes)
            self.assertIn(cap,stamp.replaced_events)
            self.assertTrue(dialogue.current(db,stamp,self.now))
            refs=list(db.execute("SELECT * FROM org_private_dialogue"))
            self.assertLessEqual(len(refs),48)
            self.assertNotIn("Ashcroft",str(list(map(tuple,refs))))
        current,past=self.find(f"voice:{earlier}")[0]
        self.assertEqual((current["ref"],current["speaker"],past["kind"]),(f"dm:{amended}","owner","historical"))
        self.assertEqual(past["text"],"I planned the Juniper dinner for Friday at Rosebank.")
        self.assertEqual(past["at"],"2027-01-15 08:00:00 UTC")

    def test_unread_correction_holds_previous_before_delivery_and_fences_only_this_pair(self):
        old=self.dm("The Eucalyptus meeting is Friday.")
        _,stamp=self.read()
        self.dm("The Eucalyptus meeting is Sunday.",actor="marketing")
        self.say("Could you count the words?")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        changed=self.dm("Actually use Tuesday instead.",reply=old,unread=True)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertFalse(self.read()[0])
        self.assertFalse(self.find(f"dm:{old}")[0])
        self.assertFalse(self.find(f"dm:{changed}")[0])
        self.assertFalse(self.read(direct=True,before=changed)[0])
        item,=self.read(direct=True)[0]
        self.assertEqual(item["replaces"],f"dm:{old}")
        self.assertEqual(self.db.execute("SELECT unread FROM org_events WHERE id=?",(changed,)).fetchone()[0],1)

    def test_same_second_order_uses_acknowledged_dm_not_transcript_arrival(self):
        msg=self.dm("Our orchard session is on Monday.")
        _,pending=self.read()
        note=self.say("Our orchard session is on Tuesday.",through=msg)
        self.assertFalse(dialogue.current(self.db,pending,self.now))
        self.assertEqual(self.read()[0][0]["ref"],f"voice:{note}")
        # An earlier fragment arrived late. It was spoken before either message.
        self.say("Our orchard session is on Wednesday.")
        self.assertEqual([i["ref"] for i in self.read()[0]],[f"voice:{note}"])

    def test_unavailable_sources_and_cross_member_or_room_references_never_resolve(self):
        msg=self.dm("My favourite colour is amber.")
        note=self.say("The next meeting is Saturday.")
        meeting=self.say("The private meeting is Sunday.",meet=True)
        sensitive=self.dm("Keep this between us. My favourite place is Alder Bay.")
        peer=store.event(self.db,self.now,"marketing","handoff","Question","The next meeting is Monday.",peer=MEMBER)
        for ref in (f"dm:{sensitive}",f"voice:{meeting}",f"dm:{peer}","dm:0","voice:-1",
                    "dm:1 trailing","voice:9223372036854775808"):
            self.assertFalse(self.find(ref)[0],ref)
        for ref in (f"dm:{msg}",f"voice:{note}"):
            self.assertFalse(self.find(ref,"marketing")[0])
        _,stamp=self.find(f"dm:{msg}")
        self.db.execute("INSERT INTO org_held_events VALUES(?,?)",(msg,self.now+60))
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertFalse(self.find(f"dm:{msg}")[0])
        _,stamp=self.find(f"voice:{note}")
        org_knowledge.withdraw(self.db,note,now=self.now)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertFalse(self.find(f"voice:{note}")[0])

    def test_real_pending_decision_revalidated_and_chat_does_not_close_it(self):
        question="Should I publish the Sunstone flyer now or wait until after the rehearsal?"
        key=store.event(self.db,self.now,MEMBER,"owner","Publication",question,attention=True)
        org_decisions.direct(self.db,self.now,key,dict(messages=[]),dict(signal="owner",report=question))
        for i in range(25):
            self.dm(f"Check example {i}.")
        item,=self.read()[0]
        self.assertEqual((item["kind"],item["speaker"],item["text"]),("pending","you",question))
        _,stamp=self.read()
        self.dm("The rehearsal notes are in the folder.")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        org_decisions.owner_answer(self.db,self.now,dict(event_id=key,member_id=MEMBER,
            revision=key,work_id=0,work_version=0,body="Wait for rehearsal."))
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertNotIn("pending",[i["kind"] for i in self.read()[0]])
        self.assertFalse(self.find(f"dm:{key}")[0])
        answer,historical=self.find(f"dm:{key}",direct=True)[0]
        self.assertEqual((answer["kind"],answer["text"]),("decision","Wait for rehearsal."))
        self.assertEqual(historical["kind"],"historical")

    def test_full_text_lookup_respects_speaker_and_exact_turn_bounds(self):
        parent=self.dm("Which colour did you prefer?")
        report=store.event(self.db,self.now,MEMBER,"progress","Reply","I chose violet.")
        org_chat.answer(self.db,MEMBER,report,[dict(id=parent,body="Which colour did you prefer?")])
        line=self.say("I picked the sample for the rose garden.",role="assistant")
        own=self.say("My other choice is mint.")
        self.assertFalse(self.find(f"dm:{report}",before=report)[0])
        self.assertEqual(self.find(f"dm:{report}")[0][0]["speaker"],"you")
        self.assertFalse(self.find(f"voice:{line}",own_notes=line-1)[0])
        self.assertEqual(self.find(f"voice:{line}")[0][0]["speaker"],"you")
        self.assertEqual(self.find(f"voice:{own}",own_notes=line-1)[0][0]["speaker"],"owner")
        self.db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(MEMBER,))
        self.assertFalse(self.read()[0])
        self.assertFalse(self.find(f"dm:{report}")[0])

    def test_long_source_keeps_exact_locator_and_does_not_clip_decimal(self):
        body="My preferred style is concise. "+"Short examples help. "*25+"The pollen fee is 0.0025 SYS."
        key=self.dm(body)
        small,stamp=self.read("What is the pollen fee?")
        self.assertEqual(small[0]["text"],"The pollen fee is 0.0025 SYS.")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.assertEqual(self.find(f"dm:{key}")[0][0]["text"],body)
        self.assertEqual(self.find("pollen")[0][0]["text"],body)
        self.assertFalse(self.find("unrelated")[0])

    def test_legacy_read_only_and_unavailable_member(self):
        key=self.dm("My favourite colour is green.")
        self.db.execute("DROP TABLE org_private_dialogue")
        self.db.commit()
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            items,stamp=dialogue.context(db,MEMBER,self.now)
            self.assertEqual(items[0]["ref"],f"dm:{key}")
            self.assertTrue(dialogue.current(db,stamp,self.now))
        self.db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(self.now,MEMBER))
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertFalse(self.find(f"dm:{key}")[0])

    def test_correction_selects_specific_subject_and_repeated_reply_retains_topic(self):
        cedar=self.dm("The Cedar release budget is 8 SYS.")
        self.dm("The Alder release budget is 9 SYS.")
        self.dm("Correction. The Cedar release budget is 7 SYS.")
        newest=self.dm("Actually use 5 SYS instead.",reply=cedar)
        self.dm("Use 4 SYS instead.",reply=newest)
        items,stamp=self.read("Cedar release budget")
        self.assertEqual(len(items),2)
        self.assertEqual(items[0]["topic"],"The Cedar release budget")
        self.assertEqual(items[0]["text"],"Use 4 SYS instead.")
        self.assertEqual(items[1]["text"],"The Alder release budget is 9 SYS.")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.assertEqual(self.find(f"dm:{cedar}")[0][0]["text"],"Use 4 SYS instead.")
        self.assertEqual(self.find("Cedar")[0][0]["text"],"Use 4 SYS instead.")

    def test_speech_supersession_during_reply_and_ordinary_lookup_after_withdrawal(self):
        self.dm("The Acacia rehearsal is Saturday.")
        _,stamp=self.read("Acacia")
        note=self.say("Correction. The Acacia rehearsal is Tuesday.",through=1)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        items,stamp=self.find("Acacia")
        self.assertEqual([i["ref"] for i in items],[f"voice:{note}"])
        org_knowledge.supersede(self.db,note,title="Correction",body="The rehearsal was cancelled.",
                                source="Corrected transcript",now=self.now)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertFalse(self.find(f"voice:{note}")[0])

    def test_distinct_times_qualifiers_and_predicates_are_not_replacements(self):
        pairs=[
            ("The design cap is 0.125 SYS.","The design cap was 0.250 SYS last year."),
            ("El presupuesto es 0,125 SYS.","El presupuesto era 0,250 SYS el año pasado."),
            ("The release date is 8 May in Mexico.","The release date is 9 May in Canada."),
            ("Marki D. is testing Spanish copy.","Marki D. is leading the design work."),
            ("Our workshop is Monday.","Our workshop is Tuesday too."),
            ("The daily allowance is 15 minutes.","The daily allowance is 5 messages."),
            ("The office cost is 0.250 SYS.","Correction, set the training fee to 0.125 SYS."),
            ("The lunch meeting is at 16:30 UTC.","Actually, put the office hours at 11:45 UTC."),
        ]
        for old,new in pairs:
            with self.subTest(old=old):
                key=self.dm(old)
                source=f"dm:{key}"
                _,stamp=self.find(source)
                other=self.dm(new)
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
                self.assertEqual([i["text"] for i in self.find(source)[0]],[old])
                self.assertEqual([i["text"] for i in self.find(f"dm:{other}")[0]],[new])
                self.now+=400
        current=self.find("What is the design cap now?")[0]
        self.assertEqual(current[0]["text"],pairs[0][0])
        self.assertIn(pairs[0][1],[r["text"] for r in current if r["kind"]=="history"])

    def test_only_a_confirmed_handoff_of_the_quoted_assignment_retires_it(self):
        old=self.dm("Ask Heidi to handle QX-1007 by 5pm.")
        ref=f"dm:{old}"
        _,stamp=self.find(ref)
        self.dm("Drew will replace Heidi on QX-1007.")
        for text in ("Will Drew replace Heidi on QX-1007?",
                     "Drew will replace Heidi on that assignment if we get approval.",
                     "Drew may replace Heidi on that assignment.",
                     "Drew will not replace Heidi on QX-1007.",
                     "No one will replace Heidi on QX-1007.",
                     "Drew will replace Heidi's laptop on QX-1007.",
                     "Drew will replace Heidi on #472.",
                     "Drew will replace Morgan on QX-1007.",
                     "Drew will replace Heidi on another assignment."):
            with self.subTest(text=text):
                self.dm(text,reply=old)
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
        new=self.dm("Drew will replace Heidi on QX-1007.",reply=old)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertEqual(self.find(ref)[0][0]["ref"],f"dm:{new}")

    def test_next_handoff_requires_the_current_assignee_and_inherited_ticket(self):
        old=self.dm("Ask Heidi to handle QX-1007.")
        current=self.dm("Drew will replace Heidi on that assignment.",reply=old)
        _,stamp=self.find(f"dm:{current}")
        for text in ("Robin will replace Heidi on that assignment.",
                     "Robin will replace Heidi on QX-1007.",
                     "Robin will replace Drew on QX-1008."):
            self.dm(text,reply=current)
            self.assertTrue(dialogue.current(self.db,stamp,self.now),text)
        self.dm("Robin will replace Drew on QX-1007.",reply=current)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))

    def test_hypothetical_and_ambiguous_clauses_are_history_only(self):
        key=self.dm("The guide budget is 0.125 SYS.")
        _,stamp=self.find(f"dm:{key}")
        for body in ("What if the guide budget is 0.250 SYS?",
                     "Correction, if the guide budget is 0.400 SYS we can move on.",
                     "Maybe the guide budget is 0.350 SYS.",
                     "Correction, the guide budget is 0.500 SYS?",
                     "El presupuesto de la guía podría ser 0,300 SYS.",
                     "Actually use 0.625 SYS for the workshop."):
            with self.subTest(body=body):
                item=self.dm(body)
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
                row,=self.find(f"dm:{item}")[0]
                self.assertEqual(row["kind"],"history")

    def test_explicit_short_replies_stay_anchored_and_fetchable(self):
        for title,value in (("The hall is Rosewood.","Use Fernwick."),
                            ("The mailing limit is 0.250 SYS.","Use 0.125 SYS.")):
            key=self.dm(title)
            self.dm("The rehearsal ends at noon.")
            changed=self.dm(value,reply=key)
            rows,stamp=self.read()
            self.assertIn(changed,[x["id"] for x in stamp.events])
            self.assertIn(key,stamp.replaced_events)
            self.assertNotIn(title,str(rows))
            latest,old=self.find(f"dm:{key}")[0]
            self.assertEqual((latest["kind"],latest["text"],old["kind"]),("correction",value,"historical"))

    def test_a_complete_correction_then_a_question_still_fences_a_reply(self):
        cases=[("The leaflet cap is 0.250 SYS.","Correction, the leaflet cap is 0.125 SYS. Can you confirm?"),
               ("El límite del ensayo es 0,250 SYS.","Corrección, el límite del ensayo es 0,125 SYS. ¿Puedes confirmarlo?")]
        for old,new in cases:
            key=self.dm(old)
            _,stamp=self.find(f"dm:{key}")
            self.now+=1
            self.say(new)
            self.assertFalse(dialogue.current(self.db,stamp,self.now))
            current,previous=self.find(f"dm:{key}")[0]
            self.assertEqual((current["text"],previous["text"]),(new,old))
            self.assertEqual((current["kind"],previous["kind"]),("correction","historical"))

    def test_original_and_previous_requests_keep_the_current_value_first(self):
        old=self.dm("The Willow cap is 0.250 SYS.")
        self.now+=1
        middle=self.say("Correction. The Willow cap is 0.125 SYS.")
        self.now+=1
        latest=self.dm("Use 0.025 SYS.",reply=old)
        original=f"dm:{old}"
        previous=f"voice:{middle}"
        current=f"dm:{latest}"
        for query,ref in (("What was the original Willow cap before my correction?",original),
                          ("What was the previous value of the Willow cap?",previous),
                          ("What was the prior value?",previous)):
            with self.subTest(query=query):
                pair,stamp=self.find(query)
                self.assertEqual([x["ref"] for x in pair],[current,ref])
                self.assertEqual([x["kind"] for x in pair],["correction","historical"])
                self.assertEqual(pair[1]["replaced_by"],previous if ref==original else current)
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.assertEqual([x["ref"] for x in self.read("What is the current Willow cap?")[0]],[current])
        self.dm("The exhibition starts on Thursday.")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        org_knowledge.withdraw(self.db,middle,now=self.now)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))

    def test_earlier_values_are_scoped_and_never_reveal_an_unread_update(self):
        old=self.dm("El límite del taller es 0,250 SYS.")
        self.dm("Corrección, el límite del taller es 0,125 SYS.")
        self.dm("El límite del festival es 0,500 SYS.")
        self.dm("Corrección, el límite del festival es 0,375 SYS.")
        query="¿Cuál era el límite original del taller, antes de mi corrección?"
        items,stamp=self.read(query)
        self.assertEqual([x["text"] for x in items if x["kind"]=="historical"],
                         ["El límite del taller es 0,250 SYS."])
        for other in ("¿Cuál era el límite anterior?", "¿Cuál es el límite del taller?",
                      "¿Cuál era el límite original del estudio?"):
            self.assertNotIn("historical",[x["kind"] for x in self.read(other)[0]])
        self.dm("Corrección, el límite del taller es 0,100 SYS.",reply=old,unread=True)
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertNotIn("taller",str(self.read(query)[0]))

    def test_long_messages_prioritize_a_whole_matching_correction(self):
        filler="Check the separate agenda for the latest drawings. "*25
        for title,change in (("Juniper limit","Correction. The Juniper limit is 0.125 SYS."),
                             ("Myrtle budget","Correction, use 0.125 SYS instead."),
                             ("Willow cap","Correction, use 0.125 SYS, not 0.0125 SYS.")):
            with self.subTest(title=title):
                body=f"The {title} is 0.250 SYS. {filler}{change}"
                ref=self.dm(body)
                rows,stamp=self.find(f"What is the current {title}?")
                self.assertEqual((rows[0]["ref"],rows[0]["text"]),(f"dm:{ref}",change))
                self.assertIn(dict(id=ref,text=change),stamp.events)
                if title not in change:
                    self.assertEqual(rows[0]["topic"],f"The {title}")
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
                self.assertEqual(self.find(f"dm:{ref}")[0][0]["text"],body)

    def test_long_excerpt_has_no_guess_when_the_correction_cannot_fit(self):
        old="The Willow cap is 0.250 SYS."
        change="Correction. The Willow cap is 0.125 SYS, not "+"the old estimate of "*20+"0.250 SYS."
        body=old+" "+change
        ref=self.dm(body)
        row,=self.read("What is the current Willow cap?")[0]
        self.assertEqual((row["ref"],row["text"],row["excerpt"]),(f"dm:{ref}","",True))
        self.assertEqual(self.find(f"dm:{ref}")[0][0]["text"],body)

    def test_later_restatement_after_short_or_full_quoted_value(self):
        for label,update in (("Maple","Use 105 SYS instead."),
                             ("Juniper","The Juniper budget is 105 SYS.")):
            with self.subTest(label=label):
                current=f"The {label} budget"
                first=self.dm(f"{current} is 150 SYS.")
                self.now+=1
                middle=self.dm(update,reply=first)
                question=f"What is the current {label} budget?"
                rows,stamp=self.find(question)
                self.assertEqual(rows[0]["ref"],f"dm:{middle}")
                self.now+=1
                final=self.say(f"{current} is now 95 SYS.")
                self.assertFalse(dialogue.current(self.db,stamp,self.now))
                latest,original=self.find(f"dm:{first}")[0]
                self.assertEqual((latest["ref"],latest["replaces"]),(f"voice:{final}",f"dm:{middle}"))
                self.assertEqual(original["kind"],"historical")
                self.assertNotIn(update,str(self.find(question)[0]))

    def test_quoted_value_carries_its_own_unit_and_does_not_move_other_fields(self):
        first=self.dm("The Cypress budget is 100 SYS.")
        moved=self.dm("Use 95 CAD instead.",reply=first)
        ref=f"dm:{first}"
        _,stamp=self.find(ref)
        self.dm("The Cypress budget is 75 SYS.")
        self.dm("The Willow budget is 80 CAD.",reply=moved)
        self.dm("The Cypress budget is 70 USD.",reply=moved)
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.assertEqual(self.find(ref)[0][0]["ref"],f"dm:{moved}")
        self.now+=1
        current=self.say("The Cypress budget is 65 CAD.")
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        self.assertEqual(self.find(ref)[0][0]["ref"],f"voice:{current}")

    def test_date_and_time_remain_separate_through_named_corrections(self):
        day=self.dm("The Laurel launch date is Tuesday.")
        hour=self.dm("The Laurel launch time is 15:45 UTC.")
        _,stamp=self.find(f"dm:{day}")
        self.now+=1
        later=self.say("Correction. The Laurel launch time is 16:45 UTC.")
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.now+=1
        friday=self.say("Correction. The Laurel launch date is Friday.")
        self.assertFalse(dialogue.current(self.db,stamp,self.now))
        for field,first,latest in (("time",hour,later),("date",day,friday)):
            with self.subTest(field=field):
                items,_=self.find(f"What was the original Laurel launch {field}?")
                self.assertEqual([r["ref"] for r in items[:2]],[f"voice:{latest}",f"dm:{first}"])
                self.assertEqual(items[1]["kind"],"historical")
                self.assertEqual(self.read(f"What is the current Laurel launch {field}?")[0][0],items[0])

    def test_abbreviated_dates_and_times_keep_the_full_sentence(self):
        cases=[
            ("Hawthorn","The Hawthorn launch is Dec. 17, 2027 at 18:00 UTC."),
            ("Banyan","La entrega de Banyan es el 19 de ene. de 2027 a las 09:35 UTC."),
            ("Willow","The Willow workshop is 10 a.m. PST, not 10 a.m. UTC."),
            ("Birch","The Birch fee is approx. 0.00004500 SYS."),
            ("Ivy","The Ivy workshop is at 11 p.m."),
            ("Fir","The Fir budget is 0.020 SYS."),
        ]
        for topic,focus in cases:
            with self.subTest(topic=topic):
                tail="17 unrelated entries are still open." if topic=="Fir" else "Next comes the appendix."
                body="Separate captions need proofreading. "*12+focus+" "+tail
                key=self.dm(body)
                rows,stamp=self.read(topic)
                self.assertEqual(rows[0]["text"],focus)
                self.assertTrue(dialogue.current(self.db,stamp,self.now))
                self.assertEqual(self.find(f"dm:{key}")[0][0]["text"],body)

    def test_citing_the_date_while_amending_the_time_preserves_the_date(self):
        day=self.dm("The Hazel launch date is Saturday.")
        _,stamp=self.find(f"dm:{day}")
        self.dm("Correction. The Hazel launch time is 11:35 UTC.",reply=day)
        self.assertTrue(dialogue.current(self.db,stamp,self.now))
        self.assertEqual([r["ref"] for r in self.find(f"dm:{day}")[0]],[f"dm:{day}"])

    def test_inline_numeric_corrections_need_one_compatible_subject(self):
        for topic,first,change,eligible in (
            ("Alder","The Alder fee is 0.200 SYS.","Correction: 0.020 SYS, not 0.200 SYS.",True),
            ("Olmo","El límite de Olmo es −0,200 SYS.","Corrección: −0,020 SYS, no −0,200 SYS.",True),
            ("Larch","The Larch fee is 47 CAD.","Correction: 44 USD.",False),
            ("Elm","The Elm fee is 44 SYS.","The Ash fee is 50 SYS. Correction: 42 SYS.",False),
        ):
            with self.subTest(topic=topic):
                body="Check capitalization. "*20+first+" "+change
                self.dm(body)
                row=self.read(topic)[0][0]
                self.assertEqual(row["text"],change if eligible else first)
