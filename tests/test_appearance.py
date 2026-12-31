"""Offline signed appearance revisions; no provider calls and synthetic solid pixel fixtures."""
import json
import os
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_arrival, agent_appearance, appearance_bytes as image, cloud_appearance
from studio import client_live, org_appearance, org_portraits, org_store
from tests.borrowed_fixture import setup_fixture
from tests.png_fixture import png
from tests import test_peer_placement


class MemoryAssets:
    def __init__(self):
        self.parts={}
        self.meta={}

    def reserve(self,key,size,digest,*,retain=None):
        if retain is not None:
            for stale in set(self.meta)-retain:
                self.discard(stale)
        self.meta.setdefault(key,(size,digest))
        assert self.meta[key]==(size,digest)

    def put(self,key,part,raw):
        self.parts.setdefault((key,part),raw)
        assert self.parts[key,part]==raw

    def part(self,key,part):
        return self.parts[key,part]

    def read(self,key):
        result=b"".join(self.parts[k] for k in sorted(self.parts) if k[0]==key)
        if len(result)!=self.meta[key][0]:
            raise ValueError("Incomplete")
        return result

    def discard(self,key):
        self.meta.pop(key,None)
        self.parts={k:v for k,v in self.parts.items() if k[0]!=key}


def _seed_reviewed_queue(db, team):
    """Synthetic reviewed scale rows in eight valid, distinct reporting branches."""
    db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
        personality,interests,created_at)
        SELECT 'queue-fixture-'||i,'coordinator','queue-fixture-'||i,'manager',
            'Queue fixture manager '||i,'Review manager','Global','','',%s
        FROM generate_series(1,8) i""",(team.now,))
    db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
        personality,interests,created_at)
        SELECT 'queue-fixture-'||i||'-'||j,'queue-fixture-'||i,'queue-fixture-'||i,'staff',
            'Queue fixture staff '||i||'-'||j,'Review staff','Global','','',%s
        FROM generate_series(1,8) i CROSS JOIN generate_series(1,15) j""",(team.now,))
    db.execute("""INSERT INTO org_arrivals(batch,identity,public_key,name,role,region,state,
        member,submitted,placed,reference,invite_hash,expires)
        SELECT %s,md5('identity:'||id),encode(sha256(convert_to('public:'||id,'UTF8')),'hex'),
            name,role,region,'placed',id,%s,%s,md5('reference:'||id),
            encode(sha256(convert_to('invite:'||id,'UTF8')),'hex'),%s
        FROM org_members WHERE starts_with(id,'queue-fixture-') ORDER BY ordinal""",
        (team.batch,team.now,team.now,team.now+org_store.DAY))
    return {r[0] for r in db.execute("""INSERT INTO org_arrival_appearance(applicant,revision,proposer,
        asset,sha256,size,rights,media,state)
        SELECT a.id,1,a.id,encode(sha256(convert_to('asset:'||member,'UTF8')),'hex'),
            encode(sha256(convert_to('image:'||member,'UTF8')),'hex'),1,'synthetic','{}','active'
        FROM org_arrivals a WHERE a.batch=%s AND starts_with(a.member,'queue-fixture-')
        RETURNING applicant""",(team.batch,))}


