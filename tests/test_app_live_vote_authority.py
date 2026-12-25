"""Disposable completed-poll fixture: exact ordinary viewer vote lifecycle."""
import os
from unittest import TestCase, skipUnless
from studio import org_app_results, org_store as store
from studio.agent_store import digest, encode
from tests import test_studio_apps as fixture

class Local(TestCase):
    postgres=False
    def setUp(self):
        f=self.f=fixture.Apps()
        self.addCleanup(f.doCleanups);f.setUp()
        if self.postgres:f.p._large_chart_backend()
        self.f.transport.side_effect=AssertionError("No provider invocation")
        self.f.discovery.side_effect=AssertionError("No provider enumeration")
        self.target=self.enable("owner")
        self.enable("guest")
        self.enable("signed")
        # The provider receipt is a deliberately synthetic already-completed
        # local result. No provider call, tool discovery or real message occurs.
        request=self.source="synthetic_poll_result_01"
        with f.p.db() as db:
            org_app_results._install(db)
            hub=f.service.apps.read()
            owner=hub.access(db,f.p.now,"owner","resources")
            db.execute("""INSERT INTO org_app_results(actor,request,checksum,app,revision,binding,tool,version,state,summary,data,updated)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("owner",request,digest(["synthetic completed poll"]),owner.install.profile["id"],
                 owner.install.profile["revision"],owner.binding,fixture.TOOL["name"],fixture.TOOL["version"],
                 "succeeded","Choose a local review sample.",encode({"options":["First sample","Second sample"]}),f.p.now))
        fields=dict(app=self.target["id"],revision=self.target["revision"],source=request,destination=f.dest)
        preview=f.api(dict(action="preview",**fields))
        self.card=f.api(dict(action="share",mode="live",stamp=preview["stamp"],request_id=preview["post_id"],**fields))["item"]
        self.assertEqual(self.card["choices"],["First sample","Second sample"])

    def profile(self,actor):
        result=self.f.client.catalog() if actor=="signed" else self.f.api(dict(action="catalog"),actor)
        item,=result["items"];return item

    def preferences(self,actor,**changes):
        item=self.profile(actor)
        if actor=="signed":
            return self.f.client.preferences(item,**changes)
        witness={"preference_stamp":item["preference_stamp"]} if "preference_stamp" in item else {}
        return self.f.api(dict(action="preferences",app=item["id"],revision=item["revision"],**changes,**witness),actor)["item"]

    def enable(self,actor,enabled=True):
        return self.preferences(actor,enabled=enabled)

    def read(self,actor):
        fields=dict(destination=self.f.dest)
        result=self.f.client.shared(self.f.dest) if actor=="signed" else self.f.api(dict(action="shared",**fields),actor)
        card,=result["items"];return card

    def vote(self,actor,card,choice,operation):
        if actor=="signed":return self.f.client.vote(card,choice,request_id=operation)
        return self.f.api(dict(action="vote",event=card["event"],stamp=card["stamp"],choice=choice,request_id=operation),actor)["item"]

    def counts(self):
        with store.database(self.f.p.path) as db:
            return (db.execute("SELECT count(*) FROM org_app_posts").fetchone()[0],
                    db.execute("SELECT count(*) FROM org_app_votes").fetchone()[0],
                    tuple(db.execute("SELECT seq,updated FROM org_app_cards WHERE event=?",(self.card["event"],)).fetchone()))

    def test_current_vote_receipt_retraction_other_voter_and_rollback(self):
        a=self.read("guest");b=self.read("signed")
        # Other voter's independent choice must not invalidate the prior
        # reviewed choice for the current same viewer.
        signed=self.vote("signed",b,0,"signed_choice_001")
        self.assertEqual(a["stamp"],self.read("guest")["stamp"])
        guest=self.vote("guest",a,1,"guest_choice_001")
        self.assertEqual(guest["counts"],[1,1])
        before=self.counts()
        from unittest.mock import patch
        from studio import org_app_chat
        original=org_app_chat._View.exact
        observations=[]
        def interrupted(view,event):
            card=original(view,event);observations.append(card)
            if len(observations)==2:
                self.assertIsNone(card["choice"])
                raise RuntimeError("Synthetic late vote projection interruption")
            return card
        with patch.object(org_app_chat._View,"exact",interrupted):
            with self.assertRaises(RuntimeError):
                self.vote("guest",guest,None,"rollback_choice_001")
        self.assertEqual(before,self.counts());self.assertEqual(self.read("guest"),guest)
        withdrawn=self.vote("guest",guest,None,"rollback_choice_001")
        self.assertIsNone(withdrawn["choice"]);self.assertEqual(withdrawn["counts"],[1,0])
        self.assertEqual(self.vote("guest",guest,None,"rollback_choice_001"),withdrawn)
        self.assertRaises(ValueError,self.vote,"guest",guest,0,"stale_own_choice")
        self.assertEqual(self.read("signed"),dict(signed,counts=[1,0]))
        self.f.transport.assert_not_called();self.f.discovery.assert_not_called()

    def test_delayed_live_vote_after_viewer_off_on_and_same_mask_reissue(self):
        # Prepare the original choice in one viewer. Another viewer's vote
        # stays current; temporarily removing app access must hide the choices.
        old=self.read("guest")
        auth=self.profile("guest")
        other=self.vote("signed",self.read("signed"),0,"other_choice_001")
        self.assertFalse(self.enable("guest",False)["enabled"])
        plain=self.read("guest");self.assertNotIn("choices",plain)
        before=self.counts()
        self.assertRaises(ValueError,self.vote,"guest",old,1,"disabled_old_001")
        self.assertEqual(before,self.counts())
        self.assertTrue(self.enable("guest")["enabled"])
        after_cycle=self.read("guest")
        self.assertNotEqual(after_cycle["stamp"],old["stamp"])
        self.assertRaises(ValueError,self.vote,"guest",old,1,"stale_before_reissue")
        self.assertEqual(before,self.counts())
        self.assertEqual(self.read("signed")["stamp"],other["stamp"])
        # Also change only the ordinary existing per-viewer grant revision,
        # not the tool mask or shared installation identity.
        self.f.entry["access"][self.f.room.actor]=dict(self.f.entry["access"][self.f.room.actor],revision="review-reissued")
        self.f.install()
        now=self.profile("guest")
        self.assertEqual(auth["permissions"],now["permissions"])
        self.assertEqual(auth["revision"],now["revision"])
        self.assertFalse(now["enabled"])
        self.assertNotIn("choices",self.read("guest"))
        self.assertTrue(self.enable("guest")["enabled"])
        updated=self.read("guest")
        self.assertEqual(updated["choices"],old["choices"])
        self.assertEqual(updated["counts"],[1,0])
        self.assertNotEqual(updated["stamp"],old["stamp"])
        self.assertNotEqual(updated["stamp"],after_cycle["stamp"])
        self.assertEqual(self.read("signed")["stamp"],other["stamp"])
        self.assertRaises(ValueError,self.vote,"guest",old,1,"old_review_vote_001")
        self.assertEqual(before,self.counts())
        self.assertRaises(ValueError,self.vote,"guest",after_cycle,1,"old_reissued_vote_001")
        self.assertEqual(before,self.counts())
        # Following/pinning do not alter current authority or the reviewed vote.
        self.preferences("guest",pinned=True,subscribed=True)
        self.assertEqual(updated["stamp"],self.read("guest")["stamp"])
        fresh=self.vote("guest",updated,1,"fresh_current_vote_001")
        self.assertEqual(fresh["counts"],[1,1])
        self.assertEqual(self.read("signed")["counts"],[1,1])
        committed=self.counts()
        # An already-accepted exact acknowledgement remains a read of current
        # state, never a new vote even after its review becomes stale.
        self.enable("guest",False)
        plain=self.vote("guest",updated,1,"fresh_current_vote_001")
        self.assertNotIn("choices",plain)
        self.enable("guest")
        recovered=self.vote("guest",updated,1,"fresh_current_vote_001")
        self.assertEqual(recovered["counts"],[1,1])
        self.assertEqual(recovered["choice"],1)
        self.assertNotEqual(recovered["stamp"],fresh["stamp"])
        self.assertEqual(committed,self.counts())

    def test_snapshot_and_disabled_summary_projection_are_unchanged(self):
        f=self.f
        fields=dict(app=self.target["id"],revision=self.target["revision"],source=self.source,destination=f.dest)
        preview=f.api(dict(action="preview",**fields))
        snapshot=f.api(dict(action="share",mode="snapshot",stamp=preview["stamp"],
                           request_id="synthetic_snapshot_01",**fields))["item"]

        def views():
            return {c["event"]:c for c in f.api(dict(action="shared",destination=f.dest),"guest")["items"]}

        def parity():
            with store.database(f.p.path) as db:
                hub=f.service.apps.read()
                for actor in ("owner",f.room.actor,f.client.member):
                    old=hub.viewer(db,f.p.now,actor,"resources",tool=fixture.TOOL["name"])
                    current=hub.access(db,f.p.now,actor,"resources")
                    self.assertEqual(old["revision"],current.install.profile["revision"])
                    self.assertEqual(old["enabled"],current.enabled)
                    self.assertEqual(old["permissions"]["invoke"],current.permits("invoke",fixture.TOOL["name"]))
                    self.assertEqual(old["permissions"]["present"],current.permits("present",fixture.TOOL["name"]))

        parity()
        old=views()
        self.enable("guest",False)
        disabled=views()
        self.assertNotIn("choices",disabled[self.card["event"]])
        self.assertNotIn("data",disabled[snapshot["event"]])
        f.entry["access"][f.room.actor]=dict(f.entry["access"][f.room.actor],revision="summary-review-next")
        f.install()
        self.assertEqual(disabled,views())
        parity()
        self.enable("guest")
        current=views()
        self.assertEqual(current[snapshot["event"]],old[snapshot["event"]])
        prior=old[self.card["event"]]
        live=current[self.card["event"]]
        self.assertNotEqual(live["stamp"],prior["stamp"])
        self.assertEqual(dict(live,stamp=prior["stamp"]),prior)
        self.f.transport.assert_not_called()
        self.f.discovery.assert_not_called()

    def test_left_and_rejoined_viewer_cannot_replay_old_committed_vote(self):
        room=self.f.room
        other=room.create("Another local room")
        self.assertEqual(room.add(other,1),room.actor)
        old=self.read("guest")
        accepted=self.vote("guest",old,1,"guest_before_leave_01")
        self.assertEqual(accepted["counts"],[0,1])
        self.assertEqual(self.read("owner")["counts"],[0,1])
        room.change(room.room,2,action="remove",id=room.actor)
        self.assertRaises((ValueError,PermissionError),self.f.api,
                          dict(action="shared",destination=self.f.dest),"guest")
        self.assertEqual(self.read("owner")["counts"],[0,0])
        before=self.counts()
        self.assertRaises((ValueError,PermissionError),self.vote,"guest",old,1,"guest_before_leave_01")
        self.assertEqual(room.add(room.room,3),room.actor)
        self.assertFalse(self.f.api(dict(action="shared",destination=self.f.dest),"guest")["items"])
        self.assertRaises((ValueError,PermissionError),self.vote,"guest",old,1,"guest_before_leave_01")
        self.assertEqual(self.read("owner")["counts"],[0,0])
        self.assertEqual(self.counts(),before)
        self.f.transport.assert_not_called()
        self.f.discovery.assert_not_called()

@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class Postgres(Local):
    postgres=True
