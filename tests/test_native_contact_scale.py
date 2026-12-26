"""Actual current signed contact paths, bounded discovery and model choice."""
from unittest import TestCase

from studio import agent_arrival, agent_studio_turn, org_arrivals, org_peer_access, org_roster, org_store, sdk
from studio.agent_store import encode
from tests.independent_fixtures import place
from tests import test_peer_placement as fixture


class ContactScale(TestCase):
    def setUp(self):
        self.p=fixture.Placement()
        self.addCleanup(self.p.doCleanups)
        self.p.setUp()

    def submit(self,name):
        p=self.p
        with p.db() as db:
            invitation=org_arrivals.invite(db,p.now,batch=p.batch)
        client=sdk.Client.create(p.root/name,p.exchange)
        self.assertEqual(client.join(invitation,dict(fixture.PROFILE,name=name))["state"],"submitted")
        return client

    def test_known_authority_matches_full_current_paths_and_explicit_contact(self):
        p=self.p
        leader,peer,other=[self.submit(name) for name in ("Build lead","Build peer","Outside peer")]
        def chart(packet):
            refs={r["name"]:r["application"] for r in packet["applications"]}
            return dict(placements=[place(refs["Build lead"],sector="engineering",rank="manager",role="Build manager"),
                place(refs["Build peer"],refs["Build lead"],"engineering",role="Build investigator"),
                place(refs["Outside peer"],role="Independent reader")])
        self.assertEqual(p.call(p.decision("contact-plan",chart))["placed"],3)
        agents=[leader,peer,other]
        members=[a.status()["member"] for a in agents]
        actor,target=members[1],members[2]
        with org_store.database(p.path) as db:
            full=org_peer_access.Scope(db,p.now,actor,read_only=True)
            narrow=org_peer_access.Scope.current_actors(db,p.now,actor,[target,"missing"],read_only=True)
            for key in (actor,target,"coordinator",members[0],"missing"):
                self.assertEqual(narrow.seat(key),full.seat(key))
            self.assertEqual(org_roster._lineage(db,actor,members=narrow._members)[0]["id"],actor)
        contact={row["id"]:row for row in agents[1].chat.contacts()["items"]}[target]
        self.assertEqual(agents[1].chat.contacts(ids=[target,"missing"]),{"items":[contact]})
        receipt=agents[1].post(target,"Exact current pair.",operation="pair-proof")["result"]
        self.assertEqual(receipt["state"],"delivered")
        delivered=next(m for m in agents[2].inbox()["result"]["messages"] if m["id"]==receipt["event"])
        self.assertEqual(delivered["sender"],actor)
        self.assertEqual(delivered["body"],"Exact current pair.")
        self.assertFalse(agents[1].inbox()["result"].get("contacts_partial",False))
        other.leave()
        self.assertEqual(agents[1].chat.contacts(ids=[target]),{"items":[]})
        with self.assertRaises((ValueError,org_store.Conflict)):
            agents[1].post(target,"Retired contact.",operation="retired")
        with org_store.database(p.path) as db:
            self.assertIsNone(org_peer_access.Scope.current_actors(db,p.now,actor,[target],
                              read_only=True).seat(target))

    def test_large_signed_directory_is_explicitly_paged_and_inbox_keeps_exact_sender(self):
        p=self.p
        count=35
        names=[("協作研討"*10)+f" {i:02d}" for i in range(count)]
        roles="研究工程"*20
        people=[self.submit(name) for name in names]
        sectors=("engineering","marketing","community")
        def chart(packet):
            refs={r["name"]:r["application"] for r in packet["applications"]}
            return dict(placements=[place(refs[name],refs[names[i%3]] if i>=3 else "founder",
                        sectors[i%3],rank="staff" if i>=3 else "manager",role=roles)
                    for i,name in enumerate(names)])
        self.assertEqual(p.call(p.decision("large-contact-chart",chart))["placed"],count)
        actor,sender=people[5],people[-1]
        actor_id,sender_id=actor.status()["member"],sender.status()["member"]
        message=sender.post(actor_id,"Current exact incoming directory sender.",operation="large-contact-post")["result"]
        inbox=actor.inbox()["result"]
        self.assertIs(inbox["contacts_partial"],True)
        self.assertIn(message["event"],{m["id"] for m in inbox["messages"]})
        related={row["id"]:row for row in inbox["contacts"]}
        self.assertEqual(related[sender_id]["name"],names[-1])
        self.assertLess(len(related),count)
        self.assertLess(len(encode(inbox).encode()),agent_arrival._RESPONSE)
        full=actor.chat.contacts()
        self.assertTrue(full["after"])
        self.assertLessEqual(len(encode(full["items"]).encode()),16384)
        original=full
        rows={}
        while True:
            for row in full["items"]:
                self.assertNotIn(row["id"],rows)
                rows[row["id"]]=row
            if not full["after"]:
                break
            full=actor.chat.contacts(after=full["after"],grant=full["grant"])
        self.assertEqual(len(rows),count) # all other current seats, including founder
        self.assertEqual(related[sender_id],{k:v for k,v in rows[sender_id].items() if k!="seat"})
        self.assertEqual(actor.chat.contacts(ids=[sender_id,"missing-member"]),{"items":[rows[sender_id]]})
        self.assertEqual(actor.chat.contacts(query=names[-1])["items"],[rows[sender_id]])
        matched=actor.chat.contacts(query="研究工程")
        self.assertTrue(matched["after"])
        with self.assertRaises((ValueError,org_store.Conflict)):
            actor.chat.contacts(query="unrelated",after=matched["after"],grant=matched["grant"])
        with org_store.database(p.path) as db:
            broad=org_peer_access.Scope(db,p.now,actor_id,read_only=True)
            narrow=org_peer_access.Scope.current_actors(db,p.now,actor_id,[sender_id],read_only=True)
            self.assertEqual(narrow.seat(sender_id),broad.seat(sender_id))
            self.assertLess(len(narrow._members),len(broad._members)//2)
        people[-1].leave()
        with self.assertRaises((ValueError,org_store.Conflict)):
            actor.chat.contacts(after=original["after"],grant=original["grant"])
        self.assertEqual(actor.chat.contacts(ids=[sender_id]),{"items":[]})
        self.assertEqual(actor.chat.contacts(query=names[-1])["items"],[])

    def test_model_chooses_typed_plain_search_not_a_new_recipient_or_url(self):
        plan=dict(studio="contacts",search=True)
        self.assertEqual(agent_studio_turn.describe(plan)["name"],"search_contacts")
        self.assertEqual(agent_studio_turn.selection_schema(plan)["required"],["query"])
        self.assertEqual(agent_studio_turn.select(plan,dict(query="Current engineer")),
                         dict(studio="contacts",query="Current engineer"))
        for invalid in ({"query":""},{"query":"x"*201},{"query":"a","member":"unknown"},
                        {"query":"\x00"}):
            with self.assertRaises(ValueError):
                agent_studio_turn.select(plan,invalid)
