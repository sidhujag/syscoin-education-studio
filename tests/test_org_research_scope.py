"""Current owner controls over an explicitly retained scope."""
from unittest import TestCase

from studio import org_research, org_store as store
from tests import org_quality_fixture as q
from tests import seeded_roster


NAMES=["Red","Blue","Green","Amber"]
T=q.NOW


class CurrentScopeControls(TestCase):
    """Current owner decisions on retained explicit records; no hosted admission."""

    def test_owner_cannot_start_hosted_scope_and_can_only_amend_exact_retained_version(self):
        from types import SimpleNamespace
        from studio import organization
        from tests.native_pg_fixture import reopen_workspace
        workspace=seeded_roster.init(self,now=T)
        def act(decision,operation,**fields):
            with store.database(workspace) as db:
                version=store.settings(db)["version"]
            data=dict(action="research_scope",decision=decision,member_id=q.AUTHOR,
                      request_id=operation,version=version,**fields)
            return organization.act(SimpleNamespace(db_path=workspace),data,now=T+1)

        with self.assertRaises(ValueError):
            act("assign","fresh-hosted")
        with store.database(workspace,write=True) as db:
            self.assertFalse(db.table_exists("org_research_scopes"))
            self.assertFalse(db.table_exists("org_sessions"))
            org_research.install(db,scope_only=True)
            actor=store.member(db,q.AUTHOR)
            scope=db.execute("""INSERT INTO org_research_scopes(actor,sector,origin,revision,open,notes)
                VALUES(%s,%s,'owner',1,1,'[]') RETURNING id""",
                (q.AUTHOR,actor["sector"])).fetchone()[0]
            db.execute("""INSERT INTO org_research_versions(scope,revision,decision,reviewer,decided,reason,
                title,brief,criterion,subjects,trial_rule,trial_approved)
                VALUES(%s,1,'assign','owner',%s,'',%s,%s,%s,%s,'null',0)""",
                (scope,T,q.TASK["title"],q.BRIEF,q.CRITERION,store.compact(NAMES)))
        with store.database(workspace) as db:
            old,=org_research.board(db,T)
            self.assertEqual(old["subjects"],NAMES)
            self.assertEqual(old["scope_revision"],1)
            self.assertIn("no managed worker",old["waiting"])
        change=dict(scope_id=scope,scope_revision=1,reason="Evaluate only the oldest client.",
                    subjects=["Blue"])
        with self.assertRaises(store.Conflict):
            act("confirm","invalid-confirm",**change)
        with self.assertRaises(store.Conflict):
            act("amend","invalid-narrow",brief=q.BRIEF,criterion=q.CRITERION,**change)
        amended=act("amend","new-scope",brief="Check Blue in isolation.",
                    criterion="Give one sourced finding for Blue.",**change)
        self.assertEqual(amended["scope_revision"],2)
        with self.assertRaises(store.Conflict):
            act("decline","stale-close",scope_id=scope,scope_revision=1,reason="Stale tab")
        cold=reopen_workspace(self,workspace)
        with store.database(cold) as db:
            current,=org_research.board(db,T+2)
            self.assertEqual((current["scope_revision"],current["subjects"]),(2,["Blue"]))
            self.assertEqual(db.execute("SELECT subjects FROM org_research_versions WHERE scope=%s AND revision=1",
                                        (scope,)).fetchone()[0],store.compact(NAMES))
            self.assertFalse(db.table_exists("org_sessions"))
            self.assertFalse(db.table_exists("org_quality"))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        act("decline","current-close",scope_id=scope,scope_revision=2,reason="Close the retained scope.")
        with store.database(cold) as db:
            self.assertEqual(org_research.board(db,T+2),[])
            self.assertEqual(db.execute("SELECT count(*) FROM org_research_versions WHERE scope=%s",
                                        (scope,)).fetchone()[0],3)
