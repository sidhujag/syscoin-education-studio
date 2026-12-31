"""A signed owner recall needs the current actor grant, not a full Board roster."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_chat, org_arrival_mail as mail, org_shared_work, org_agent_history as history, org_arrival_context as context, organization, org_store as store, sdk
from tests import test_agent_chat as chat
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads, is_pure_read, plan_blocks


class ExactRecallScope(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,chat.Channels())
        self.actor=self.f.ids["Bob"]

    def owner(self,actor,text,**fields):
        f=self.f
        f.team.now+=1
        with f.team.db() as db:
            version=store.settings(db)["version"]
        return organization.act(f.team.service.swarm,dict(action="message",member_id=actor,
            body=text,version=version,request_id=sdk.request_id(),**fields),now=f.team.now)["event_id"]

    def test_signed_owner_recall_scope_does_not_read_unrelated_current_roster(self):
        f=self.f
        room=f.create()
        f.join(room,f.ada,f.bob);f.join(room,f.ada,f.cam,"cam");f.join(room,f.ada,f.lead,"lead")
        third_group=f.lead.chat.post(f.lead.chat.get(room),"Different active group author.",
            operation="exact-name-unrequested-group")["event_id"]
        retired_group=f.cam.chat.post(f.cam.chat.get(room),"Historic group report.",
            operation="exact-name-retired-group")["event_id"]
        latest_group=f.ada.chat.post(f.ada.chat.get(room),"Current group report.",
            operation="exact-name-current-group")["event_id"]
        retired_pair=f.cam.post(self.actor,"Private former peer.",
            operation="exact-name-retired-pair")["result"]["event"]
        peer=f.ada.post(self.actor,"Current private peer.",
            operation="exact-name-peer")["result"]["event"]
        own=f.bob.post(f.ids["Ada"],"My current private report.",
            operation="exact-name-own")["result"]["event"]
        hidden=self.owner(f.ids["Dan"],"Unrelated private owner direction.")
        with f.team.db() as db:
            gap=db.execute("SELECT nextval(pg_get_serial_sequence('org_events','id'))").fetchone()[0]
        earlier=self.owner(self.actor,"Earlier private owner context.")
        owner=self.owner(self.actor,"Current owner question?",reply_to=earlier)
        ids=[owner,hidden,retired_group,peer,gap,latest_group,retired_pair,own]
        private_scope=context._private_scope
        def broad(db,now,who,applicant,msg,**_):
            return private_scope(db,now,who,applicant,msg,actor_only=False)
        question=mail._question
        def with_offer(db,now,who,applicant,ctl,event,data,**kwargs):
            kwargs["source_only"]=False
            return question(db,now,who,applicant,ctl,event,data,**kwargs)
        def anchors(keys):
            with store.database(f.team.path) as db:
                return history.anchors(db,f.team.now,self.actor,owner,keys)
        def signed(keys):
            return f.bob.event_stamps(keys)
        def observed(read):
            with measure_reads() as work:
                value=read()
            plans=[p for q,p in zip((q for q in work.statements if is_pure_read(q)),work.plans)
                if "a.id AS arrival_id" in q and "FROM org_members m LEFT JOIN LATERAL" in q]
            return value,sum(p["Actual Rows"] for p in plans),sum(plan_blocks(p) for p in plans),work.blocks,len(work.statements),len(plans)

        for retired in (False,True):
            if retired:
                with f.team.db() as db:
                    store.retire(db,f.team.now,store.member(db,f.ids["Cam"]),"Retired.",False,owner=True)
            with patch.object(context,"_private_scope",side_effect=broad):
                expected=signed(ids),anchors(ids)
            self.assertEqual((signed(ids[::-1]),anchors(ids)),expected)
            self.assertEqual(anchors(ids[::-1]),expected[1][::-1])
            self.assertNotIn(hidden,expected[0]);self.assertNotIn(gap,expected[0])
            self.assertIn(retired_group,expected[0])
            self.assertEqual(retired_pair in expected[0],not retired)
            named={item["id"]:item["name"] for item in expected[1]}
            self.assertEqual(named[retired_group],"Cam")
            self.assertEqual(named[peer],"Ada");self.assertEqual(named[owner],"Owner")
            self.assertEqual(named[own],"Bob")
            anchored=next(item for item in expected[1] if item["id"]==owner)
            self.assertIn(earlier,{item["id"] for item in anchored.get("earlier",[])})
            # Anchored context is only this typed owner/actor conversation.
            # A current group author outside the requested endpoints may be
            # explicitly retrieved, but never joins this earlier private DM.
            with patch.object(context,"_private_scope",side_effect=broad):
                owner_only=anchors([owner])
                explicit_group=anchors([owner,third_group])
                former_only=anchors([retired_group])
            self.assertEqual(anchors([owner]),owner_only)
            self.assertEqual(anchors([owner,third_group]),explicit_group)
            self.assertEqual(anchors([retired_group]),former_only)
            self.assertEqual([item["name"] for item in explicit_group],["Owner","Quinn"])
            self.assertEqual(former_only[0]["name"],"Cam")
            self.assertTrue(owner_only[0]["earlier"])
            self.assertTrue(all(item["thread"]=="dm:"+self.actor and item["sender"] in ("owner",self.actor)
                                for item in owner_only[0]["earlier"]))
            self.assertNotIn("Different active group author.",str(owner_only))
            self.assertNotIn(third_group,{item["id"] for item in owner_only[0]["earlier"]})
        with self.assertRaises(ValueError):
            signed([owner,owner])
        with self.assertRaises(ValueError):
            anchors([owner,owner])
        source=next(item["source"] for item in f.bob.inbox()["result"]["messages"] if item["id"]==owner)
        def recalled(keys):
            return agent_arrival.call(f.bob,"poll",dict(event=owner,source=source,recall=keys),
                                      f.team.exchange)["result"]
        with patch.object(context,"_private_scope",side_effect=broad):
            expected=signed(ids),recalled(ids)
        self.assertEqual((signed(ids),recalled(ids)),expected)
        self.assertEqual(recalled(ids[::-1])["items"],expected[1]["items"][::-1])
        count=0
        samples=[]
        for size in (10,100,1000):
            with f.team.db() as db:
                active=db.execute("SELECT count(*) FROM org_members WHERE active=1").fetchone()[0]
                add=max(0,size-active)
                db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at)
                    VALUES(%s,'coordinator','studio','staff',%s,'Fixture reviewer','Global','','',1,%s)""",
                    [(f"history-name-{count+i}",f"Unrelated name {count+i}",f.team.now) for i in range(add)])
                count+=add
                db.execute("ANALYZE org_members,org_reading,org_events")
                active=db.execute("""SELECT count(*) FROM org_members m WHERE active=1
                    AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""").fetchone()[0]
            for label,read,want in (("signed anchored sources",lambda:recalled(ids),expected[1]),):
                with patch.object(mail,"_question",side_effect=with_offer):
                    with patch.object(context,"_private_scope",side_effect=broad):
                        read();old=observed(read)
                    read();middle=observed(read)
                read();new=observed(read)
                self.assertEqual(old[0],want);self.assertEqual(middle[0],want);self.assertEqual(new[0],want)
                self.assertEqual((old[5],middle[5],new[5]),(2,1,0))
                self.assertEqual((old[1],middle[1],new[1]),(active*2,active,0))
                samples.append((size,label,old[1:],middle[1:],new[1:]))
        print("EXACT_RECALL_SCOPE_WORK",samples,flush=True)
        # At large current roster size, removing the second exact actor-only
        # verification's unrelated projection must reduce actual page work.
        _,_,old,middle,new=samples[-1]
        self.assertLess(new[2],middle[2],(old,middle,new))
        self.assertLess(middle[2],old[2],(old,middle,new))
        # Broad native history is still allowed to resolve person names.
        self.assertIn(peer,[item["id"] for item in f.bob.history(person="Ada")["items"]])
        # A changed current ancestor invalidates the original owner source;
        # it never extends the actor's grant to the prior reporting path.
        with f.team.db() as db:
            db.execute("UPDATE org_members SET role=%s WHERE id=%s",("Current build coordinator",f.ids["Ada"]))
        with patch.object(context,"_private_scope",side_effect=broad):
            self.assertRaises(ValueError,recalled,ids)
        self.assertRaises(ValueError,recalled,ids)
        fresh=next(item["source"] for item in f.bob.inbox()["result"]["messages"] if item["id"]==owner)
        self.assertNotEqual(fresh,source)
        source=fresh
        with patch.object(context,"_private_scope",side_effect=broad):
            prior=recalled(ids)
        self.assertEqual(recalled(ids),prior)
        # Reader status and retirement are not valid current scope.
        with f.team.db() as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(self.actor,))
        with patch.object(context,"_private_scope",side_effect=broad):
            self.assertRaises(ValueError,recalled,ids)
        self.assertRaises(ValueError,recalled,ids)
        with f.team.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(self.actor,))
            store.retire(db,f.team.now,store.member(db,self.actor),"Retired.",False,owner=True)
        with patch.object(context,"_private_scope",side_effect=broad):
            self.assertRaises(ValueError,recalled,ids)
        self.assertRaises(ValueError,recalled,ids)

    def test_source_only_owner_recall_leaves_current_card_offer_and_delivery_exact(self):
        f=self.f
        prior=self.owner(self.actor,"Earlier owner card context.")
        owner=self.owner(self.actor,"Show the current status?",reply_to=prior)
        msg=next(item for item in f.bob.inbox()["result"]["messages"] if item["id"]==owner)
        self.assertIn("reply_card",msg)
        data=dict(event=owner,source=msg["source"])
        with store.database(f.team.path) as db:
            who=store.member(db,self.actor)
            applicant=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(self.actor,)).fetchone()
            ctl=org_shared_work.access(db)
            full=mail._question(db,f.team.now,who,applicant,ctl,owner,data)
            thin=mail._question(db,f.team.now,who,applicant,ctl,owner,data,source_only=True)
            self.assertIn("reply_card",full)
            self.assertEqual(full["source"],msg["source"])
            self.assertEqual(thin,{k:v for k,v in full.items() if k!="reply_card"})
        ids=[prior,owner]
        def recalled():
            return agent_arrival.call(f.bob,"poll",dict(data,recall=ids),f.team.exchange)["result"]
        question=mail._question
        def with_offer(*args,**kwargs):
            kwargs["source_only"]=False
            return question(*args,**kwargs)
        with patch.object(mail,"_question",side_effect=with_offer):
            expected=recalled()
        with patch.object(mail,"_card_audience",side_effect=AssertionError("A recall read has no card offer")):
            actual=recalled()
        self.assertEqual(actual,expected)
        self.assertEqual(next(item for item in f.bob.inbox()["result"]["messages"] if item["id"]==owner),msg)
        card=dict(title="Private status",text="Current synthetic status.",data={"ready":True})
        payload=dict(data,body=agent_chat.INTERACTIVE_BODY,attachment=card,reply_card=msg["reply_card"],
                     recall=ids,recall_check=actual["check"])
        def deliver(fields,client=f.bob):
            return agent_arrival.call(client,"deliver",fields,f.team.exchange)["result"]
        for invalid in (dict(payload,reply_card="0"*64),dict(payload,recall_check="0"*64)):
            self.assertRaises(ValueError,deliver,invalid)
        self.assertRaises(ValueError,deliver,payload,f.ada)
        with patch.object(mail,"_card_audience",wraps=mail._card_audience) as offered:
            result=deliver(payload)
        self.assertTrue(offered.called)
        self.assertEqual(deliver(payload),result)
        self.assertEqual(result["observation"]["card_content"],card)
        with f.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards WHERE event=%s",(result["event"],)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",(result["event"],)).fetchone()[0],1)
        self.assertRaises(ValueError,f.ada.chat.card,result["event"])

