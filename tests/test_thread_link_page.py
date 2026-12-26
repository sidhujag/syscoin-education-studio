"""The owner's current conversation link directory stops parsing at page overflow."""
import os
from types import MethodType, SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import cloud, cloud_identity, cloud_thread_files as library, organization, org_store
from tests.peer_workspace import peer_workspace


class LinkPage(TestCase):
    postgres = False

    def test_current_owner_link_window_stops_at_attachment_lookahead(self):
        w = self.enterContext(peer_workspace(postgres=self.postgres))
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: w.now)))
        if not hasattr(w.service, "handle"):
            w.service.handle = MethodType(cloud.Service.handle, w.service)
            w.service.owner_action = MethodType(cloud.Service.owner_action, w.service)
        w.service.identity = Mock()
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "owner@example.invalid", "owner", w.now+900, w.now+300)
        actor, other = w.members

        def message(i):
            return (f"See https://example.invalid/guide/{i}. "
                    "[Check](https://example.invalid/wiki/Title_(part)). "
                    "https://例子.invalid/紹介 https://example.invalid/wiki/Title_(part)")

        def post(text, op):
            with w.db() as db:
                version = org_store.settings(db)["version"]
            return organization.act(w.service.swarm, dict(action="message", member_id=actor,
                body=text, request_id=op, version=version), now=w.now)["event_id"]

        def seed(texts):
            # The actual current owner message writer in one setup transaction;
            # every entry has the normal validated body, thread and sender.
            with w.db(write=True) as db:
                ctl = org_store.settings(db)
                return [organization._modify(db, ctl, dict(action="message", member_id=actor,
                    body=text), w.now)["event_id"] for text in texts]

        def page(before=0, *, member=actor, status=200, calls=None):
            url = f"/api/studio?op=thread_files&member=dm:{member}&category=links"
            if before:
                url += f"&before={before}"
            with patch.object(library, "_links", wraps=library._links) as parse:
                response = w._http.get(url, headers={"X-Studio-Request":"1", "Origin":w.service.config.origin})
            self.assertEqual(response.status_code, status, response.text)
            if calls is not None:
                self.assertEqual(parse.call_count, calls)
            if status == 200:
                result = response.json()
                self.assertTrue(all("body" not in row for row in result["items"]))
                return result

        def ids(result):
            return [r["id"] for r in result["items"]]

        first = post("参见https://example.invalid/guide。 詳細はhttps://example.invalid/wiki/Title_(part)。 "
                     "Literal nothttps://example.invalid/not and pkg+https://example.invalid/no",
                     "first-owner-message")
        expected = ["https://example.invalid/guide", "https://example.invalid/wiki/Title_(part)"]
        opening = page(calls=1)
        self.assertEqual(ids(opening), [first])
        self.assertEqual(opening["items"][0]["links"], expected)
        sparse = seed(message(i) if i in (4, 83, 157) else "Plain note."
                      for i in range(library._SCAN))
        mixed = seed(message(i) if i%3 == 0 else "Plain note." for i in range(library._SCAN))
        dense = seed(message(i) for i in range(library._SCAN+1))
        held = post("https://held.example.invalid/source", "held-owner-message")
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)", (held,w.now+5))

        def state():
            with w.db() as db:
                return (db.execute("SELECT sum(unread) FROM org_events").fetchone()[0],
                        db.execute("SELECT count(*) FROM org_chat_seen").fetchone()[0],
                        tuple(db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname")),
                        w.workspace.revision())
        before = state()
        first_page = page(calls=library._PAGE+1)
        self.assertEqual(ids(first_page), dense[-16:][::-1])
        self.assertEqual(first_page["before"], dense[-16])
        self.assertEqual(first_page["items"][0]["links"], [
            "https://example.invalid/guide/160", "https://example.invalid/wiki/Title_(part)",
            "https://例子.invalid/紹介"])
        self.assertNotIn(held, ids(first_page))
        next_page = page(first_page["before"], calls=library._PAGE+1)
        self.assertEqual(ids(next_page), dense[-32:-16][::-1])
        self.assertEqual(next_page["before"], dense[-32])
        # Empty messages do not count toward a full page; the first eligible
        # attachment beyond it, not the 160th event, establishes the cursor.
        mixed_page = page(dense[0], calls=49)
        self.assertEqual(ids(mixed_page), mixed[114:160:3][::-1])
        self.assertEqual(mixed_page["before"], mixed[114])
        sparse_page = page(mixed[0], calls=library._SCAN)
        self.assertEqual(ids(sparse_page), [sparse[157],sparse[83],sparse[4]])
        self.assertEqual(sparse_page["before"], sparse[0])
        tail = page(sparse_page["before"], calls=1)
        self.assertEqual(ids(tail), [first])
        self.assertEqual(tail["items"][0]["links"], expected)
        self.assertFalse(tail["before"])
        self.assertEqual(ids(page(member=other, calls=0)), [])
        self.assertEqual(state(), before)
        w.service.identity.validate.return_value = cloud_identity.Principal(
            "viewer@example.invalid", "viewer", w.now+900, w.now+300)
        page(status=403, calls=0)
        w.service.swarm.org_api_request.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use a disposable local PostgreSQL fixture.")
class PostgresLinkPage(LinkPage):
    postgres = True
