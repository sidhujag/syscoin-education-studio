"""Current appearance renderer reservations, using native signed, offline fixtures."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_appearance_render as rendering, org_store as store, agent_arrival, agent_appearance
from studio.agent_store import digest, encode
from tests import test_appearance
from tests.native_pg_metrics import measure_reads

VOICES=['free','reserved-ready','reserved-pending','raw','other-voice','wrong-rev','pending-card','left-voice','foreign-voice','retired-voice','raw-priority','ignored-priority','blocked-voice']
RESERVED={'reserved-ready','reserved-pending','raw','raw-priority','blocked-voice'}
CONTROL_NAMES=['ready','pending-job','raw','other-provider','wrong-rev','nonreserved','left','foreign','retired','raw-priority','blocked']

def seed(db, team):
    # Existing accepted before-placement state is allowed and reserves an
    # image even before an agent gets a seat. Synthetic scale rows carry no
    # provider authority or credentials.
    names=[f'render-fixture-{i}' for i in range(128)]+CONTROL_NAMES
    rows={r[1]:r[0] for r in db.execute("""INSERT INTO org_arrivals(batch,state,name,role,region,identity,public_key,
        reference,invite_hash,expires,submitted)
        SELECT %s,'submitted',n,'Research','Global',md5('renderer-id:'||n),
            encode(sha256(convert_to('renderer-key:'||n,'UTF8')),'hex'),
            md5('renderer-ref:'||n),md5('renderer-invite:'||n),%s,%s
        FROM unnest(%s::text[]) s(n) RETURNING id,name""",(team.batch,team.now+store.DAY,team.now,names))}
    db.execute("""INSERT INTO org_arrival_appearance(applicant,revision,proposer,asset,sha256,size,rights,media,state)
        SELECT id,1,id,encode(sha256(convert_to('renderer-asset:'||name,'UTF8')),'hex'),
            encode(sha256(convert_to('renderer-image:'||name,'UTF8')),'hex'),1,'synthetic','{}','accepted'
        FROM org_arrivals WHERE id=ANY(%s::bigint[])""",(list(rows.values()),))
    # Raw identity, provider namespace, ready override, pending/blocked
    # reservation, exact revision mismatch and current raw priority.
    def raw(name,voice,provider='anam'):
        db.execute("UPDATE org_arrival_appearance SET media=%s WHERE applicant=%s",
            (encode(dict(provider=provider,avatar_id='avatar-'+name,voice_id=voice,avatar_model='cara-4.1-express')),rows[name]))
    raw('raw','raw')
    raw('other-provider','other-voice','other-renderer')
    raw('raw-priority','raw-priority')
    raw('left','left-voice')
    raw('foreign','foreign-voice')
    raw('retired','retired-voice')
    db.execute("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
        personality,interests,created_at,active,retired_at)
        VALUES('renderer-former','coordinator','studio','staff','Former renderer','Research',
        'Global','','',%s,0,%s)""",(team.now,team.now))
    db.execute("UPDATE org_arrivals SET state='placed',member='renderer-former' WHERE id=%s",(rows['retired'],))
    db.execute("UPDATE org_arrival_appearance SET state='active' WHERE applicant=%s",(rows['retired'],))
    db.execute("UPDATE org_arrivals SET state='left' WHERE id=%s",(rows['left'],))
    db.execute("UPDATE org_arrivals SET batch='synthetic-other-batch' WHERE id=%s",(rows['foreign'],))
    db.execute("UPDATE org_arrival_appearance SET state='pending' WHERE applicant=%s",(rows['nonreserved'],))
    db.execute("UPDATE org_arrival_appearance SET revision=2 WHERE applicant=%s",(rows['wrong-rev'],))
    def job(name,voice,state,revision=1):
        app=rows[name]
        row=db.execute("SELECT asset,sha256 FROM org_arrival_appearance WHERE applicant=%s",(app,)).fetchone()
        operator=db.execute("SELECT public_key FROM org_arrivals WHERE id=%s",(app,)).fetchone()[0]
        policy=dict(id='synthetic-policy',operator=operator,organization='synthetic-organization',
            voices=[voice],models=['cara-4.1-express'],scope='worker',limit=3,expires=team.now+600)
        choice=rendering.option(policy,voice,policy['models'][0],1)
        db.execute("""INSERT INTO org_arrival_render_jobs(applicant,revision,asset,sha256,grant_id,request,name,state,
            next_at,avatar,pixels) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (app,revision,row['asset'],row['sha256'],policy['id'],encode(choice),'fixture-'+name,state,
            team.now,'12345678-1234-1234-1234-123456789abc' if state=='ready' else '',
            digest(name) if state=='ready' else ''))
    for name,voice,state in [('ready','reserved-ready','ready'),('pending-job','reserved-pending','requested'),
        ('wrong-rev','wrong-rev','requested'),('nonreserved','pending-card','ready'),
        ('raw-priority','ignored-priority','requested'),('blocked','blocked-voice','blocked')]:
        job(name,voice,state)
    return rows


class ReservedMedia(TestCase):
    def test_current_reservations_are_joined_by_exact_revision(self):
        f=test_appearance.Appearance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        team=f.team
        f.place()
        f.worker_voice()
        f.declare(policy=dict(id="own-policy",operator=agent_arrival.public_key(f.staff),
            organization="own-organization",voices=VOICES,models=["cara-4.1-express"],
            scope="worker",limit=3,expires=team.now+600))
        candidate=f.client.propose(f.first,rights="synthetic",previous=0)
        other=team.submit("Reviewed other")
        team.call(team.decision("reviewed-other"))
        other_id=agent_arrival.call(other,"status",{},team.exchange)["id"]
        face=agent_appearance.Client(other,team.exchange).propose(f.second,rights="synthetic",previous=0)
        self.assertEqual(f.aster.review(face,application=other_id,decision="accept")["state"],"active")
        with team.db() as db:
            rows=seed(db,team)
            db.execute("ANALYZE org_arrivals, org_arrival_appearance, org_arrival_render_jobs")
        def target(db):
            return db.execute("SELECT * FROM org_arrivals WHERE id=%s",(f.application,)).fetchone()

        with store.database(team.path) as db:
            with measure_reads() as work:
                media=list(rendering._reserved_media(db,target(db)))
            # The current target lookup plus the installed-table checks and
            # exact revision join must not grow with the 128 known reservations.
            self.assertLessEqual(len(work.statements),4)
            self.assertFalse(any("SELECT * FROM org_arrival_render_jobs WHERE applicant=" in q
                                 for q in work.statements))
            pairs={row["voice_id"]:row for row in media}
            self.assertEqual(len(pairs),len(media))
            self.assertEqual(set(pairs),RESERVED|{"other-voice"})
            self.assertEqual(pairs["reserved-ready"],dict(avatar_id="12345678-1234-1234-1234-123456789abc",
                voice_id="reserved-ready",avatar_model="cara-4.1-express"))
            self.assertEqual(pairs["reserved-pending"]["provider"],"anam")
            self.assertEqual(pairs["raw-priority"]["avatar_id"],"avatar-raw-priority")
            self.assertTrue(rendering._media_conflict(db,target(db),dict(provider="anam",
                avatar_id="12345678-1234-1234-1234-123456789abc")))
            self.assertFalse(rendering._media_conflict(db,target(db),dict(provider="anam",voice_id="wrong-rev")))
            self.assertFalse(rendering._media_conflict(db,target(db),dict(provider="anam",voice_id="other-voice")))

        with patch.object(f.assets,"read",side_effect=AssertionError("Queue opened image bytes")):
            offer=next(r for r in f.aster.candidates()["candidates"] if r["application"]==f.application)
        self.assertEqual([row["voice_id"] for row in offer["render_options"]],[v for v in VOICES if v not in RESERVED])
        choice=next(row for row in offer["render_options"] if row["voice_id"]=="free")
        self.assertEqual(f.aster.review(candidate,application=f.application,decision="accept",
                                       renderer=choice)["state"],"accepted")
        # A new exact conflicting reservation before local dispatch must hold,
        # while the target's own current reservation cannot conflict with itself.
        with store.database(team.path) as db:
            self.assertFalse(rendering._media_conflict(db,target(db),choice))
        with team.db() as db:
            db.execute("UPDATE org_arrival_appearance SET media=%s WHERE applicant=%s",
                (encode(dict(provider="anam",avatar_id="other-face",voice_id="free")),rows["render-fixture-0"]))
        self.assertEqual(f.client._call("render-next",revision=candidate["revision"])["action"],"hold")
        with team.db() as db:
            self.assertEqual(db.execute("SELECT charged FROM org_arrival_render_jobs WHERE applicant=%s",
                (f.application,)).fetchone()[0],0)
            db.execute("UPDATE org_arrivals SET state='left' WHERE id=%s",(rows["render-fixture-0"],))
        with store.database(team.path,write=True,scoped=True) as db:
            self.assertTrue(db.scoped)
            self.assertCountEqual(list(rendering._reserved_media(db,target(db))),media)
            self.assertFalse(rendering._media_conflict(db,target(db),choice))
        # A missing optional job relation must preserve only the original raw
        # identities. The synthetic DDL is rolled back before fixture cleanup.
        with team.db() as db, db.transaction(force_rollback=True):
            db.execute("DROP TABLE org_arrival_render_jobs")
            self.assertEqual({row["voice_id"] for row in rendering._reserved_media(db,target(db))},
                             {"raw","raw-priority","other-voice"})
        with store.database(team.path) as db:
            self.assertEqual(db.execute("SELECT coalesce(sum(charged),0) FROM org_arrival_render_jobs").fetchone()[0],0)
