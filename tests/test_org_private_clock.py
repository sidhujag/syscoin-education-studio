"""Source time, snapshot time and private call delivery with offline transports."""
import json
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_voice, org_spoken, org_store as store
from tests import test_cloud_context as wire, test_cloud_direct as direct


ACTOR="coordinator"
OLD="The Wisteria fee is 0.250 SYS."
NEW="Correction. The Wisteria fee is 0.125 SYS."
QUESTION="What is the Wisteria fee?"
TICKET="private-clock-ticket-0001"


class PrivateClock(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))

    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_active_turn_and_later_lookup_each_use_one_snapshot(self):
        p=self.fixture(wire.Packet)
        f=p.f
        with store.database(f.path,write=True) as db:
            old=store.event(db,f.now-90000,"owner","message","Earlier",OLD,peer=ACTOR)
            store.event(db,f.now-87000,"owner","message","Later",NEW,peer=ACTOR)
        p.lookup=f"@dialogue:dm:{old}"
        p.during=lambda:setattr(f,"now",f.now+5)
        packet=p.turn(question=QUESTION)
        self.assertEqual(len(p.packets),2)
        first=wire.content(packet)
        self.assertEqual(first["at"],"2027-01-15T08:00:00+00:00")
        self.assertEqual(first["private_dialogue"][0]["at"],"2027-01-14 07:50:00 UTC")
        self.assertNotIn(OLD,str(first))
        instructions="".join(item["text"] for item in packet["input"][0]["content"])
        self.assertIn(org_spoken.DATES,instructions)
        self.assertNotIn(first["at"],instructions)
        result=json.loads(p.packets[1]["input"][-1]["output"])
        self.assertEqual(result["as_of_utc"],"2027-01-15 08:00:05 UTC")
        self.assertEqual([(r["at"],r["kind"]) for r in result["dialogue"]],[
            ("2027-01-14 07:50:00 UTC","correction"),("2027-01-14 07:00:00 UTC","historical")])

    def test_stopped_snapshot_survives_elapsed_seconds_at_both_checks(self):
        f=self.fixture(direct.Direct)
        f.post(OLD)
        f.now+=86400
        msg=f.post(QUESTION)
        f.now+=60
        def prepare(sector):
            f.now+=4
            return "fixture-only"
        def answer():
            f.now+=7
            return direct.reply(direct.response(dict(answer="That was yesterday's estimate.")))
        f.sector.side_effect=prepare
        f.transport.getresponse.side_effect=answer
        receipt=f.ask(msg)
        self.assertEqual(receipt["state"],"answered")
        self.assertEqual(f.ask(msg),receipt)
        self.assertEqual(len(f.sent),1)
        self.assertEqual(f.now,1800086471)
        packet=json.loads(f.sent[0]["input"])
        self.assertEqual(packet["person"]["private_dialogue"][0]["at"],"2027-01-15 08:00:00 UTC")
        self.assertEqual(packet["messages"][0]["created_at"],1800086400)
        self.assertEqual(packet["person"]["as_of_utc"],"2027-01-16 08:01:00 UTC")
        self.assertEqual(f.sent[0]["input"].count("as_of_utc"),1)
        self.assertNotIn("2027-01-16",f.sent[0]["instructions"])
        self.assertIn(org_spoken.DATES,f.sent[0]["instructions"])

    def live(self):
        f=self.fixture(direct.Direct)
        f.s.config.deployment="offline"
        f.s.presence=lambda:(True,True)
        f.swarm.org_index=Mock()
        f.swarm.org_index.query.return_value=None
        clock=self.enterContext(patch.object(cloud_voice,"time",wraps=time))
        clock.time.side_effect=lambda:f.now
        return f

    def test_redial_refreshes_the_clock_in_input_and_each_private_tool_result(self):
        f=self.live()
        cloud_voice.reserve(f.s,ACTOR,TICKET)
        cloud_voice.mark_live(f.s,TICKET,"local")
        line=dict(id="old",role="user",text=OLD,to=500,**{"from":0})
        f.now+=1
        cloud_voice.process(f.s,TICKET,dict(lines=[line]))
        cloud_voice.end(f.s,TICKET)
        with store.database(f.path) as db:
            note=db.execute("SELECT note FROM org_spoken").fetchone()[0]
        f.now+=86400
        f.post(NEW)
        f.now+=60
        new=TICKET+"2"
        profile,_=cloud_voice.reserve(f.s,ACTOR,new)
        cloud_voice.mark_live(f.s,new,"local")
        self.assertIn("2027-01-16 08:01:01 UTC",profile["input"][-1]["content"][0]["text"])
        for prompt in (profile["instructions"],profile["delegation"]["responses"]["instructions"]):
            self.assertNotIn("08:01:01 UTC",prompt)
            self.assertIn(org_spoken.DATES,prompt)
        self.assertNotIn(OLD,str(profile))
        def tool(name,**fields):
            f.now+=10
            action=dict(name=name,call_id=f"test-{f.now}",arguments=json.dumps(fields))
            result=cloud_voice.process(f.s,new,dict(tools=[action]))
            return json.loads(next(e["item"]["output"] for e in result["events"]
                                   if e["type"]=="response.item.create"))
        exact=tool("search_studio",query=f"@dialogue:voice:{note}")
        self.assertEqual(exact["as_of_utc"],"2027-01-16 08:01:11 UTC")
        self.assertEqual([(r["text"],r["at"]) for r in exact["dialogue"]],[
            (NEW,"2027-01-16 08:00:01 UTC"),(OLD,"2027-01-15 08:00:00 UTC")])
        topic=tool("search_studio",query="Wisteria fee")
        self.assertEqual(topic["as_of_utc"],"2027-01-16 08:01:21 UTC")
        self.assertNotIn(OLD,str(topic))
        status=tool("studio_status",refresh_servers=False)
        self.assertEqual(status["as_of_utc"],"2027-01-16 08:01:31 UTC")
        self.assertTrue(status["worker_online"])
        self.assertFalse(f.sent)

    def test_live_dm_is_dated_once_at_creation_even_when_delivery_is_retried(self):
        f=self.live()
        cloud_voice.reserve(f.s,ACTOR,TICKET)
        cloud_voice.mark_live(f.s,TICKET,"local")
        f.now+=15
        body="Revisión de la tarifa para mañana. "*22+"Fin."
        f.post(body)
        f.now+=17
        offered=cloud_voice.process(f.s,TICKET,{})
        f.now+=9
        self.assertEqual(cloud_voice.process(f.s,TICKET,{}),offered)
        chunks=[e["content"] for e in offered["events"]]
        self.assertGreater(len(chunks),1)
        self.assertEqual("".join(chunks).count("2027-01-15 08:00:15 UTC"),1)
        self.assertTrue(all(len(part.encode())<512 for part in chunks))
        self.assertEqual("".join(part.split("wrote ",1)[1] for part in chunks),body)
        self.assertFalse(cloud_voice.process(f.s,TICKET,dict(through=offered["through"]))["events"])
