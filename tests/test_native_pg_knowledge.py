"""Shared-memory behavior on the actual disposable native workspace."""
from unittest import TestCase

from studio import org_knowledge as knowledge, org_store, org_team_plan
from tests.native_pg_fixture import native_workspace


class NativeKnowledgeTest(TestCase):
    def test_lexical_visibility_exact_unicode_title_retry_and_withdrawal(self):
        with native_workspace() as workspace:
            with org_store.database(workspace, write=True) as db:
                org_team_plan.replace(db,[dict(name="engineering",purpose="Synthetic shelf.")],initial=True)
                def note(title, **options):
                    fields = dict(sector="engineering", kind="note", title=title,
                                  body="Bridge proof", source="Synthetic fixture", now=1)
                    return knowledge.remember(db, **(fields | options))
                public = note("Proof Ö")
                self.assertEqual(public, note("Proof Ö"))
                hidden = note("Proof Ö private", member_id="bob", kind="core")
                group = note("Bridge policy", group_id="lead")
                db.execute("INSERT INTO org_inherited_groups VALUES (%s,%s,%s,0)",
                           ("engineering", "alice", "lead"))
            with org_store.database(workspace) as db:
                scope = dict(sector="engineering", member_id="alice", group_ids=())
                result = knowledge.search(db, "“PROOF Ö”", rank_titles=True, **scope)
                self.assertEqual(result[0]["id"], public)
                self.assertTrue(knowledge.visible(db, [group], **scope))
                self.assertFalse(knowledge.visible(db, [hidden], **scope))
            with org_store.database(workspace, write=True) as db:
                db.execute("DELETE FROM org_inherited_groups WHERE holder_id=%s", ("alice",))
                replacement = knowledge.supersede(db, public, title="Proof updated",
                    body="New evidence", source="Synthetic fixture", now=2)
                knowledge.depends_on(db, hidden, [replacement])
                self.assertTrue(knowledge.withdraw(db, replacement, now=3))
            with org_store.database(workspace) as db:
                self.assertFalse(knowledge.visible(db, [group], **scope))
                self.assertFalse(knowledge.visible(db, [replacement], **scope))
                self.assertFalse(knowledge.visible(db, [hidden], sector="engineering",
                                                  member_id="bob", group_ids=()))
