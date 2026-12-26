"""Current native manual public-case evidence; no central social account or send."""
from unittest import TestCase
from studio import org_cases, org_store
from tests.native_pg_fixture import native_workspace


class CurrentPublicCase(TestCase):
    def test_exact_native_source_identity_draft_and_observed_reply(self):
        with native_workspace("founder",now=100) as workspace:
            question="https://github.com/example/repo/issues/3"
            reply=question+"#issuecomment-41"
            message="The source is checked."
            with org_store.database(workspace,write=True) as db:
                args=dict(action="case_create",approved=True,url=question,title="Public question",
                          lead_id="coordinator",due_at=200,call_budget=2,criteria="Check source",
                          next_action="Read public issue",request_id="fixture")
                result=org_cases.act(db,104,args)
                self.assertEqual(org_cases.act(db,104,args),result)
                key=result["case_id"]
                draft=dict(action="case_update",case_id=key,revision=1,operation="draft",
                           draft=message,evidence="https://github.com/example/repo")
                self.assertEqual(org_cases.act(db,105,draft)["revision"],2)
                verify=dict(action="case_update",case_id=key,revision=2,operation="verify",
                            url=question,reply_url=reply,approved=True,observed=message)
                with self.assertRaises(ValueError):
                    org_cases.act(db,106,dict(verify,reply_url="https://github.com/other/repo/issues/3#issuecomment-41"))
                self.assertEqual(db.execute("SELECT count(*) FROM org_case_sources").fetchone()[0],1)
                uncertain=org_cases.act(db,106,dict(verify,observed="Different public text"))
                self.assertEqual(uncertain["revision"],3)
                self.assertEqual(db.execute("SELECT count(*) FROM org_case_sources").fetchone()[0],1)
                confirmed=org_cases.act(db,107,dict(verify,revision=3))
                self.assertEqual(confirmed["revision"],4)
                with self.assertRaises(org_store.Conflict):
                    org_cases.act(db,108,dict(verify,revision=4))
            with org_store.database(workspace) as db:
                self.assertEqual([tuple(r) for r in db.execute("SELECT kind,url FROM org_case_sources ORDER BY ordinal")],
                                 [("question",question),("reply",reply)])
                self.assertEqual(db.execute("SELECT status FROM org_cases WHERE id=%s",(key,)).fetchone()[0],"answered")
                self.assertFalse(db.table_exists("org_public_accounts"))
