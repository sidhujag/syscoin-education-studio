"""A review is a decision about evidence, independent of time spent or new hires."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import org_brain as brain, org_growth as growth, org_reviews as reviews
from studio import org_runtime as runtime, org_store as store, org_work
from tests.test_org_management import proposal

NOW=1_800_000_000


def packet(db,actor,now):
    who=store.member(db,actor)
    context,schema,_=brain.prepare(db,who,{},now)
    reviews.attach(db,who,now,context,schema)
    return context


def assess(item,choice="continue"):
    return dict(member_id=item["id"],receipt=item["receipt"],outcome=choice,
                reason="Compare with another example from the release notes.")


def submit(db,actor,now,context,answers):
    key=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES(?,1,?,?,'fixture','completed')""",(actor,now,now+60)).lastrowid
    when=reviews.record(db,store.member(db,actor),now,key,context,dict(assessments=answers),now+reviews.INTERVAL)
    db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(when,actor))
    return when


class Reviews(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"staff.sqlite"
        store.init(self.path,NOW-30)
        with store.database(self.path,write=True) as db:
            reviews.install(db)
            db.execute("UPDATE org_minds SET review_at=? WHERE id IN "
                       "(SELECT id FROM org_members WHERE rank!='staff')",(NOW,))
            db.execute("UPDATE org_control SET staffing=1")

    def test_unrelated_turn_does_not_advance_cycle_or_hide_it_from_aster(self):
        with store.database(self.path,write=True) as db:
            actor="engineering-team"
            at=submit(db,actor,NOW,packet(db,actor,NOW),[])
            self.assertEqual(at,NOW+3600)
            self.assertEqual(db.execute("SELECT count(*) FROM org_assessments").fetchone()[0],0)
            missing=packet(db,"coordinator",NOW)["review_exceptions"]
            self.assertIn(actor,[r["manager"] for r in missing["oldest"]])
            who=packet(db,"engineering",NOW)["review_cycle"]["reports"]
            self.assertGreater(next(r for r in who if r["id"]==actor)["coverage"]["still_open"],0)
        with store.database(self.path,write=True) as db:
            submit(db,actor,at,packet(db,actor,at),[])
            notices=db.execute("SELECT peer_id FROM org_events WHERE title='Review needs follow-up'").fetchall()
            self.assertEqual(list(map(tuple,notices)),[("engineering",)])
            at+=3600
            packet2=packet(db,actor,at)
            self.assertEqual(packet2["review_cycle"]["due"],NOW)
            result=submit(db,actor,at,packet2,[assess(r) for r in packet2["review_cycle"]["reports"]])
            self.assertEqual(result,at+reviews.INTERVAL)
            self.assertNotIn(actor,[r["manager"] for r in packet(db,"coordinator",at)["review_exceptions"]["oldest"]])

    def test_manager_replacement_preserves_overdue_review_for_all_reports(self):
        with store.database(self.path,write=True) as db:
            previous=packet(db,"protocol",NOW)
            submit(db,"protocol",NOW,previous,[])
            successor=store.retire(db,NOW+3,store.member(db,"protocol"),"Transfer the team",True,owner=True)
        with store.database(self.path,write=True) as db:
            self.assertEqual(store.member(db,successor)["review_at"],NOW)
            self.assertIn(successor,[g["manager"] for g in reviews._exceptions(db,"coordinator",NOW+4)])
            fresh=packet(db,successor,NOW+4)["review_cycle"]
            self.assertEqual(fresh["remaining"],4)
            self.assertEqual(fresh["due"],NOW)
            self.assertEqual(previous["review_cycle"]["remaining"],fresh["remaining"])

    def test_failed_turn_leaves_the_original_due_time(self):
        with store.database(self.path,write=True) as db:
            reviews.defer(db,"engineering",NOW,NOW+900)
            self.assertEqual(packet(db,"engineering",NOW+900)["review_cycle"]["due"],NOW)

    def test_assessment_is_bound_to_person_and_observed_work(self):
        with store.database(self.path,write=True) as db:
            c=packet(db,"engineering-team",NOW)
            a,b=c["review_cycle"]["reports"][:2]
            db.execute("UPDATE org_minds SET turns=turns+1 WHERE id=?",(a["id"],))
            submit(db,"engineering-team",NOW,c,[assess(a),dict(assess(a),member_id=b["id"])])
            self.assertEqual(db.execute("SELECT count(*) FROM org_assessments").fetchone()[0],0)

    def test_distinct_performance_evidence_carries_across_restart_without_self_awards(self):
        with store.database(self.path,write=True) as db:
            actor="engineering-team"
            person=store.member(db,"engineering-tools")
            previous=0
            for code in ("return 4 / data['count']", "return 4 / data['count'] if data['count'] else None"):
                spec=org_work.prepare(dict(kind="program",title="Scale",body="Handle empty counts.",
                    fixture='{"count":0}',code=code,revision_of=previous),{})
                previous=org_work.save(db,NOW,person,spec,[])
                growth.capture(db,person,NOW,{},previous,None,"",None)
            before=growth.baseline(db,person)[0]
            growth._record(db,NOW,person["id"],"verified","404","Missing task","Unsubstantiated")
            c=packet(db,actor,NOW)
            report=next(r for r in c["review_cycle"]["reports"] if r["id"]==person["id"])
            proof=report["milestone"]
            self.assertEqual(report["proof"]["kind"],"repair")
            self.assertEqual(report["proof"]["calculation"]["failed_work"],1)
            self.assertFalse(reviews._advance(db,person,person["id"],NOW,proof,"Self approval"))
            submit(db,actor,NOW,c,[assess(report,"advance")])
            self.assertEqual(reviews.level(db,person["id"]),before+1)
            self.assertFalse(reviews._advance(db,person,actor,NOW,proof,"Duplicate"))
        with store.database(self.path) as db:
            self.assertEqual(growth.baseline(db,store.member(db,person["id"]))[0],before+1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_advances").fetchone()[0],1)

    def test_expert_hire_changes_the_floor_and_replacement_starts_fresh(self):
        with store.database(self.path,write=True) as db:
            who=store.member(db,"engineering-team")
            change=proposal("hire",rank="expert",role="Dev toolchain compiler reviewer")
            runtime._decision(db,NOW,who,change,packet(db,who["id"],NOW))
            ident=db.execute("SELECT id FROM org_members WHERE role=?",(change["role"],)).fetchone()[0]
            self.assertEqual(growth.baseline(db,store.member(db,ident))[0],2)
            self.assertEqual(reviews.level(db,ident),2)
            successor=store.retire(db,NOW+1,store.member(db,ident),"New scope.",True)
            self.assertEqual(reviews.level(db,successor),0)

    def test_no_progress_rotates_long_teams_without_penalizing_them(self):
        with store.database(self.path,write=True) as db:
            actor="engineering-team"
            for i in range(5):
                store.hire(db,NOW,store.member(db,actor),"staff",role=f"Catalog analyst {i}")
            c=packet(db,actor,NOW)
            reports=c["review_cycle"]["reports"]
            self.assertEqual(len(reports),reviews.BATCH)
            when=submit(db,actor,NOW,c,[])
            older={r["id"] for r in reports}
            later={r["id"] for r in packet(db,actor,when)["review_cycle"]["reports"]}
            self.assertTrue(later-older)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='coach'").fetchone())
