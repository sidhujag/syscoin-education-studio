"""A current exact title lookup with no literal terms needs no body tokenization."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_agent_library, org_knowledge, org_library_view
from studio.agent_resources import Client
from tests.peer_workspace import peer_workspace


class PublicTitles(TestCase):
    def _titles(self, postgres=False):
        w = self.enterContext(peer_workspace(postgres=postgres))
        body = "Ordinary public label checks for the weekly release. Café notes. " * 20

        def publish(db, title, content=body, **audience):
            return org_knowledge.remember(db, sector="engineering", kind="note", title=title,
                                          body=content, source="Public log", now=w.now,
                                          **(audience or dict(shared=True)))

        with w.db(write=True) as db:
            exact = publish(db, "HTTPS")
            punctuation = publish(db, "—", "Public example.")
            stopword = publish(db, "The", "Public example.")
            body_only = publish(db, "Build notes", "HTTPS in the body only. "+body)
            matches = [publish(db, f"HTTPS reference {i}") for i in range(24)]
            private = publish(db, "HTTPS", "Unshared example.", member_id=w.members[1], shared=False)
            withdrawn = publish(db, "HTTPS", "Earlier public revision.")
            org_knowledge.withdraw(db, withdrawn, now=w.now)

        with w.db() as db:
            db.execute("PRAGMA query_only=ON")
            for query, first in (("HTTPS", exact), ("—", punctuation), ("the", stopword)):
                with (patch.object(org_agent_library, "_projected_terms", wraps=org_agent_library._projected_terms) as terms,
                      patch.object(org_agent_library, "_item", wraps=org_agent_library._item) as screens):
                    page = org_library_view.page(db, w.now, search=query, kind="note")
                self.assertEqual(page["items"][0]["key"], f"knowledge:{first}")
                self.assertEqual(screens.call_count, 28)
                if query == "HTTPS":
                    self.assertEqual(page["total"], len(matches)+1)
                    self.assertTrue(page["before"])
                    more = org_library_view.page(db, w.now, search=query, kind="note", before=page["before"])
                    ids = [row["key"] for row in page["items"]+more["items"]]
                    self.assertCountEqual(ids, [f"knowledge:{key}" for key in [exact,*matches]])
                    for key in (body_only, private, withdrawn):
                        self.assertNotIn(f"knowledge:{key}", ids)
                self.assertEqual(terms.call_count, 0)

            # A genuine lexical query must still see body words and use the
            # unchanged scoring path, while a blank browse needs no terms.
            with patch.object(org_agent_library, "_projected_terms", wraps=org_agent_library._projected_terms) as terms:
                page = org_library_view.page(db, w.now, search="label", kind="note")
            self.assertEqual(page["total"], 26)
            self.assertGreater(terms.call_count, 0)
            with patch.object(org_agent_library, "_projected_terms", wraps=org_agent_library._projected_terms) as terms:
                self.assertEqual(org_library_view.page(db, w.now, kind="note")["total"], 28)
            terms.assert_not_called()

        # The signed current exact public-title selection remains independently
        # scoped; do not broaden it to the owner's partial title matches.
        reader = Client(w.reopen(0), w.transport)
        grant = reader.catalog()["resources"]["knowledge"]
        signed = reader.knowledge(query="HTTPS", grant=grant, purpose="Find the public protocol reference.")
        self.assertEqual([row["id"] for row in signed["notes"]], [exact])

    def test_empty_literal_title_query(self):
        self._titles()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_empty_literal_title_query_postgres(self):
        self._titles(postgres=True)
