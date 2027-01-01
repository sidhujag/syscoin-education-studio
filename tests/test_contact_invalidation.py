"""Exact old/new directory invalidation parity on disposable signed fixture."""
import time
from unittest.mock import patch
from unittest import TestCase
from tests import test_agent_chat
from tests.borrowed_fixture import setup_fixture
from studio import org_updates, org_arrival_mail, org_peer_access, org_store as store
from studio.org_updates import _lineage
import json

def _former_contact_changes(db, changed, placed, arrivals):
    """Compare only current placed readers of the exact old/new signed directory."""
    from studio import org_arrival_mail as mail, org_coord_events, org_founder, cloud_assembly
    if not org_founder.independent(db):
        return
    roster,readers,siblings,head=mail._contact_roster(db)
    scope=org_peer_access.Scope(db,0,None,owner=True)
    grants={actor:scope.seat(actor).grant for actor in org_coord_events.placements(db,roster,scope,capture=True)}
    old={key:row for key,row in roster.items() if key not in changed}
    seen=set()
    for actor,prior in db.execute("""SELECT ref,prior FROM pg_temp.studio_changes
            WHERE source='members' ORDER BY seq"""):
        if actor in seen:
            continue
        seen.add(actor)
        if prior:
            parent,active,name,role,rank,sector=json.loads(prior)
            if active:
                old[actor]=dict(id=actor,parent_id=parent,name=name,role=role,rank=rank,sector=sector)
    old_head=next((key for key,row in old.items() if row["rank"]=="coordinator"),None)
    if old_head is None:
        return
    old_siblings=set(siblings)
    old_grants={key:grant for key,grant in grants.items() if key in old}
    # Restore the original placement of a retiring member from its exact
    # watched arrival transition. A new placement cannot enter the old view.
    team=cloud_assembly.current(db)
    seen=set()
    for key,prior in db.execute("""SELECT ref,prior FROM pg_temp.studio_changes
            WHERE source='arrivals' ORDER BY seq"""):
        if key in seen:
            continue
        seen.add(key)
        row=arrivals.get(key)
        if row and row["member"] not in old:
            old_siblings.discard(row["member"])
        if prior:
            member,state,sponsor,batch,identity=json.loads(prior)
            if member in old and state=="placed" and not sponsor and identity and team and batch==team["batch"]:
                old_siblings.add(member)
                if member not in readers:
                    old_grants.setdefault(member,"prior placement")
    # Actual seat pins change through the same ancestry already checked by
    # reporting invalidation. Use a distinct old marker only for affected
    # contacts; unchanged descriptors retain their exact current pin.
    old_parent={key:row["parent_id"] for key,row in old.items()}
    parent={key:row["parent_id"] for key,row in roster.items()}
    for key in old_grants:
        if _lineage(old_parent,key)&changed or _lineage(parent,key)&changed:
            old_grants[key]="prior placement"
    old_snapshot=(old,readers,old_siblings,old_head)
    current=(roster,readers,siblings,head)
    for actor in placed.keys() & grants.keys() & old_grants.keys():
        old_items=mail._eligible_contacts(mail._contact_view(old_snapshot,actor),old_grants,actor)
        new_items=mail._eligible_contacts(mail._contact_view(current,actor),grants,actor)
        if old_items!=new_items:
            yield actor