class Appearance(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"STUDIO_CANONICAL_APPEARANCE":"1","STUDIO_SHARED_VOICE":"1",
                                                 "STUDIO_LIVE_OPERATOR":"","STUDIO_APPEARANCE_MEDIA":""}))
        self.assets=MemoryAssets()
        self.enterContext(patch.object(cloud_appearance,"Assets",return_value=self.assets))
        self.team=team=test_peer_placement.Placement()
        setup_fixture(self,team)
        team.service.pool=object()
        self.staff=team.submit("Uma")
        self.client=agent_appearance.Client(self.staff,team.exchange)
        self.aster=agent_appearance.Client(team.agent,team.exchange)
        self.application=agent_arrival.call(self.staff,"status",{},team.exchange)["id"]
        self.first=png((10,20,30))
        self.second=png((20,30,40))

    def place(self):
        self.team.call(self.team.decision())
        return agent_arrival.call(self.staff,"status",{},self.team.exchange)["member"]

    def approve(self, candidate):
        self.assertEqual(self.aster.read(candidate,application=self.application),self.assets.read(candidate["asset"]))
        return self.aster.review(candidate,application=self.application,decision="accept")

    def declare(self,*,policy=None,inventory=()):
        previous=self.client._call("render-policy")["revision"]
        return self.client._call("render-policy",previous=previous,policy=policy,inventory=list(inventory))

    def worker_ready(self,candidate,media):
        # Test the signed server boundary independently of a local provider.
        return self.client._call("ready",revision=candidate["revision"],media_id=client_live.media_id(media))

    def worker_voice(self):
        self.assertTrue(agent_arrival.voice(self.staff,self.team.exchange,enabled=True,worker=True)["enabled"])

    def test_queue_skips_ineligible_candidate_and_reaches_next(self):
        from studio import org_arrivals
        from tests.native_pg_metrics import index_exists
        team=self.team
        member=self.place()
        first=self.client.propose(self.first,rights="synthetic",previous=0)
        other=team.submit("Next candidate")
        other_client=agent_appearance.Client(other,team.exchange)
        other_id=agent_arrival.call(other,"status",{},team.exchange)["id"]
        second=other_client.propose(self.second,rights="synthetic",previous=0)

        def candidates():
            return {row["application"]:row for row in self.aster.opportunities()}
        def selected():
            live=agent_appearance.offer(self.aster,set())
            self.assertIsNotNone(live)
            return json.loads(live[1])["application"]
        def hidden():
            self.assertNotIn(self.application,candidates())
            self.assertEqual(self.aster.status(self.application),
                             dict(candidate=None,canonical=None,anchor=None,retired=True))
            self.assertRaises(PermissionError,self.aster.read,first,application=self.application)
            self.assertEqual(selected(),other_id)
            self.assertEqual(self.aster.read(second,application=other_id),self.second)

        self.assertEqual(selected(),self.application)
        original=candidates()
        with team.db() as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(candidates(),original)
        self.assertEqual(selected(),self.application)
        with org_store.database(team.path) as db:
            self.assertFalse(index_exists(db,"org_active_role"))
        # Preserve the same ambiguity boundary as signed status and reads.
        with team.db() as db:
            org_arrivals.invite(db,team.now,batch=team.batch)
            duplicate=db.execute("SELECT max(id) FROM org_arrivals").fetchone()[0]
            db.execute("UPDATE org_arrivals SET member=%s,state='placed',identity='ambiguous' WHERE id=%s",
                       (member,duplicate))
        hidden()
        self.assertNotIn(duplicate,candidates())
        with team.db() as db:
            db.execute("UPDATE org_arrivals SET state='left' WHERE id=%s",(duplicate,))
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(member,))
        hidden()
        with team.db() as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s",(member,))
        self.assertEqual(selected(),self.application)
        self.assertEqual(self.aster.read(first,application=self.application),self.first)
        # An ordinary departure removes the old candidate even when its
        # reviewed bytes remain. The same signer has a distinct new stay.
        agent_arrival.call(self.staff,"leave",{},team.exchange)
        self.assertNotIn(self.application,candidates())
        self.assertEqual(selected(),other_id)
        with team.db() as db:
            invitation=org_arrivals.invite(db,team.now,batch=team.batch)
        joined=agent_arrival.join(self.staff,invitation,dict(test_peer_placement.PROFILE,name="Uma"),team.exchange)
        self.assertEqual(joined["state"],"submitted")
        new_id=joined["id"]
        self.assertNotEqual(new_id,self.application)
        self.assertNotIn(self.application,candidates())
        renewed=self.client.propose(self.first,rights="synthetic",previous=0)
        self.assertEqual(candidates()[new_id]["candidate"]["sha256"],first["sha256"])
        self.assertEqual(self.aster.read(renewed,application=new_id),self.first)
        self.assertRaises(PermissionError,self.aster.read,first,application=self.application)

    def test_queue_reads_canonical_only_for_returned_candidates(self):
        from collections import Counter
        team=self.team
        people=[self.staff]+[team.submit(f"Reviewed candidate {i}") for i in range(11)]
        from tests.independent_fixtures import place
        def chart(packet):
            ids=[row["application"] for row in packet["applications"]]
            return dict(placements=[
                place(ids[0],sector="engineering",rank="manager",role="Engineering lead"),
                place(ids[1],sector="community",rank="manager",role="Community lead"),
                *[place(i,ids[0],sector="engineering") for i in ids[2:7]],
                *[place(i,ids[1],sector="community") for i in ids[7:]]])
        self.assertEqual(team.call(team.decision("queue-chart",policy=chart))["placed"],12)
        terminal=[]
        for i,person in enumerate(people):
            application=agent_arrival.call(person,"status",{},team.exchange)["id"]
            client=agent_appearance.Client(person,team.exchange)
            candidate=client.propose(png((40+i,60,80)),rights="synthetic",previous=0)
            self.assertEqual(self.aster.review(candidate,application=application,decision="accept")["state"],"active")
            terminal.append(application)
        # The last reviewed member asks for a revision; its older active
        # appearance remains canonical and still supplies performance metadata.
        revised=terminal.pop()
        original=client.status()["canonical"]
        proposed=client.propose(png((100,110,120)),rights="synthetic",previous=original["revision"])
        self.aster.review(proposed,application=revised,decision="revise",note="Synthetic review.")
        # Scale the already-reviewed population without dispatching or reading
        # images. The ordinary signed seats above still exercise real activation.
        with team.db() as db:
            reviewed=_seed_reviewed_queue(db,team)
        self.assertEqual(len(reviewed),128)
        # Additional current submitted applicants span two legitimate pages.
        pending=[agent_arrival.call(team.submit(f"Waiting candidate {i}"),"status",{},team.exchange)["id"] for i in range(14)]
        found=[]
        after=0
        for number in range(2):
            with patch.object(org_appearance,"_current",wraps=org_appearance._current) as current, \
                    patch.object(org_appearance.rendering,"_reserved_media",
                                 wraps=org_appearance.rendering._reserved_media) as media, \
                    patch.object(self.assets,"read",side_effect=AssertionError("Queue must not read image bytes.")):
                page=self.aster.candidates(after=after)
            rows=page["candidates"]
            found.extend(rows)
            with self.subTest(page=number):
                active=[c.args[1] for c in current.call_args_list if c.kwargs.get("active")]
                latest=[c.args[1] for c in current.call_args_list if not c.kwargs.get("active")]
                self.assertEqual(Counter(active),Counter(r["application"] for r in rows))
                self.assertFalse(set(latest)&(reviewed|set(terminal)))
                self.assertEqual(len(latest),len(rows)+int(bool(page["after"])))
                media.assert_not_called()  # None of these targets offered a renderer policy.
                self.assertEqual(page["after"],rows[-1]["application"] if number==0 else 0)
            after=page["after"]
        keys=[r["application"] for r in found]
        self.assertEqual(len(keys),len(set(keys)))
        self.assertFalse((set(terminal)|reviewed)&set(keys))
        self.assertTrue({revised,*pending}<=set(keys))
        row=next(r for r in found if r["application"]==revised)
        self.assertEqual(row["canonical"],original)
        self.assertEqual(row["candidate"]["state"],"revision")
        self.assertEqual(row["candidate"]["sha256"],proposed["sha256"])
        self.assertEqual(row["performance"],self.aster.performance(application=revised))

    def test_target_owned_renderer_policy_is_discovered_not_centrally_configured(self):
        self.place()
        grant=dict(id="same-local-name",operator=agent_arrival.public_key(self.staff),
                   organization="own-organization",voices=["voice"],models=["cara-4.1-express"],
                   scope="worker",limit=3,expires=self.team.now+600)
        self.worker_voice()
        with self.assertRaises(PermissionError):
            self.aster._call("render-policy",self.application,previous=0,policy=grant,inventory=[])
        with self.assertRaises(ValueError):
            self.declare(policy=dict(grant,operator=agent_arrival.public_key(self.team.agent)))
        with self.assertRaises(ValueError):
            self.declare(policy=dict(grant,key="not-allowed"))
        policy=self.declare(policy=grant)
        self.assertEqual(policy["policy_revision"],1)
        self.assertEqual(self.declare(policy=grant),policy)
        candidate=self.client.propose(self.first,rights="synthetic",previous=0)
        offered=next(r for r in self.aster.opportunities() if r["application"]==self.application)
        choice,=offered["render_options"]
        self.assertEqual(choice["operator"],grant["operator"])
        self.assertEqual(choice["capability_revision"],1)
        self.assertEqual(self.aster.review(candidate,application=self.application,decision="accept",renderer=choice)["state"],"accepted")
        self.declare(policy=grant,inventory=[dict(avatar_id="other",voice_id="other",
                             appearance_revision="1",appearance_digest=candidate["sha256"])])
        self.assertEqual(self.client._call("render-policy")["policy_revision"],1)
        with self.assertRaises(PermissionError):
            self.aster._call("render-next",self.application,revision=1)
        self.declare()  # Withdraw and restore before dispatch: never inherit stale creation authority.
        self.assertEqual(self.client._call("render-next",revision=1)["action"],"hold")
        self.declare(policy=grant)
        self.assertEqual(self.client._call("render-policy")["policy_revision"],3)
        self.assertEqual(self.client._call("render-next",revision=1)["action"],"hold")
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT sum(charged) FROM org_arrival_render_jobs").fetchone()[0],0)

    def test_own_canonical_probe_never_supersedes_a_signed_mutation(self):
        self.place()
        original=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(original)
        probes=[]
        def local_serial():
            with self.staff.store() as db:
                return agent_arrival._link(db)["serial"]
        def remote_serial():
            with self.team.db() as db:
                return db.execute("SELECT serial FROM org_arrivals WHERE id=%s",(self.application,)).fetchone()[0]
        def check_probe():
            local,remote=local_serial(),remote_serial()
            status=self.client.status(observe=True)
            self.assertEqual(status,{"canonical":self.client.status(observe=True)["canonical"]})
            self.assertEqual(status["canonical"]["sha256"],original["sha256"])
            self.assertEqual(self.client.read(status["canonical"],observe=True),self.first)
            self.assertEqual((local_serial(),remote_serial()),(local,remote))
            probes.append(True)
        def exchange(packet):
            if packet["action"]=="appearance" and packet["data"].get("action")=="begin":
                # One observation before the older mutation reaches Studio,
                # another after it commits but before its reply is checked.
                check_probe()
                reply=self.team.exchange(packet)
                check_probe()
                return reply
            return self.team.exchange(packet)
        proposed=agent_appearance.Client(self.staff,exchange).propose(self.second,rights="synthetic",previous=original["revision"])
        self.assertEqual(probes,[True,True])
        self.assertEqual(proposed["state"],"pending")
        self.assertEqual(self.client.status()["candidate"]["sha256"],proposed["sha256"])
        self.assertEqual(self.client.status(observe=True)["canonical"]["sha256"],original["sha256"])
        with self.assertRaises(ValueError):
            self.client.read(proposed,observe=True)
        with self.assertRaises((ValueError,PermissionError)):
            agent_arrival.call(self.staff,"appearance",dict(action="read",observe=True,revision=proposed["revision"],part=0),self.team.exchange)
        self.assertEqual(self.client.status()["candidate"]["sha256"],proposed["sha256"])

    def test_canonical_probe_requires_own_current_placed_identity(self):
        # Ordinary submitted status still works; the signed observation does not.
        self.assertIsNone(self.client.status()["candidate"])
        with self.assertRaises(ValueError):
            self.client.status(observe=True)
        with self.assertRaises((ValueError,PermissionError)):
            agent_arrival.call(self.staff,"appearance",dict(action="status",observe=True),self.team.exchange)
        self.place()
        candidate=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(candidate)
        with self.assertRaises(ValueError):
            self.aster.status(self.application,observe=True)
        with self.assertRaises((ValueError,PermissionError)):
            agent_arrival.call(self.team.agent,"appearance",dict(action="status",observe=True,application=self.application),self.team.exchange)
        agent_arrival.call(self.staff,"leave",{},self.team.exchange)
        with self.assertRaises((ValueError,PermissionError)):
            agent_arrival.call(self.staff,"appearance",dict(action="status",observe=True),self.team.exchange)
        with self.assertRaises(ValueError):
            self.client.status(observe=True)

    def test_delayed_canonical_probe_cannot_restore_old_application_after_rejoin(self):
        from studio import org_arrivals
        from tests.test_agent_arrival import PROFILE
        self.place()
        original=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(original)
        def replaced(packet):
            reply=self.team.exchange(packet)
            agent_arrival.call(self.staff,"leave",{},self.team.exchange)
            with self.team.db() as db:
                token=org_arrivals.invite(db,self.team.now,batch=self.team.batch)
            replacement=agent_arrival.join(self.staff,token,dict(PROFILE,name="Uma"),self.team.exchange)
            self.assertEqual(replacement["state"],"submitted")
            self.assertNotEqual(replacement["id"],self.application)
            return reply
        with self.assertRaises(ValueError):
            agent_appearance.Client(self.staff,replaced).status(observe=True)
        self.assertEqual(agent_arrival.receipt(self.staff)["state"],"submitted")
        self.assertIsNone(self.client.status()["canonical"])

    def test_pending_and_review_before_placement(self):
        missing=next(r for r in self.aster.candidates()["candidates"] if r["application"]==self.application)
        self.assertIsNone(missing["candidate"])
        candidate=self.client.propose(self.first,rights="synthetic",previous=0)
        self.assertEqual(self.client.propose(self.first,rights="synthetic",previous=0),candidate)
        with self.assertRaises((ValueError,PermissionError)):
            self.client.review(candidate,decision="accept")
        with self.assertRaises((ValueError,PermissionError)):
            self.aster.propose(self.second,rights="synthetic",previous=1,application=self.application)
        self.assertEqual(self.approve(candidate)["state"],"accepted")
        member=self.place()
        with self.team.db() as db:
            self.assertEqual(org_portraits.current(db,member),"")
            visible=[{"id":member}]
            org_portraits.members(db,visible)
            self.assertEqual(visible,[{"id":member,"portrait":"","appearance_managed":True}])
            self.assertFalse(org_appearance.visible(db,candidate["asset"]))
        result=self.aster.activate(candidate,application=self.application)
        self.assertEqual(result["state"],"active")
        with self.team.db() as db:
            self.assertEqual(org_portraits.current(db,member),"a"+candidate["asset"])
            visible=[{"id":member}]
            org_portraits.members(db,visible)
            self.assertEqual(visible,[{"id":member,"portrait":"a"+candidate["asset"],"appearance_managed":True}])
            self.assertEqual(org_appearance.visible(db,candidate["asset"]),member)
        with self.assertRaises((ValueError,PermissionError)):
            agent_arrival.portrait(self.staff,self.team.exchange,choice="p01",previous="")
        self.assertEqual(self.aster.activate(candidate,application=self.application),result)

    def test_roster_batch_keeps_active_face_latest_progress_and_exact_seats(self):
        from studio import org_arrivals
        member=self.place()
        first=self.client.propose(self.first,rights="synthetic",previous=0)
        self.assertEqual(self.approve(first)["state"],"active")
        self.worker_voice()
        grant=dict(id="local",operator=agent_arrival.public_key(self.staff),
                   organization="own-organization",voices=["voice"],models=["cara-4.1-express"],
                   scope="worker",limit=3,expires=self.team.now+600)
        self.declare(policy=grant)
        next_face=self.client.propose(self.second,rights="synthetic",previous=1)
        offered=next(r for r in self.aster.opportunities() if r["application"]==self.application)
        choice,=offered["render_options"]
        self.assertEqual(self.aster.review(next_face,application=self.application,
                         decision="accept",renderer=choice)["state"],"accepted")
        ids=[member,"coordinator","absent"]
        def projection(db):
            expected={actor:(code,org_appearance._progress(db,org_appearance._current(
                          db,org_appearance._seat(db,actor)["id"]),self.team.now))
                      for actor in ids if (code:=org_appearance.portrait(db,actor)) is not None}
            self.assertEqual(org_appearance.portraits(db,ids),expected)
            rows=[{"id":actor} for actor in ids]
            with patch.object(org_portraits,"_agents",wraps=org_portraits._agents) as stock:
                org_portraits.members(db,rows)
                stock.assert_called_once_with(db)
            # A current managed seat, including a pending face, cannot use a
            # stock portrait. Do not read the unrelated full stock roster.
            managed_rows=[{"id":actor} for actor in ids if actor in expected]
            with patch.object(org_portraits,"_agents",wraps=org_portraits._agents) as stock:
                org_portraits.members(db,managed_rows)
                org_portraits.members(db,[])
                stock.assert_not_called()
            self.assertEqual(managed_rows,[row for row in rows if row["id"] in expected])
            for row in rows:
                if row["id"] in expected:
                    code,status=expected[row["id"]]
                    self.assertEqual(row["portrait"],code)
                    self.assertTrue(row["appearance_managed"])
                    self.assertEqual(row.get("appearance_status"),status)
                    self.assertLessEqual(row.keys(),{"id","portrait","appearance_managed","appearance_status"})
                else:
                    self.assertNotIn("appearance_managed",row)
            return expected
        with patch("time.time",return_value=self.team.now),self.team.db() as db:
            result=projection(db)
            self.assertEqual(result[member],("a"+first["asset"],"Awaiting approved avatar"))
            # A revoked local renderer only changes the latest status, never the old active face.
        self.declare()
        with patch("time.time",return_value=self.team.now),self.team.db() as db:
            self.assertEqual(projection(db)[member],("a"+first["asset"],"Avatar setup blocked"))
            # Even if storage contains two placed rows, neither may convey this portrait.
            org_arrivals.invite(db,self.team.now,batch=self.team.batch)
            duplicate=db.execute("SELECT max(id) FROM org_arrivals").fetchone()[0]
            db.execute("UPDATE org_arrivals SET member=%s,state='placed',identity='ambiguous' WHERE id=%s",
                       (member,duplicate))
            self.assertNotIn(member,projection(db))
            db.execute("UPDATE org_arrivals SET state='left' WHERE id=%s",(duplicate,))
            self.assertIn(member,projection(db))
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(self.team.now,member))
            self.assertNotIn(member,projection(db))
        with patch.dict(os.environ,{"STUDIO_CANONICAL_APPEARANCE":"0"}),self.team.db() as db:
            self.assertEqual(projection(db),{})

    def test_agent_proposal_beats_founder_fallback_and_revision(self):
        member=self.place()
        fallback=self.aster.propose(self.first,rights="licensed",previous=0,application=self.application)
        candidate=self.client.propose(self.second,rights="synthetic",previous=1)
        with self.assertRaises(ValueError):
            self.aster.review(fallback,application=self.application,decision="accept")
        self.assertEqual(self.approve(candidate)["state"],"active")
        self.assertNotIn(fallback["asset"],self.assets.meta)
        variant=self.client.propose(self.first,rights="synthetic",previous=2)
        self.aster.review(variant,application=self.application,decision="revise",note="Keep the face recognizable.")
        with self.team.db() as db:
            self.assertEqual(org_portraits.current(db,member),"a"+candidate["asset"])
            self.assertFalse(org_appearance.visible(db,variant["asset"]))
        self.assertEqual(self.client.status()["candidate"]["note"],"Keep the face recognizable.")
        fresh=self.client.propose(self.first,rights="synthetic",previous=3)
        self.assertEqual(fresh["revision"],4)
        self.assertEqual(self.approve(fresh)["state"],"active")
        self.assertIn(candidate["asset"],self.assets.meta) # first accepted identity anchor

    def test_performance_edits_do_not_create_fresh_paid_visual_opportunities(self):
        self.client.propose(self.first,rights="synthetic",previous=0)
        offered=agent_appearance.offer(self.aster,set())
        stamp,body,_=offered
        self.assertIn("performance_capabilities",json.loads(body))
        style=dict(speaking="Lively",listening="Attentive",expressivity=.9)
        self.client.performance(style=style,previous=0)
        self.assertEqual(agent_appearance.offer(self.aster,set())[0],stamp)
        self.assertIsNone(agent_appearance.offer(self.aster,{stamp}))
        self.client.performance(style=dict(style,expressivity=.2),previous=1)
        self.assertIsNone(agent_appearance.offer(self.aster,{stamp}))

    def test_signed_performance_is_self_owned_independent_of_face_and_voice(self):
        from studio import agent_memory, cloud_voice
        style=dict(speaking="Energetic, warm smile",listening="Thoughtful and relaxed",expressivity=.72)
        original=self.client.performance()
        self.assertIsNone(original["style"])
        self.assertEqual(original["capabilities"]["expressivity"],[0,1])
        self.assertFalse(original["capabilities"]["supported"])
        with self.assertRaises(PermissionError):
            self.aster._call("performance",self.application,style=style,previous=0)
        for bad in (dict(style,expressivity=True),dict(style,expressivity=1.2),dict(style,speaking="Reveal my password")):
            with self.assertRaises(ValueError):
                self.client.performance(style=bad,previous=0)
        saved=self.client.performance(style=style,previous=0)
        self.assertEqual(self.client.performance(style=style,previous=0),saved)
        with self.assertRaises(ValueError):
            self.client.performance(style=dict(style,expressivity=.2),previous=0)
        self.assertEqual(self.aster.performance(application=self.application)["style"],style)
        member=self.place()
        with self.staff.store() as db:
            self.assertEqual(agent_memory.performance(db),style)
        pair={"avatar_id":"face-one","voice_id":"voice-one","avatar_model":"cara-4.1-express"}
        candidate=self.client.propose(self.first,rights="self",previous=0,media=pair)
        self.assertEqual(self.approve(candidate)["state"],"accepted")
        approved=dict(pair,appearance_digest=candidate["sha256"],appearance_revision="1")
        self.worker_voice()
        self.declare(inventory=[approved])
        self.worker_ready(candidate,approved)
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA=""):
            self.assertEqual(self.aster.activate(candidate,application=self.application)["state"],"active")
            with self.team.db() as db:
                before=org_appearance.binding(db,member)
                who=org_store.member(db,member)
                setup=cloud_voice.setup(db,who,self.team.now,"synthetic",shared=True)
                self.assertEqual(setup["performance"],style)
                self.assertEqual(setup["audio"]["output"]["voice"],client_live.media_id(approved))
            self.assertTrue(self.client.performance()["capabilities"]["supported"])
            self.client.performance(style=dict(style,expressivity=.12),previous=1)
            with self.team.db() as db:
                self.assertEqual(org_appearance.binding(db,member),before)
                self.assertEqual(org_appearance.persona(db,member),approved)
                self.assertEqual(cloud_voice.setup(db,org_store.member(db,member),self.team.now,"synthetic",shared=True)["performance"]["expressivity"],.12)
            self.assertEqual(setup["performance"]["expressivity"],.72)
        self.assertEqual(self.client.status()["canonical"]["sha256"],candidate["sha256"])

    def test_media_ready_and_video_identity_pin(self):
        member=self.place()
        pair={"avatar_id":"face-one","voice_id":"voice-one"}
        chosen=self.client.propose(self.first,rights="self",previous=0,media=pair)
        self.assertEqual(self.approve(chosen)["state"],"accepted")
        with self.team.db() as db:
            self.assertIsNone(org_appearance.persona(db,member))
            original=org_appearance.binding(db,member)
        approved=dict(pair,appearance_digest=chosen["sha256"],appearance_revision="1")
        self.worker_voice()
        self.declare(inventory=[approved])
        self.worker_ready(chosen,approved)
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA=""):
            self.assertEqual(self.aster.activate(chosen,application=self.application)["state"],"active")
            with self.team.db() as db:
                self.assertEqual(org_appearance.persona(db,member),approved)
                self.assertNotEqual(org_appearance.binding(db,member),original)
            second=self.client.propose(self.second,rights="self",previous=1,media={"avatar_id":"face-two","voice_id":"voice-one"})
            self.assertEqual(self.approve(second)["state"],"accepted")
            with self.team.db() as db:
                self.assertEqual(org_appearance.persona(db,member),approved)
                self.assertEqual(org_portraits.current(db,member),"a"+chosen["asset"])
            approved2=dict(second["media"],appearance_digest=second["sha256"],appearance_revision="2")
            self.declare(inventory=[approved,approved2])
            self.worker_ready(second,approved2)
            with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA=""):
                self.assertEqual(self.aster.activate(second,application=self.application)["state"],"active")
                with self.team.db() as db:
                    self.assertEqual(org_appearance.persona(db,member),approved2)
                    self.assertEqual(org_portraits.current(db,member),"a"+second["asset"])
                self.assertNotEqual(client_live.media_id(approved),client_live.media_id(approved2))
                self.assertEqual(client_live.renderer(approved2),second["media"])

    def test_invalid_image_and_quota_inputs(self):
        with self.assertRaises(ValueError):
            self.client.propose(self.first+b"extra",rights="synthetic",previous=0)
        with self.assertRaises(ValueError):
            self.client.propose(self.first,rights="unknown",previous=0)
        with self.assertRaises(ValueError):
            self.client.propose(self.first,rights="licensed",previous=0,media={"avatar_id":"http://evil/","voice_id":"voice"})
        self.assertEqual(len(self.assets.meta),0)
        self.assertEqual(image.check(self.first),__import__("hashlib").sha256(self.first).hexdigest())



    def model(self, *, allowed=True, calls=3):
        from studio import agent_inference as ai, agent_placement
        self.enterContext(patch.dict(os.environ,{"FAKE_MODEL":"synthetic-local-fixture"}))
        route="openai:example-fixture"
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=route,private=True,calls=calls,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals",) if allowed else ())
            ai.prefer(db,self.team.agent.actor,route=route,now=self.team.now+1)
        agent_placement.approve(self.team.agent,operation="visual",objective=test_peer_placement.GOAL,
            calls=calls,transport=self.team.exchange,allow_paid=True,appearances=True)
        return agent_placement

    def test_additive_proposed_media_receipt_field_does_not_create_new_paid_review(self):
        from studio import agent_models
        self.place()
        self.client.propose(self.first,rights="synthetic",previous=0)
        placement=self.model(calls=3)
        original=org_appearance._view
        def previous(*args,**kw):
            row=original(*args,**kw)
            return {k:v for k,v in row.items() if k!="proposed_media"} if row else None
        def defer(route,prompt,**kw):
            self.assertNotIn("proposed_media",json.loads(prompt)["candidate"])
            return json.dumps({"action":"defer","text":"Wait for a better opportunity."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=defer) as model:
            with patch.object(org_appearance,"_view",side_effect=previous):
                self.assertIn(placement.idle(self.team.agent,self.team.exchange),("ready","completed"))
                self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()

    def test_withdrawn_source_fences_new_appearance_review_but_not_model_charge(self):
        from studio import agent_models,agent_inference
        from tests.received_speech_fixture import received,SPEECH
        self.place()
        candidate=self.client.propose(self.first,rights="self",previous=0)
        placement=self.model()
        source=received(self.team.agent)
        original=agent_inference.infer
        def infer(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertEqual(result["state"],"completed")
            self.team.agent.consume_observations([source],retain=False)
            return result
        def decide(route,prompt,**kwargs):
            self.assertIn(SPEECH,prompt)
            return json.dumps(dict(action="accept",text="Reviewed.")),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model,patch.object(agent_inference,"infer",side_effect=infer):
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            model.assert_called_once()
        self.assertEqual(self.client.status()["candidate"]["sha256"],candidate["sha256"])
        self.assertEqual(self.client.status()["candidate"]["state"],"pending")
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],1)
        with self.team.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)

    def test_reference_coordinator_reviews_exact_visible_image_once(self):
        from studio import agent_models
        member=self.place()
        chosen=self.client.propose(self.first,rights="self",previous=0)
        placement=self.model()
        def decide(route,prompt,**kwargs):
            self.assertEqual(json.loads(prompt)["candidate"]["sha256"],chosen["sha256"])
            public=kwargs["public_visuals"]
            self.assertEqual(len(public),1)
            self.assertEqual(public[0].source,chosen["sha256"])
            self.assertNotIn("previews",kwargs)
            return json.dumps({"action":"accept","text":"Reviewed recognizable appearance."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],1)
        from studio import client_expenses, agent_outcomes
        objective=client_expenses.objective_id(test_peer_placement.GOAL)
        with self.team.agent.store() as db:
            self.assertEqual(list(agent_outcomes.attempts(db,self.team.agent.actor,objective)),[])
            run=db.execute("SELECT objective,state FROM agent_model_runs").fetchone()
            self.assertNotEqual(run["objective"],objective)
            self.assertEqual(run["state"],"completed")
        self.assertEqual(self.client.status()["canonical"]["sha256"],chosen["sha256"])
        with self.team.db() as db:
            self.assertEqual(org_portraits.current(db,member),"a"+chosen["asset"])

    def test_visual_review_dispatch_reports_actual_activity_without_extra_call(self):
        import time
        from studio import agent_activity, agent_models, cloud_presence
        self.place()
        chosen=self.client.propose(self.first,rights="synthetic",previous=0)
        placement=self.model()
        reports=[]
        real=agent_arrival.report_activity
        stamps=iter(range(self.team.now*1000,self.team.now*1000+1000))
        def signed(agent,transport,state,**options):
            result=real(agent,transport,state,placement=options["placement"],
                        clock=lambda:next(stamps)*1_000_000)
            if result["accepted"]:
                reports.append(state)
            return result
        def decide(route,prompt,**kwargs):
            self.assertEqual(kwargs["public_visuals"][0].source,chosen["sha256"])
            deadline=time.monotonic()+2
            while "working" not in reports and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertIn("working",reports)
            with self.team.db() as db:
                self.assertEqual(cloud_presence.reported(db,self.team.now)["coordinator"]["state"],"working")
            return json.dumps(dict(action="accept",text="Reviewed.")),(15,30)
        with (patch.object(agent_arrival,"report_activity",side_effect=signed),
              patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model):
            track=agent_activity.begin(self.team.agent,self.team.exchange)
            state="check slot"
            try:
                state=placement.idle(self.team.agent,self.team.exchange)
            finally:
                track.finish(state)
            self.assertEqual(state,"ready")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
        self.assertEqual(self.client.status()["canonical"]["sha256"],chosen["sha256"])

    def test_no_appearance_model_scope_no_dispatch(self):
        from studio import agent_models
        self.place()
        self.client.propose(self.first,rights="self",previous=0)
        placement=self.model(allowed=False)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as mock:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            mock.assert_not_called()
        self.assertEqual(self.client.status()["candidate"]["state"],"pending")
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],0)

    def test_founder_model_chooses_preapproved_catalog_only_if_missing(self):
        from studio import agent_models
        member=self.place()
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        path=self.team.root/"approved.json"
        (path.parent/"face.png").write_bytes(self.first)
        pair={"avatar_id":"saved-face","voice_id":"saved-voice"}
        path.write_text(json.dumps([dict(file="face.png",sha256=image.check(self.first),rights="licensed",media=pair)]))
        approved=dict(pair,appearance_digest=image.check(self.first),appearance_revision="1")
        self.worker_voice()
        self.declare(inventory=[approved])
        self.enterContext(patch.dict(os.environ,{"AGENT_APPEARANCE_CATALOG":str(path)}))
        placement=self.model()
        def choose(route,prompt,**kwargs):
            body=json.loads(prompt)
            self.assertEqual(body["application"],self.application)
            self.assertIsNone(body["candidate"])
            self.assertEqual(body["choices"][0]["media"],pair)
            return json.dumps({"action":"choose-0","text":"Choose this approved saved appearance."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
        chosen=self.client.status()["candidate"]
        self.assertEqual(chosen["state"],"accepted")
        self.worker_ready(chosen,approved)
        self.assertEqual(self.aster.activate(chosen,application=self.application)["state"],"active")
        self.assertEqual(self.client.status()["canonical"]["media"],pair)


    def test_founder_generates_pending_then_inspects_exact_asset(self):
        from studio import agent_image, agent_inference as ai, agent_models
        from tests.test_agent_image import PROFILE
        member=self.place()
        # Leave only the other applicant without an appearance.
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture",reserve_micros=50000)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=4,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        inspected=[]
        def decide(route,prompt,**kwargs):
            body=json.loads(prompt)
            self.assertEqual(body["application"],self.application)
            if not body["candidate"]:
                self.assertNotIn("public_visuals",kwargs)
                self.assertIn("generate",actual_functions(kwargs)["review_appearance"]["properties"]["choice"]["enum"])
                return json.dumps({"action":"generate","text":"A fictional human with friendly expression."}),(15,30)
            visual,=kwargs["public_visuals"]
            inspected.append(visual.source)
            self.assertEqual(visual.source,body["candidate"]["sha256"])
            return json.dumps({"action":"accept","text":"Reviewed the actual synthetic face."}),(15,30)
        original=agent_appearance.Client.propose
        lost=[]
        def dropped(client,*args,**kwargs):
            result=original(client,*args,**kwargs)
            if not lost:
                lost.append(True)
                raise OSError("Lost signed response after durable candidate")
            return result
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model, patch.object(
                agent_image,"_provider",return_value=(self.first,(10,100))) as generator, patch.object(
                agent_appearance.Client,"propose",dropped):
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"held")
            self.assertEqual(placement.status(self.team.agent,"visual")["calls"],2)
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            pending=self.client.status()["candidate"]
            self.assertEqual(pending["state"],"pending")
            self.assertEqual(self.client.status()["canonical"],None)
            self.assertEqual(placement.status(self.team.agent,"visual")["calls"],2)
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(self.client.status()["canonical"]["sha256"],pending["sha256"])
            self.assertEqual(inspected,[pending["sha256"]])
            self.assertEqual(placement.status(self.team.agent,"visual")["calls"],3)
            self.assertEqual(model.call_count,2)
            generator.assert_called_once()

    def test_paid_image_dispatch_is_working_and_unknown_receipt_yields_lane(self):
        import time
        from studio import agent_activity, agent_cloud, agent_image, agent_inference as ai
        from studio import agent_initiative, agent_models, cloud_presence
        from tests.test_agent_image import PROFILE
        self.place()
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture")
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=4,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        reports=[]
        observed=[]
        real=agent_arrival.report_activity
        counter=iter(range(self.team.now*1000,self.team.now*1000+1000))
        def signed(agent,transport,state,**options):
            result=real(agent,transport,state,placement=options["placement"],
                        clock=lambda:next(counter)*1_000_000)
            if result["accepted"]:
                reports.append(state)
            return result
        def lost(*args,**kwargs):
            active=agent_activity._current.get()
            local=active.reporter.sessions[active]
            deadline=time.monotonic()+2
            # A previous model decision may already have reported working,
            # then waiting. Wait for Studio's current state during this
            # image dispatch, not a working report from the previous step.
            while True:
                with self.team.db() as db:
                    reported=cloud_presence.reported(db,self.team.now).get("coordinator",{}).get("state")
                if reported=="working" or time.monotonic()>=deadline:
                    break
                time.sleep(.01)
            observed.append((local,reported))
            raise OSError("The provider reply was lost.")
        agent=self.team.agent
        with (patch.object(agent_arrival,"report_activity",side_effect=signed),
              patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(
                   json.dumps({"action":"generate","text":"A fictional owl."}),(15,30))) as model,
              patch.object(agent_image,"_provider",side_effect=lost) as generator):
            track=agent_activity.begin(agent,self.team.exchange)
            state="check slot"
            try:
                state=placement.idle(agent,self.team.exchange,distinguish_wait=True)
            finally:
                track.finish(state)
            self.assertEqual(state,"unknown")
            self.assertEqual(observed,[("working","working")])
            before=reports.count("working")
            self.assertEqual(placement.idle(agent,self.team.exchange),"unknown")
            self.assertEqual(placement.idle(agent,self.team.exchange,distinguish_wait=True),"confirmed_wait")
            with patch.object(agent_initiative,"idle",return_value="ready") as other:
                self.assertEqual(agent_cloud._studio_turn(agent,(0,1,False),self.team.exchange,None),"ready")
                other.assert_called_once()
            self.assertEqual(reports.count("working"),before)
            self.assertEqual(placement.status(agent,"visual")["calls"],2)
            model.assert_called_once()
            generator.assert_called_once()
        self.assertIsNone(self.client.status()["candidate"])

    def test_image_offer_requires_payer_headroom_beyond_first_decision(self):
        from studio import agent_image, agent_inference as ai, agent_models
        from tests.test_agent_image import PROFILE
        self.place()
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture",reserve_micros=50000)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=2,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model, patch.object(agent_image,"_provider") as generator:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_not_called()
            generator.assert_not_called()
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],0)
        self.assertIsNone(self.client.status()["candidate"])

    def test_invalid_generation_prompt_does_not_hold_staffing(self):
        from studio import agent_image, agent_inference as ai, agent_models
        from tests.test_agent_image import PROFILE
        self.place()
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture",reserve_micros=50000)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=4,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(
                json.dumps({"action":"generate","text":""}),(15,30))) as model, patch.object(
                agent_image,"_provider") as generator:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            generator.assert_not_called()
            model.assert_called_once()
        state=placement.status(self.team.agent,"visual")
        self.assertEqual(state["calls"],1)
        self.assertEqual(state["last"],{"appearance_unavailable":True})

    def test_founder_own_generated_image_resumes_interrupted_upload(self):
        from studio import agent_image, agent_inference as ai, agent_models
        from tests.test_agent_image import PROFILE
        self.place()
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture",reserve_micros=50000)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=4,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        own=agent_arrival.receipt(self.team.agent)["id"]
        def decide(route,prompt,**kw):
            self.assertEqual(json.loads(prompt)["application"],own)
            return json.dumps({"action":"generate","text":"A fictional portrait."}),(15,30)
        original=agent_appearance.Client._call
        lost=[]
        def dropped(client,action,*args,**kwargs):
            result=original(client,action,*args,**kwargs)
            if action=="part" and not lost:
                lost.append(True)
                raise OSError("Lost first part reply")
            return result
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model, patch.object(
                agent_image,"_provider",return_value=(self.first,(10,100))) as generator, patch.object(
                agent_appearance.Client,"_call",dropped):
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"held")
            self.assertEqual(self.aster.status()["candidate"]["state"],"upload")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            candidate=self.aster.status()["candidate"]
            self.assertEqual(candidate["state"],"pending")
            self.assertEqual(candidate["source"],"agent")
            model.assert_called_once()
            generator.assert_called_once()

    def test_retired_applicant_after_paid_decision_clears_exact_run(self):
        from studio import agent_image, agent_inference as ai, agent_models
        from tests.test_agent_image import PROFILE
        self.place()
        founder=self.aster.propose(self.second,rights="synthetic",previous=0)
        self.aster.review(founder,decision="accept")
        placement=self.model(calls=4)
        profile=dict(PROFILE,route="openai:example-fixture",reserve_micros=50000)
        self.enterContext(patch.dict(os.environ,{"AGENT_IMAGE_GENERATION":json.dumps([profile])}))
        with self.team.agent.store(write=True) as db:
            ai.grant(db,self.team.agent.actor,route=profile["route"],private=True,calls=4,
                     key_env="FAKE_MODEL",budget_micros=100000,input_rate=1000,output_rate=1000,
                     tools=("public_visuals","image_generation"))
        def decide(route,prompt,**kw):
            self.assertEqual(json.loads(prompt)["application"],self.application)
            agent_arrival.call(self.staff,"leave",{},self.team.exchange)
            return json.dumps({"action":"generate","text":"A fictional portrait."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model, patch.object(
                agent_image,"_provider") as generator:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(placement.status(self.team.agent,"visual")["last"],{"appearance_superseded":True})
            self.assertEqual(self.aster.status(self.application),dict(retired=True,candidate=None,canonical=None,anchor=None))
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
            generator.assert_not_called()

    def test_supplied_existing_founder_likeness_is_reviewed_not_generated(self):
        self.place()
        founder=agent_arrival.receipt(self.team.agent)["id"]
        existing=self.aster.propose(self.first,rights="synthetic",previous=0)
        # Even if a generation resource is offered, the existing supplied
        # founder identity must be the exact visual candidate, not a new face.
        capability={"route":"openai:fixture","model":"synthetic-image"}
        offered=agent_appearance.offer(self.aster,set(),generation=capability)
        body=json.loads(offered[1])
        self.assertEqual(body["application"],founder)
        self.assertEqual(body["candidate"]["sha256"],existing["sha256"])
        self.assertNotIn("generation",body)
        self.assertNotIn("generate",agent_appearance.actions(body))
        self.assertEqual(offered[2][0].source,existing["sha256"])
        self.assertEqual(self.aster.read(existing),self.first)
        self.aster.review(existing,decision="accept")
        status=self.aster.status()
        self.assertEqual(status["canonical"]["sha256"],existing["sha256"])
        self.assertEqual(status["anchor"]["sha256"],existing["sha256"])

    def test_own_current_appearance_style_edit_only_creates_private_asset(self):
        from studio import agent_image, agent_inference as ai
        from tests.test_agent_image import KEY,PROFILE,ROUTE
        self.place()
        existing=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(existing)
        self.enterContext(patch.dict(os.environ,{"FAKE_IMAGE_KEY":KEY,"AGENT_IMAGE_EDIT":json.dumps([dict(PROFILE,image_input_rate=8000)])}))
        for actor in (self.staff,self.team.agent):
            with actor.store(write=True) as db:
                ai.grant(db,actor.actor,route=ROUTE,private=True,calls=4,key_env="FAKE_IMAGE_KEY",
                         budget_micros=100000,input_rate=1000,output_rate=1000,tools=("image_edit",))
        capability,=self.staff.images.discover()
        other,=self.team.agent.images.discover()
        source=self.staff.images.appearance_source(self.team.exchange)
        self.assertEqual(source["sha256"],existing["sha256"])
        # Invalid signed data must not trigger multipart reads or a charge.
        for invalid in (dict(existing,state="active",size=10**12),dict(existing,state="active",sha256=None)):
            with patch.object(agent_appearance.Client,"status",return_value={"canonical":invalid}), \
                 patch.object(agent_appearance.Client,"read") as read, patch.object(agent_image,"_provider") as provider:
                self.assertEqual(self.staff.images.edit("Malformed source.",operation="malformed",objective="picture",
                    capability=capability,source=source,transport=self.team.exchange)["state"],"held")
                read.assert_not_called()
                provider.assert_not_called()
        with patch.object(agent_image,"_provider",return_value=(self.second,(20,100,10))) as provider:
            self.assertEqual(self.team.agent.images.edit("New jacket.",operation="foreign",objective="picture",
                         capability=other,source=source,transport=self.team.exchange)["state"],"held")
            result=self.staff.images.edit("New jacket, preserve face.",operation="style",objective="picture",
                       capability=capability,source=source,transport=self.team.exchange)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(provider.call_args.kwargs["source"],self.first)
            # Edit is not publishing authority. Current signed image unchanged.
            self.assertEqual(self.client.status()["canonical"]["sha256"],existing["sha256"])
            raw=self.staff.images.read(result)
            candidate=self.client.propose(raw,rights="synthetic",previous=source["revision"])
            self.assertEqual(candidate["state"],"pending")
            self.assertEqual(self.client.status()["canonical"]["sha256"],existing["sha256"])
            self.approve(candidate)
            self.assertEqual(self.client.status()["anchor"]["sha256"],existing["sha256"])
            # No new edit using an obsolete canonical source; exact old receipt
            # remains available even if current identity changed and transport is absent.
            self.assertEqual(self.staff.images.edit("Another style.",operation="obsolete",objective="picture",
                      capability=capability,source=source,transport=self.team.exchange)["state"],"held")
            self.assertEqual(self.staff.images.edit("New jacket, preserve face.",operation="style",objective="picture",
                      capability=capability,source=source),result)
            provider.assert_called_once()

    def test_founder_self_owned_and_licensed_are_not_derivative_consent(self):
        self.place()
        existing=self.aster.propose(self.first,rights="self",previous=0,application=self.application)
        self.approve(existing)
        with self.assertRaises(ValueError):
            self.staff.images.appearance_source(self.team.exchange)
        from studio import agent_image, agent_inference as ai
        from tests.test_agent_image import KEY,PROFILE,ROUTE
        self.enterContext(patch.dict(os.environ,{"FAKE_IMAGE_KEY":KEY,"AGENT_IMAGE_EDIT":json.dumps([dict(PROFILE,image_input_rate=8000)])}))
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=ROUTE,private=True,calls=4,key_env="FAKE_IMAGE_KEY",
                     budget_micros=100000,input_rate=1000,output_rate=1000,tools=("image_edit",))
            link=agent_image._appearance_link(db)
        capability,=self.staff.images.discover()
        forged=dict(kind="appearance",sha256=existing["sha256"],revision=existing["revision"],
                    rights="self",source="agent",**link)
        with patch.object(agent_image,"_provider") as provider:
            self.assertEqual(self.staff.images.edit("Edit this.",operation="forged",objective="picture",
                capability=capability,source=forged,transport=self.team.exchange)["state"],"held")
            provider.assert_not_called()
        own=self.client.propose(self.second,rights="licensed",previous=existing["revision"])
        self.approve(own)
        with self.assertRaises(ValueError):
            self.staff.images.appearance_source(self.team.exchange)
        own=self.client.propose(self.first,rights="self",previous=own["revision"])
        self.approve(own)
        source=self.staff.images.appearance_source(self.team.exchange)
        self.assertEqual((source["rights"],source["source"]),("self","agent"))

    def test_founder_synthetic_is_editable_only_by_assigned_agent(self):
        self.place()
        existing=self.aster.propose(self.first,rights="synthetic",previous=0,application=self.application)
        self.approve(existing)
        source=self.staff.images.appearance_source(self.team.exchange)
        self.assertEqual((source["rights"],source["source"]),("synthetic","founder"))
        self.assertEqual(source["sha256"],existing["sha256"])

    def test_active_call_pins_the_prior_face_until_end(self):
        member=self.place()
        candidate=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(candidate)
        with self.team.db() as db:
            db.execute("""INSERT INTO org_calls(id,ticket,actor,channel,sector,start,expires,status,revision,deployment)
                       VALUES(1,'sample',%s,'DM','studio',%s,%s,'live',1,'offline')""",
                       (member,self.team.now,self.team.now+60))
            org_appearance.bind_call(db,1,member)
            call=db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()
            self.assertTrue(org_appearance.call_current(db,call))
        replacement=self.client.propose(self.second,rights="synthetic",previous=1)
        self.assertEqual(self.approve(replacement)["state"],"accepted")
        with self.team.db() as db:
            self.assertTrue(org_appearance.call_current(db,db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()))
            self.assertEqual(org_portraits.current(db,member),"a"+candidate["asset"])
            db.execute("UPDATE org_calls SET status='ended' WHERE id=1")
        self.assertEqual(self.aster.activate(replacement,application=self.application)["state"],"active")
        with self.team.db() as db:
            self.assertFalse(org_appearance.call_current(db,db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()))
            self.assertEqual(org_portraits.current(db,member),"a"+replacement["asset"])

    def test_worker_voice_requires_signed_exact_local_readiness(self):
        member=self.place()
        self.worker_voice()
        pair={"avatar_id":"face","voice_id":"voice"}
        candidate=self.client.propose(self.first,rights="synthetic",previous=0,media=pair)
        approved=dict(pair,appearance_digest=candidate["sha256"],appearance_revision="1")
        self.declare(inventory=[approved])
        self.assertEqual(self.approve(candidate)["state"],"accepted")
        with self.assertRaises(ValueError):
            self.worker_ready(candidate,dict(approved,voice_id="wrong"))
        self.assertTrue(self.worker_ready(candidate,approved)["ready"])
        self.assertTrue(self.client.status()["candidate"]["worker_ready"])
        self.assertFalse(agent_arrival.voice(self.staff,self.team.exchange,enabled=False)["enabled"])
        self.worker_voice()
        self.assertFalse(self.client.status()["candidate"]["worker_ready"])
        self.assertEqual(self.aster.activate(candidate,application=self.application)["state"],"accepted")
        self.assertTrue(self.worker_ready(candidate,approved)["ready"])
        self.assertEqual(self.aster.activate(candidate,application=self.application)["state"],"active")

    def test_model_defer_and_lost_signed_confirmation_do_not_repeat_inference(self):
        from studio import agent_models
        self.place()
        candidate=self.client.propose(self.first,rights="self",previous=0)
        placement=self.model()
        def defer(route,prompt,**kw):
            return json.dumps({"action":"defer","text":"No decision yet."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=defer) as model:
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
        latest=self.client.propose(self.second,rights="self",previous=candidate["revision"])
        dropped=[]
        def transport(request):
            result=self.team.exchange(request)
            if request["action"]=="appearance" and request["data"].get("action")=="review" and not dropped:
                dropped.append(True)
                raise TimeoutError("Lost reply after commit")
            return result
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(json.dumps({"action":"accept","text":"Okay"}),(15,30))) as model:
            self.assertEqual(placement.idle(self.team.agent,transport),"ready")
            self.assertEqual(self.client.status()["canonical"]["sha256"],latest["sha256"])
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"idle")
            model.assert_called_once()
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],2)

    def test_agent_new_proposal_during_model_review_supersedes_receipt(self):
        from studio import agent_models
        self.place()
        current=self.client.propose(self.first,rights="synthetic",previous=0)
        placement=self.model()
        def stale(route,prompt,**kw):
            self.client.propose(self.second,rights="synthetic",previous=current["revision"])
            return json.dumps({"action":"accept","text":"Approved old image."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=stale):
            self.assertEqual(placement.idle(self.team.agent,self.team.exchange),"ready")
        self.assertIsNone(self.client.status()["canonical"])
        self.assertEqual(self.client.status()["candidate"]["sha256"],image.check(self.second))
        self.assertEqual(placement.status(self.team.agent,"visual")["calls"],1)

    def test_revoke_exact_renderer_stops_live_tools_and_preserves_usage(self):
        from studio import cloud_voice, org_spoken, org_voice_access
        from types import SimpleNamespace
        member=self.place()
        pair={"avatar_id":"face","voice_id":"voice"}
        candidate=self.client.propose(self.first,rights="synthetic",previous=0,media=pair)
        approved=dict(pair,appearance_digest=candidate["sha256"],appearance_revision="1")
        self.worker_voice()
        self.declare(inventory=[approved])
        self.worker_ready(candidate,approved)
        ticket="sample_signed_voice_ticket"
        self.team.service.vault=SimpleNamespace(metadata=lambda:{"revision":1})
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA=""):
            self.assertEqual(self.approve(candidate)["state"],"active")
            with patch.object(cloud_voice.time,"time",return_value=self.team.now-3):
                cloud_voice.reserve(self.team.service,member,ticket)
                cloud_voice.preflight(self.team.service,ticket,admitted=True)
            with patch.object(cloud_voice.time,"time",return_value=self.team.now-1):
                cloud_voice.mark_live(self.team.service,ticket,"provider")
            with self.team.db() as db:
                call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(ticket,)).fetchone()
                self.assertTrue(org_voice_access.operator_call(db,call))
                self.assertTrue(org_appearance.call_current(db,call))
        # Adding a future pair must not interrupt this call. Removing or
        # restoring the actual pair cannot inherit the old ready receipt.
        self.declare(inventory=[approved,dict(approved,avatar_id="future",appearance_revision="2")])
        with self.team.db() as db:
            self.assertTrue(org_appearance.call_current(db,db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()))
        self.declare()
        self.declare(inventory=[approved])
        # Existing call yields receipts only even if the same pair returns.
        with self.team.db() as db:
            self.assertRaises(ValueError,org_appearance.require_renderer,db,member)
            self.assertFalse(org_appearance.call_current(db,db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()))
        with patch.object(cloud_voice.time,"time",return_value=self.team.now), patch.object(cloud_voice,"_tool") as tool:
            report=cloud_voice.process(self.team.service,ticket,{"lines":[{"not":"a valid speech item"}],
                 "tools":[{"name":"studio_status"}],"seconds":3,
                 "responses":[{"id":"test_response","inputs":10,"outputs":2}]})
            self.assertEqual(report,{"saved":0,"events":[],"leaving":True})
            tool.assert_not_called()
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE id=1").fetchone()
            self.assertEqual((call["last_ping"],call["live_seconds"]),(self.team.now-1,3))
            self.assertEqual(db.execute("SELECT inputs,outputs FROM org_voice_usage").fetchone()[:],(10,2))
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
