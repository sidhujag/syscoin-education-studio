"""Owner-confirmed retirement never needs cooperation from the former signer."""
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from studio import (agent_arrival, agent_resources, cloud_assembly, org_peer_access,
                    org_peers, org_store, organization)
from studio.agent import Agent
from studio.agent_store import digest
from tests import test_cloud_email_invites as relay
from tests.independent_fixtures import current, place
from tests.test_agent_arrival import PROFILE
from tests.test_peer_records import need


class Retirement(TestCase):
    db, api = relay.Email.db, relay.Email.api

    def setUp(self):
        relay.Email.setUp(self)
        self.api(dict(action="access",enabled=True,goal="Check the builds",
                      preview=self.api()["access"]["preview"]))
        self.work=agent_resources.Client(self.founder,self.send)

    def send(self, packet):
        response=self.agent_http.post(relay.AGENT,json=packet)
        self.assertNotIn("join1_",response.text)
        if response.status_code in (403,409):
            raise ValueError("The signed action was refused.")
        self.assertEqual(response.status_code,200)
        return response.json()

    def applicant(self, name):
        actor=Agent.create(self.root/name,name)
        self.join(actor,name)
        return actor

    def join(self, actor, name):
        invitation=self.api(dict(action="invite",batch="batch"))["invitation"]
        self.assertEqual(agent_arrival.join(actor,invitation,dict(PROFILE,name=name),self.send)["state"],
                         "submitted")

    def status(self, actor):
        return agent_arrival.call(actor,"status",{},self.send)

    def chart(self, actors, *, manager=None):
        view=self.work.placements()
        plan=current(view["packet"])
        refs={p["name"]:p["application"] for p in view["packet"]["applications"]}
        for name in actors:
            plan[name]=place(refs[name],manager=refs[manager] if manager and name!=manager else "founder",
                             sector="studio",rank="manager" if name==manager else "staff",
                             role="Build verification")
        return self.work.place(view,dict(placements=list(plan.values())),operation=uuid4().hex)

    def offer(self, member, *, expected=200):
        response=self.http.get("/api/studio?op=member-standing&member="+member,
                               headers={"X-Studio-Request":"1","Origin":relay.ORIGIN})
        self.assertEqual(response.status_code,expected)
        if expected==200:
            return response.json().get("retirement")

    def request(self, offer, **fields):
        return dict({k:v for k,v in offer.items() if k!="reports"},
                    action="member_retire",request_id=uuid4().hex,reason="End this Studio placement.",**fields)

    def snapshot(self):
        # Read native durable state, not only a browser projection. A denied
        # retirement may neither rotate a seat nor produce a receipt or hint.
        with self.db() as db:
            return tuple(tuple(tuple(r) for r in db.execute(query)) for query in (
                "SELECT revision FROM studio_workspace WHERE id=1",
                "SELECT version FROM org_control WHERE id=1",
                "SELECT id,active,parent_id,retired_at FROM org_members ORDER BY id",
                "SELECT id,member,state,serial FROM org_arrivals ORDER BY id",
                "SELECT actor,revision FROM org_peer_positions ORDER BY actor",
                "SELECT request_id,digest,response FROM org_receipts ORDER BY request_id",
                "SELECT id FROM org_events ORDER BY id"))

    def test_owner_retirement_fences_old_signer_and_retains_exact_receipts(self):
        person=self.applicant("Tala")
        other=self.applicant("Oren")
        self.assertEqual(self.chart(["Tala","Oren"])["placed"],2)
        member=self.status(person)["member"]
        other_member=self.status(other)["member"]
        personal=person.remember("Private operator memory: Cedar compass")
        work=agent_resources.Client(person,self.send)
        grant=work.sync()["grant"]
        item=need(audience="studio")
        publication=dict(action="publish",grant=grant,operation="before-retirement",item=item)
        record=work.publish(item,grant=grant,operation=publication["operation"])["id"]
        public_key=agent_arrival.public_key(person)
        with self.db() as db:
            version=org_store.settings(db)["version"]
        ordinary_request=uuid4().hex
        owner_event=organization.act(self.service.swarm,dict(action="message",member_id=member,
            body="A private owner question.",version=version,request_id=ordinary_request),now=self.now)["event_id"]

        offer=self.offer(member)
        self.assertEqual(offer["reports"],0)
        self.assertIsNone(self.offer("coordinator"))
        request=self.request(offer)
        original=self.snapshot()
        for invalid in (dict(request,member_id=other_member),dict(request,placement="0"*64),
                        dict(request,version=request["version"]-1),dict(request,batch="wrong"),
                        dict(request,request_id=ordinary_request)):
            self.api(invalid,expected=409)
            self.assertEqual(self.snapshot(),original)
        self.service.identity.validate.return_value=SimpleNamespace(role="viewer",email="viewer@example.invalid",
            expires_at=self.user.expires_at,fresh_until=self.user.fresh_until)
        try:
            self.api(request,expected=403)
            self.offer(member,expected=403)
        finally:
            self.service.identity.validate.return_value=self.user
        self.assertEqual(self.snapshot(),original)
        # The fresh owner may lose their exact session after the write body.
        confirm=self.service.identity.confirm_owner_commit.side_effect
        self.service.identity.confirm_owner_commit.side_effect=lambda *a,**kw:False
        try:
            self.api(request,expected=428)
        finally:
            self.service.identity.confirm_owner_commit.side_effect=confirm
        self.assertEqual(self.snapshot(),original)

        result=self.api(request)
        self.assertEqual(result,dict(state="retired",member=member,version=request["version"]+1))
        current_state=self.snapshot()
        self.assertEqual(self.api(request),result)
        self.assertEqual(self.snapshot(),current_state)
        self.api(dict(request,reason="A different request."),expected=409)
        with self.db() as db:
            version=org_store.settings(db)["version"]
        with self.assertRaises(org_store.Conflict):
            organization.act(self.service.swarm,dict(action="message",member_id=other_member,
                body="Do not duplicate a retirement receipt.",version=version,request_id=request["request_id"]),now=self.now)
        self.assertEqual(self.snapshot(),current_state)
        self.offer(member,expected=409)
        # The original committed operation is still a historical receipt.
        # No new access follows it, even if the old signer has not polled.
        receipt=agent_arrival.call(person,"board",dict(action="receipt",operation=publication["operation"],
            checksum=digest(publication)),self.send)
        self.assertEqual(receipt["state"],"left")
        self.assertEqual(receipt["result"],dict(committed=True,result=dict(id=record,state="open")))
        for channel,data in (("board",dict(action="sync")),("poll",{}),("resource",dict(action="catalog")),
                             ("board",dict(action="publish",grant=grant,operation="new-after-retirement",item=item))):
            with self.assertRaises(ValueError):
                agent_arrival.call(person,channel,data,self.send)
        self.assertEqual(self.status(person)["state"],"left")
        self.assertEqual(self.status(other)["member"],other_member)
        with person.store() as db:
            self.assertEqual(db.execute("SELECT text FROM memories WHERE id=?",(personal,)).fetchone()[0],
                             "Private operator memory: Cedar compass")
        with self.db() as db:
            old=org_store.member(db,member,active=False)
            self.assertFalse(old["active"])
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=%s",(owner_event,)).fetchone()[0],0)
            self.assertEqual(db.execute("SELECT state FROM org_arrivals WHERE member=%s",(member,)).fetchone()[0],"left")
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")},
                             {"coordinator",other_member})
            board=org_peers.Board(org_peer_access.Scope(db,self.now,"owner",owner=True))
            self.assertEqual((board.records[record]["actor"],board.records[record]["state"]),(member,"held"))
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE %s",("%Cedar compass%",)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE %s",("%Cedar compass%",)).fetchone())

        # A willing original signer can join anew, never reclaim an old role
        # by its name or its signing key. All old permissions remain stale.
        self.join(person,"Tala next")
        self.assertEqual(self.chart(["Tala next"])["placed"],1)
        fresh=self.status(person)["member"]
        self.assertNotEqual(fresh,member)
        self.assertEqual(agent_arrival.public_key(person),public_key)
        fresh_work=agent_resources.Client(person,self.send)
        self.assertNotEqual(fresh_work.sync()["grant"],grant)
        with self.assertRaises(ValueError):
            fresh_work.publish(item,grant=grant,operation="old-grant")
        self.assertEqual(self.api(request),result)
        self.assertEqual(self.status(person)["member"],fresh)
        self.smtp.assert_not_called()

    def test_manager_requires_current_chart_transfer_and_fresh_owner_selection(self):
        lead=self.applicant("Lead")
        staff=self.applicant("Staff")
        self.assertEqual(self.chart(["Lead","Staff"],manager="Lead")["placed"],2)
        manager=self.status(lead)["member"]
        report=self.status(staff)["member"]
        offer=self.offer(manager)
        self.assertEqual(offer["reports"],1)
        request=self.request(offer)
        original=self.snapshot()
        self.api(request,expected=409)
        self.assertEqual(self.snapshot(),original)
        # A founder's signed arrival is not an owner portal session.
        with self.assertRaises(ValueError):
            agent_arrival.call(self.founder,"member_retire",request,self.send)
        self.assertEqual(self.status(lead)["state"],"placed")
        view=self.work.placements()
        plan=current(view["packet"])
        plan["Staff"]=dict(plan["Staff"],manager="founder")
        self.assertEqual(self.work.place(view,dict(placements=list(plan.values())),
                                         operation="transfer-before-retirement")["changed"],1)
        self.api(request,expected=409)
        fresh=self.offer(manager)
        self.assertEqual(fresh["reports"],0)
        self.assertNotEqual(fresh["placement"],offer["placement"])
        self.assertEqual(self.api(self.request(fresh))["state"],"retired")
        self.assertEqual(self.status(lead)["state"],"left")
        self.assertEqual(self.status(staff)["member"],report)
        with self.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")},
                             {"coordinator",report})
            self.assertEqual(org_store.member(db,report)["parent_id"],"coordinator")
        self.smtp.assert_not_called()
