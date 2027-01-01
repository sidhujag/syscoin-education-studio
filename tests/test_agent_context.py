"""Offline checks for the common text and live private context window."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_call_memory, agent_context, agent_memory, agent_recall, agent_reflection
from studio import agent_observation_turn as attention
from studio.agent_store import encode


def observation(at,thread="dm:1",*,source="studio_chat",text="update",**fields):
    ident=f"{source}:{at}:receipt"
    body=dict(id=ident,source=source,at=at,text=text,**fields)
    if thread:
        body["thread"]=thread
    return dict(id=ident,source=source,source_id=at,observed=at,body=body)


class AgentContextTests(TestCase):
    def setUp(self):
        self.db=Mock()
        self.db.execute.return_value.fetchone.return_value=("identity","actor")
        self.agent=object()
        self.sources=["studio_chat","meet_calls","studio_callbacks"]
        self.rows=self.enterContext(patch.object(attention,"observations"))

    def test_call_hint_tracks_retained_excerpts_and_independent_window_gaps(self):
        excerpt,full=observation(1,excerpt=True)["body"],observation(2)["body"]
        pins=agent_call_memory.ContextPins({excerpt["id"]:"one",full["id"]:"two"})
        pins.bodies=(excerpt,full)
        for gap in (False,True):
            pins.omitted=gap
            pins.header=agent_call_memory._observation_header(pins.bodies,gap)
            cached=pins.header+encode(pins.bodies)
            self.assertEqual(cached.count(agent_context.HISTORY_HINT),1)
            kept,_,_,_=pins.renderer_view(cached,exclude={full["id"]})
            self.assertEqual(kept.count(agent_context.HISTORY_HINT),1)
            final,_,_,_=pins.renderer_view(cached,current=lambda row:row is full)
            self.assertIn(full["id"],final)
            self.assertNotIn(excerpt["id"],final)
            self.assertEqual(final.count(agent_context.HISTORY_HINT),int(gap))
            self.assertEqual(pins.renderer_view(cached,current=lambda row:False)[0],"")
            # A direct copy covers the row while a separate gap can remain.
            only_hint,_,proof,_=pins.renderer_view(cached,exclude=set(pins))
            self.assertEqual(only_hint,("\n"+agent_context.HISTORY_HINT) if gap else "")
            self.assertFalse(proof)

    def test_native_excerpt_hint_belongs_to_the_first_excerpt_frame_group(self):
        rows=[observation(i,excerpt=i>1)["body"] for i in (1,2,3)]
        pins=agent_call_memory.ContextPins({row["id"]:str(i) for i,row in enumerate(rows)})
        pins.bodies=tuple(rows)
        for gap in (False,True):
            pins.omitted=gap
            pins.header=agent_call_memory._observation_header((),gap)
            parts=list(pins.native_parts(""))
            by_row=["".join(text for text,_,keys in parts if row["id"] in keys) for row in rows]
            self.assertEqual([text.count(agent_context.HISTORY_HINT) for text in by_row],
                             [1,0,0] if gap else [0,1,0])
            self.assertTrue(all("history_hint" not in row for row in rows))

    def test_final_excerpt_hint_counts_only_selected_projected_rows(self):
        from studio import agent_inference
        excerpt=dict(id="earlier",text="Short … end",excerpt=True)
        short=dict(id="neighbor",text="Complete result.")
        frame=agent_memory.Context(1,"personal","",recent_observations=(excerpt,short))
        hint=agent_context.HISTORY_HINT
        guide="Current authorized task."
        for records,want in (([excerpt,short],1),([short],0),([],0),
                             ([dict(excerpt,id="not-selected"),short],0),
                             ([dict(short,excerpt=True)],0),
                             ([dict(excerpt,excerpt=False),short],0)):
            for parent in ("top","nested"):
                packet=dict(recent_observations=records) if parent=="top" else dict(your_memory=dict(recent_observations=records))
                prompt=encode(packet)
                self.assertEqual(agent_inference._presented_history(prompt,guide,frame).count(hint),want)
                self.assertEqual(agent_inference._presented_history(prompt,guide+"\n"+hint,frame).count(hint),1)
                self.assertEqual(agent_inference._presented_history(prompt,guide,None),guide)
                self.assertEqual(agent_inference._bound(prompt,guide,None,frame=frame)-
                                 agent_inference._bound(prompt,guide,None),want*(len(hint.encode())+2))
        for raw in ("ordinary raw prose", "[]", "null", '{"your_memory":null}',
                    '{"recent_observations":"unexpected"}','{"recent_observations":[null,{"id":[]}]}'):
            self.assertEqual(agent_inference._presented_history(raw,guide,frame),guide)

    def test_discarded_previous_words_do_not_leave_a_hint_without_a_memory_frame(self):
        from studio import agent_inference
        pin=("model:earlier","proof")
        words=dict(source_id=pin[0],text="Long … passage",excerpt=True)
        hint=agent_context.HISTORY_HINT
        for body,prior,want in (({},pin,0),(dict(previous_action_text=words),None,0),
                                (dict(previous_action_text=dict(words,source_id="other")),pin,0),
                                (dict(previous_action_text=words),pin,1)):
            prompt=encode(body)
            self.assertEqual(agent_inference._presented_history(prompt,"guide",None,prior).count(hint),want)
            self.assertEqual(agent_inference._bound(prompt,"guide",None,prior=prior)-
                             agent_inference._bound(prompt,"guide",None),want*(len(hint.encode())+2))

    def test_limit_counts_admitted_rows_and_preserves_source_text(self):
        stop=dict(text="Pickup cancelled.")
        unbroken=[(i,dict(text="é"*2000)) for i in range(8)]
        records,omitted=agent_context.pack([*unbroken,(8,stop),(9,dict(text="later"))],limit=1)
        self.assertTrue(omitted)
        self.assertEqual(records,[(8,stop)])
        text="仕入れの確認が必要です。明日の到着予定を調べてください。"*60
        captions=[(i,dict(text=text,id=i)) for i in range(8)]
        records,omitted=agent_context.pack([*captions,(8,stop)],limit=8)
        self.assertTrue(omitted)
        self.assertIn((8,stop),records)
        self.assertLessEqual(len(encode([row for _,row in records]).encode()),3600)
        self.assertTrue(records[0][1]["excerpt"])
        start,end=records[0][1]["text"].split(" … ")
        self.assertTrue(text.startswith(start) and text.endswith(end))
        self.assertEqual(captions[0][1]["text"],text)

    def test_excerpt_overhead_cannot_displace_a_higher_priority_original(self):
        # The excerpt marker costs more bytes than the words it replaces.
        current=("current",dict(text="pending report "*34+"now"))
        older=("older",dict(text="Previous update"))
        budget=len(encode([current[1]]).encode())
        entries=[current,older]
        self.assertEqual(agent_context.pack(entries,budget=budget),([current],True))
        self.assertEqual(agent_context.pack(entries,budget=budget-1),([older],True))

    def test_recent_keeps_an_intact_identifier_at_the_exact_view_budget(self):
        item=observation(1,text="")
        identifier="x"*(3600-len(encode([item["body"]]).encode()))
        item["body"]["text"]=identifier
        self.rows.return_value=[observation(2,text=identifier+"x"),item]
        rows,omitted=agent_context.recent(self.db,self.agent,self.sources,limit=1)
        self.assertEqual(rows,[item])
        self.assertTrue(omitted)
        self.assertEqual(len(encode([agent_context.payload(item)]).encode()),3600)

    def test_flattened_tool_groups_at_the_exact_byte_boundary(self):
        spoken=dict(role="user",content="Pour demain. "*70)
        tool=[dict(type="function_call",call_id="a"),dict(type="function_call_output",call_id="a",output="OK")]
        entries=[("latest",tool),("spoken",[spoken])]
        budget=len(encode([spoken,*tool]).encode())
        self.assertEqual(agent_context.pack(entries,budget=budget),(entries,False))


    def test_call_history_fits_wire_bytes_and_only_excerpts_admitted_prose(self):
        spoken=dict(role="user",content="First shipment. "+"Numbered crates are checked. "*48+"End shipment.")
        original=[dict(spoken,_chat_source=7,_chat_complete=True)]
        pending=[dict(spoken,_chat_event=7,_chat_complete=True)]
        budget=len(encode([spoken]).encode())
        for group in (original,pending):
            self.assertEqual(agent_context.pack([(0,group)],budget=budget),([(0,group)],False))
        # The original is retained locally; only this packed historical
        # presentation may omit its middle and must not deduplicate a quote.
        fitted,pressure=agent_context.pack([(0,original)],budget=700)
        self.assertTrue(pressure)
        row=fitted[0][1][0]
        self.assertEqual(row["_chat_source"],7)
        self.assertNotIn("_chat_complete",row)
        self.assertIn(" … ",row["content"])
        self.assertEqual(original,[dict(spoken,_chat_source=7,_chat_complete=True)])
        self.assertLessEqual(len(encode([agent_context.call_input(row)]).encode()),700)
        multipart=[dict(role="user",content=spoken["content"][:600],_chat_source=7),
                   dict(role="user",content=spoken["content"][600:],_chat_source=7,_chat_complete=True)]
        for group in (pending,multipart):
            self.assertEqual(agent_context.pack([(0,group)],budget=700),([],True))


    def test_busy_thread_preserves_other_recent_conversations_then_fills_by_time(self):
        group=observation(1,"group:5")
        meet=observation(2,None,source="meet_calls")
        other=observation(3,"group:8")
        busy=[observation(i) for i in range(4,11)]
        self.rows.return_value=[*busy,other,group,meet]
        rows,omitted=agent_context.recent(self.db,self.agent,self.sources,limit=5,exclude_ticket="ongoing")
        self.assertEqual(rows,[busy[-1],other,meet,group,busy[-2]])
        self.assertIs(rows[3],group)
        self.assertTrue(omitted)
        self.rows.assert_called_once_with(self.db,self.agent,self.sources,limit=10,per_source=True,
                                          exclude_ticket="ongoing")

    def test_exact_exclusions_and_hidden_rows_do_not_displace_valid_records(self):
        meet=observation(4,None,source="meet_calls",reply_allowed=True,reply_purpose="mail")
        other=observation(5,"group:9")
        prior=observation(6)
        self.rows.return_value=[meet,other,prior,observation(4),observation(7,source="studio_callbacks"),
                                observation(8,withheld=True),observation(9,superseded=True)]
        rows,omitted=agent_context.recent(self.db,self.agent,self.sources,limit=2,
                                          exclude_events={4,7},exclude={prior["id"]})
        self.assertEqual(rows,[other,meet])
        self.assertFalse(omitted)
        body=agent_context.payload(meet)
        self.assertNotIn("reply_allowed",body)
        self.assertNotIn("reply_purpose",body)
        self.assertTrue(meet["body"]["reply_allowed"])

    def test_bounded_text_window_is_chronological_and_pinned_only_to_included_rows(self):
        meet=observation(1,None,source="meet_calls",role="context",direction="context",audience="meeting")
        group=observation(2,"group:3")
        self.rows.return_value=[meet,group,*[observation(i,text="é"*600) for i in range(3,9)]]
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin",side_effect=lambda db,key,agent: ("pin",key)):
            records,pins,omitted=agent_reflection._recent(self.db,"approved")
        self.assertTrue(omitted)
        self.assertLessEqual(len(encode(records).encode()),3600)
        self.assertEqual([r["at"] for r in records],[1,2,7,8])
        self.assertEqual(pins,{r["id"]:("pin",r["id"]) for r in records})
        self.assertEqual(records[0],meet["body"])

    def test_text_prompt_omission_hint_only_for_a_partial_window(self):
        frame=agent_memory.Context(revision=1,scope="personal",profile="",source="received",draft_context=True)
        decision=SimpleNamespace(event=14,conversation=True)
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin",return_value="pin"), \
             patch.object(agent_memory,"settings",return_value={"revision":1}), \
             patch.object(agent_memory,"compact"), patch.object(agent_memory,"delivery_hint",return_value=""), \
             patch.object(agent_memory,"performance",return_value=None):
            for count,partial in ((14,True),(12,False)):
                self.rows.return_value=[observation(i) for i in range(1,count+1)]
                prompt,instructions,_,saved=agent_reflection.augment(
                    self.db,1,"{}","guide",{},goal=None,frame=frame,decision=decision,route="approved")
                self.assertEqual(agent_context.HISTORY_HINT in instructions,partial)
                records=json.loads(prompt)["your_memory"]["recent_observations"]
                self.assertEqual(len(records),12)
                self.assertEqual(records[-1]["at"],13 if partial else 12)
                self.assertEqual(tuple(records),saved.recent_observations)

    def test_no_authority_never_opens_local_sources(self):
        with patch.object(agent_call_memory,"natural_authority",return_value=None):
            self.assertIsNone(agent_reflection._recent(self.db,"withdrawn"))
        self.rows.assert_not_called()

    def test_empty_or_short_filtered_pages_give_no_hint(self):
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin") as pin:
            for rows in ([], [observation(i,source=s,withheld=True) for s in self.sources for i in range(10)]):
                self.rows.return_value=rows
                self.assertEqual(agent_context.recent(self.db,self.agent,self.sources),([],False))
                self.assertIsNone(agent_reflection._recent(self.db,"approved"))
            pin.assert_not_called()

    def test_full_filtered_page_of_any_source_gives_only_a_history_hint(self):
        with patch.object(agent_recall,"record_pin") as pin, \
             patch.object(agent_memory,"settings",return_value={"revision":1}), \
             patch.object(agent_memory,"compact"), patch.object(agent_memory,"delivery_hint",return_value=""), \
             patch.object(agent_memory,"conversation") as conversation:
            original=encode(dict(your_memory=dict(reminders=[])))
            decision=SimpleNamespace(conversation=True)
            for source in attention.SOURCES:
                with self.subTest(source=source), \
                     patch.object(agent_call_memory,"natural_authority",return_value=(1,[source])):
                    self.rows.return_value=[observation(i,source=source,withheld=True) for i in range(24)]
                    self.assertEqual(agent_reflection._recent(self.db,"approved"),((),{},True))
                    prompt,instructions,_,saved=agent_reflection.augment(
                        self.db,1,original,"guide",{},goal=None,frame=None,decision=decision,route="approved")
                    self.assertEqual(prompt,original)
                    self.assertIn(agent_context.HISTORY_HINT,instructions)
                    self.assertIsNone(saved)
            pin.assert_not_called()
            conversation.assert_not_called()

    def test_seen_ids_filter_the_bounded_page_without_expanding_it(self):
        rows=[observation(i) for i in range(24)]
        seen={observation(i)["id"]:"stamp" for i in range(1,2001)}
        self.rows.return_value=rows
        self.assertEqual(agent_context.recent(self.db,self.agent,self.sources,exclude=seen),([rows[0]],True))
        self.assertEqual(self.rows.call_args.kwargs["limit"],24)
        seen[rows[0]["id"]]="stamp"
        self.assertEqual(agent_context.recent(self.db,self.agent,self.sources,exclude=seen),([],True))
        self.assertEqual(self.rows.call_args.kwargs["limit"],24)

    def test_inherited_prompt_excludes_exact_reminders_and_receipts_before_selection(self):
        entries=[observation(i) for i in range(1,16)]
        self.rows.return_value=entries
        frame=agent_memory.Context(revision=1,scope="personal",profile="",draft_context=True)
        original=dict(reminders=[dict(source_id=entries[-1]["id"])],recent_dialogue=[dict(id=14)])
        decision=SimpleNamespace(event=13,conversation=True)
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin",return_value="pin"), \
             patch.object(agent_memory,"settings",return_value={"revision":1}), \
             patch.object(agent_memory,"compact"), patch.object(agent_memory,"delivery_hint",return_value=""), \
             patch.object(agent_memory,"conversation",return_value=frame):
            prompt,instructions,_,saved=agent_reflection.augment(
                self.db,1,encode(dict(your_memory=original)),"guide",{},goal=None,frame=None,decision=decision,route="approved")
        result=json.loads(prompt)["your_memory"]
        self.assertEqual([r["at"] for r in result.pop("recent_observations")],list(range(1,13)))
        self.assertEqual(original,result)
        self.assertEqual(set(saved.recent_pins),{r["id"] for r in entries[:12]})
        self.assertNotIn(agent_context.HISTORY_HINT,instructions)
        self.assertEqual(self.rows.call_args.kwargs["limit"],27)

    def test_shared_packer_keeps_complete_sources_and_linked_earlier_excerpts(self):
        self.rows.return_value=[observation(i,text=f"Start {i}. "+("Résumé. "*500)+f" Final {i}.",
            sender="Zoe",audience="private") for i in range(1,5)]+[observation(5,text="Next step.")]
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin",side_effect=lambda db,key,agent: ("pin",key)):
            records,pins,omitted=agent_reflection._recent(self.db,"approved")
        self.assertFalse(omitted)  # All five handles survived. The four excerpts are marked below.
        self.assertEqual([r["at"] for r in records],[1,2,3,4,5])
        self.assertLessEqual(len(encode(records).encode()),3600)
        self.assertEqual(records[-1],self.rows.return_value[-1]["body"])
        for row in records[:-1]:
            self.assertTrue(row["excerpt"])
            self.assertIn(f"Start {row['at']}.",row["text"])
            self.assertIn(f"Final {row['at']}.",row["text"])
            self.assertEqual(row["sender"],"Zoe")
        self.assertEqual(pins,{r["id"]:("pin",r["id"]) for r in records})

    def test_oversized_observation_gives_only_a_history_hint(self):
        self.rows.return_value=[observation(1,text="é"*2000)]
        with patch.object(agent_call_memory,"natural_authority",return_value=(1,self.sources)), \
             patch.object(agent_recall,"record_pin") as pin:
            self.assertEqual(agent_reflection._recent(self.db,"approved"),((),{},True))
            pin.assert_not_called()