class ContactParity(TestCase):
    def setUp(self):
        self.case=setup_fixture(self,test_agent_chat.Channels())

    def compare(self, operation):
        current=org_updates._contact_changes
        observed=[]
        errors=[]
        def matched(*args,**kwargs):
            try:
                old=set(_former_contact_changes(*args,**kwargs))
                actual=set(current(*args,**kwargs))
                observed.append(actual)
                self.assertEqual(actual,old)
                yield from actual
            except Exception as exc:
                import traceback
                errors.append(traceback.format_exc())
                raise
        with patch.object(org_updates,"_contact_changes",side_effect=matched):
            operation()
        self.assertFalse(errors,errors)
        self.assertTrue(observed)
        return observed

    def test_roster_descriptor_and_topology_parity(self):
        target=self.case.ids["Bob"]
        def update(sql,args):
            def change():
                with self.case.team.db() as db:
                    db.execute(sql,args)
            return self.compare(change)
        changes=update("UPDATE org_members SET name=%s WHERE id=%s",("Bob renamed",target))
        self.assertIn(self.case.ids["Ada"],changes[-1])
        self.assertNotIn(target,changes[-1])
        update("UPDATE org_members SET role=%s WHERE id=%s",("New role",target))
        # A real final correction in one transaction retains the earlier
        # exact journal's original descriptor/seat semantics.
        def corrected():
            with self.case.team.db() as db:
                db.execute("UPDATE org_members SET name=%s WHERE id=%s",("Intermediate",target))
                db.execute("UPDATE org_members SET name=%s WHERE id=%s",("Bob renamed",target))
        self.compare(corrected)
        update("UPDATE org_members SET rank=%s WHERE id=%s",("manager",target))
        update("UPDATE org_members SET rank=%s WHERE id=%s",("staff",target))
        update("UPDATE org_members SET sector=%s WHERE id=%s",("community",target))
        update("UPDATE org_members SET sector=%s WHERE id=%s",("engineering",target))
        def retire():
            with self.case.team.db() as db:
                store.retire(db,self.case.team.now,store.member(db,target),"Retired.",False,owner=True)
        self.compare(retire)

    def test_roster_signed_relationship_parity(self):
        self.compare(self.case.test_current_sibling_contacts_can_coordinate_without_manager_relay)

    def test_roster_signed_membership_parity(self):
        self.compare(self.case.test_colleague_block_follows_signer_not_old_seat_or_display_name)

    def test_roster_signed_retired_corrections_parity(self):
        self.compare(self.case.test_retained_byline_is_not_a_contact_or_a_new_reply_target)

    def test_roster_exact_scale(self):
        previous=0
        for n in (64,128,256,512):
            self.case._group_history_add_roster(previous+1,n)
            previous=n
            lengths=[]
            original=org_arrival_mail._eligible_contacts
            def measured(*args,**kwargs):
                out=original(*args,**kwargs)
                lengths.append(len(out))
                return out
            start=time.monotonic()
            with patch.object(org_arrival_mail,"_eligible_contacts",measured):
                with self.case.team.db() as db:
                    db.execute("UPDATE org_members SET name=%s WHERE id='history-group-scale-1'",(f"Name after adding {n}",))
            elapsed=time.monotonic()-start
            print("added seats",n,"calls",len(lengths),"contact rows",sum(lengths),"elapsed",round(elapsed,3),flush=True)
            self.assertEqual(lengths,[])
            # Independently compare original/candidate exact reader sets on
            # a second committed rename outside the measured interval.
            def rename():
                with self.case.team.db() as db:
                    db.execute("UPDATE org_members SET name=%s WHERE id='history-group-scale-1'",(f"Related name {n}",))
            actors=self.compare(rename)[-1]
            self.assertNotIn("history-group-scale-1",actors)
            self.assertIn(self.case.ids["Ada"],actors)
            self.assertGreaterEqual(len(actors),n-1)
            print("ROSTER_EXACT_RECIPIENTS",n,len(actors),flush=True)

    def test_signed_topology_and_departure_do_not_project_every_directory(self):
        from hashlib import sha256
        from studio import org_arrivals, sdk
        from tests import test_peer_placement
        from tests.independent_fixtures import place
        f=self.case
        # Retained legal hierarchy: at most eight reports, same department
        # managers, and shallow reporting depth. Actual test actors sign all
        # admissions/placement/communication/leave at this roster size.
        with f.team.db() as db:
            for i in range(1,513):
                actor=f"topology-scale-{i}"
                parent=f.ids["lead"] if i==1 else f"topology-scale-{(i-2)//8+1}"
                db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at) VALUES(%s,%s,'studio',%s,%s,'Reviewer','Global','','',1,1)""",
                    (actor,parent,"manager" if i<=64 else "staff",f"Topology fixture {i}"))
                checksum=sha256(actor.encode()).hexdigest()
                db.execute("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires,identity,public_key)
                    VALUES(%s,'placed',%s,%s,'old',1,%s,%s)""",(f.team.batch,actor,actor,checksum[:32],checksum))
            db.execute("ANALYZE org_members,org_arrivals")
            self.assertFalse(db.execute("""SELECT parent_id FROM org_members WHERE active=1 AND parent_id IS NOT NULL
                GROUP BY parent_id HAVING count(*)>16""").fetchall())
            invitation=org_arrivals.invite(db,f.team.now,batch=f.team.batch)
        visitor=sdk.Client.create(f.team.root/"topology-visitor",f.team.exchange)
        visitor.join(invitation,dict(test_peer_placement.PROFILE,name="Topology Visitor"))

        def assignment(name,role,rank,operation,*,new=False):
            lead=f.lead.work
            offer=view=lead.placements()
            refs={}
            while True:
                refs.update({p["name"]:p["application"] for p in view["packet"]["applications"]
                             if p["name"] in (name,"Ada")})
                if {name,"Ada"}<=refs.keys():
                    break
                next_=view["chart"]["current"]["next"]
                self.assertIsNotNone(next_)
                view=lead.placement_page(view,current=next_)
            result=lead.place(offer,dict(partial=True,placements=[
                place(refs[name],refs["Ada"],"engineering",rank=rank,role=role)]),operation=operation)
            self.assertFalse(result.get("held"),result)
            self.assertEqual(result["placed" if new else "changed"],1)
        assignment("Topology Visitor","Visitor","staff","topology-enroll",new=True)
        visitor_state=visitor.status()
        self.assertEqual(visitor_state["state"],"placed")
        visitor_id=visitor_state["member"]

        def contact(client,actor):
            return next((c for c in client.chat.contacts(ids=[actor])["items"] if c["id"]==actor),None)
        def visible(actor):
            return {name:contact(client,actor) for name,client in f.clients.items() if f.ids[name]!=actor}

        def bounded(operation,max_calls):
            current=org_updates._contact_changes
            original=org_arrival_mail._eligible_contacts
            counts=[]
            def measured(*args,**kwargs):
                count=[]
                def projection(*a,**kw):
                    result=original(*a,**kw)
                    count.append(len(result))
                    return result
                with patch.object(org_arrival_mail,"_eligible_contacts",projection):
                    result=list(current(*args,**kwargs))
                counts.append(count)
                return result
            # compare() still invokes the complete former oracle on the same
            # native final transaction, outside the measured candidate.
            with patch.object(org_updates,"_contact_changes",measured):
                recipients=self.compare(operation)
            self.assertTrue(counts)
            self.assertTrue(all(len(c)<=max_calls for c in counts),[len(c) for c in counts])
            return recipients[-1]

        target=f.ids["Dan"]
        before=visible(target)
        moved=bounded(lambda:assignment("Dan","Topology role","manager","topology-move"),2)
        after=visible(target)
        self.assertTrue(all(c["manager"]==f.ids["Ada"] and c["rank"]=="manager" and
                            c["sector"]=="engineering" for c in after.values()))
        self.assertTrue(all(before[name]!=row for name,row in after.items()))
        self.assertTrue({f.ids[name] for name in after}<=moved)
        self.assertEqual(contact(f.dan,f.ids["Ada"])["relation"],"manager")
        renamed=bounded(lambda:assignment("Dan","Changed role","manager","topology-role"),0)
        self.assertNotIn(target,renamed)
        self.assertEqual(contact(f.bob,target)["role"],"Changed role")
        self.assertTrue(all(c is not None for c in visible(visitor_id).values()))
        departed=bounded(visitor.leave,0)
        self.assertEqual(visitor.status()["state"],"left")
        self.assertTrue(all(c is None for c in visible(visitor_id).values()))
        self.assertTrue(set(f.ids.values())<=departed)
