"""Accounting for explicit prior reservations and late provider receipts; no hosted admission."""
from tests import historical_session_fixture as historical_sessions
from studio import org_sessions as tasks, org_store as store
from tests.historical_workspace_fixture import History

FIELD="Investigación 北"


class HistoricalBudgets(History):
    def setUp(self):
        super().setUp()
        with store.database(self.path,write=True) as db:
            historical_sessions.install(db,include_workflow=False)
            db.execute("UPDATE org_session_policy SET revision=1,key_revision=1,model='historical-fixture',daily=100")

    def seed(self, key=1, *, actor="rpc", sector="engineering", state="completed", cents=20, spent=7,
             peak=7, started=None, updated=None):
        with store.database(self.path,write=True) as db:
            now=self.now
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(%s,1,%s,%s,'historical-fixture','completed') RETURNING id""",(actor,now,now+60)).fetchone()[0]
            db.execute("""INSERT INTO org_sessions(id,turn,actor,sector,model,nonce,epoch,revision,title,kind,brief,
                helpers,cents,created,updated,state,event_id,session,started,spent,peak_cents)
                VALUES(%s,%s,%s,%s,'historical-fixture',%s,1,1,'Prior review','review','Historical review',%s,%s,
                %s,%s,%s,0,%s,%s,%s,%s)""",(key,turn,actor,sector,"nonce-"+str(key),0,cents,now,
                now if updated is None else updated,state,"provider-"+str(key),now if started is None else started,spent,peak))

    def overview(self, now=None):
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            return historical_sessions.overview(db,self.now if now is None else now)

    def test_archived_native_plan_cold_reads_leave_original_charges_intact(self):
        self.seed()
        before=self.overview()
        revision=self.path.revision()
        self.assertEqual(before["team_caps"],{})
        for _ in range(2):
            self.restart()
            with store.database(self.path) as db:
                self.assertEqual(tasks.policy(db)["revision"],1)
                self.assertEqual(historical_sessions.reserved(db,self.now),20)
                self.assertEqual(historical_sessions.overview(db,self.now)["teams"]["engineering"]["reported"],7)
            self.assertEqual(self.overview(),before)
            self.assertEqual(self.path.revision(),revision)

    def test_late_peak_survives_stop_restart_without_moving_answer_or_extending_on_echo(self):
        self.seed(state="failed",updated=self.now+20)
        with store.database(self.path,write=True) as db:
            row=db.execute("SELECT id,nonce,session FROM org_sessions WHERE id=1").fetchone()
            historical_sessions.record_peak(db,self.now+30,row,"wrong-provider",99)
            self.assertEqual(db.execute("SELECT peak_cents FROM org_sessions").fetchone()[0],7)
            historical_sessions.record_peak(db,self.now+40,row,row["session"],30)
            historical_sessions.record_peak(db,self.now+50,row,row["session"],30)
            self.assertEqual(tuple(db.execute("SELECT spent,peak_cents,peak_at,updated,state FROM org_sessions").fetchone()),
                             (7,30,self.now+40,self.now+20,"failed"))
        self.stop(); self.restart()
        self.assertEqual(self.overview(self.now+store.DAY+39)["reserved"],30)
        self.assertEqual(self.overview(self.now+store.DAY+40)["reserved"],0)

    def test_overrun_followed_by_unknown_never_becomes_a_zero_cost(self):
        self.seed(state="unresolved",spent=None,peak=27)
        snapshot=self.overview(self.now+store.DAY*2)
        self.assertEqual(snapshot["reserved"],27)
        line=snapshot["teams"]["engineering"]
        self.assertEqual((line["unknown"],line["reported"]),(1,None))

    def test_original_charge_stays_with_departed_department(self):
        self.seed(sector=FIELD)
        self.update("UPDATE org_members SET sector='Renamed' WHERE sector='engineering'")
        self.restart()
        prior=self.overview()["teams"][FIELD]
        self.assertEqual((prior["reported"],prior["reserved"]),(7,20))
        self.assertEqual(self.overview()["teams"]["Renamed"]["reserved"],0)
