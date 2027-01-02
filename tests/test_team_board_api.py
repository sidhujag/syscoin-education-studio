"""Owner board over real portal HTTP, signed placements and disposable PostgreSQL."""
from unittest import TestCase
from unittest.mock import patch

from tests import shared_receipt_fixture as archived, test_cloud_people as people
from tests.borrowed_fixture import setup_fixture
from tests import historical_work_receipts
from studio import cloud, org_projects, org_store, org_work


API = people.API


class TeamBoardAPI(TestCase):
    def setUp(self):
        self.web = web = setup_fixture(self, people.Channels())
        self.owner = web.client
        self.path = web.service.swarm.db_path
        # Client calendar is deliberately behind the server, with a short
        # transition day. Only completed work should depend on these bounds.
        self.start = (web.fixture.now // org_store.DAY - 1) * org_store.DAY
        self.end = self.start + 23 * 3600
        self.url = API + f"team-board&start={self.start}&end={self.end}"

    def board(self, client=None, **changes):
        query = dict(op="team-board", start=self.start, end=self.end)
        query.update(changes)
        return self.web.ok((client or self.owner).get("/api/studio", params=query))

    def test_only_the_owner_discovers_and_reads_the_board(self):
        self.assertTrue(self.web.ok(self.owner.get(API+"session"))["team_board"])
        self.assertEqual(self.web.open().get(self.url).status_code, 401)
        viewer = self.web.open()
        self.web.login("reader", viewer)
        self.web.add()
        for client in (viewer, self.web.sign_in()):
            self.assertNotIn("team_board", self.web.ok(client.get(API+"session")))
            self.assertEqual(client.get(self.url).status_code, 403)
        self.assertEqual(self.owner.post(self.url, json={}).status_code, 404)
        self.assertEqual(self.owner.get(self.url, headers={"Origin":"https://other.example.org"}).status_code, 403)

    def test_strict_local_day_and_cursor_then_a_valid_refresh(self):
        for fields in ("", f"&start={self.start}", f"&end={self.end}", "&start=0&end=86400",
                       f"&start=0{self.start}&end={self.end}", f"&start={self.start}.0&end={self.end}",
                       f"&start={self.start}&end={self.start+3600}", f"&start={self.start}&end={self.start+172800}",
                       f"&start={self.end}&end={self.start}", f"&start={self.start}000&end={self.end}000"):
            with self.subTest(fields=fields):
                self.assertEqual(self.owner.get(API+"team-board"+fields).status_code, 400)
        for fields in ("&member=coordinator", "&role=owner", "&item=project:1", "&start=1", "&end=1",
                       "&lane=ready", "&before=a", "&lane=&before=", "&lane=working&before=bad",
                       "&lane=other&before=a", "&lane=ready&lane=ready&before=a",
                       "&working=bad", "&working=", "&ready=a&ready=b", "&decisions=bad",
                       "&lane=working&before=a&working=b"):
            with self.subTest(fields=fields):
                self.assertEqual(self.owner.get(self.url+fields).status_code, 400)
        for duration in (23, 24, 25):
            end = self.start + duration * 3600
            result = self.board(end=end)
            self.assertEqual((result["day_start"], result["day_end"]), (self.start, end))
            self.assertGreaterEqual(result["now"], self.web.fixture.now)
            self.assertEqual({lane["id"] for lane in result["lanes"]},
                             {"ready", "working", "attention", "review", "done"})
            self.assertFalse(any(lane["count"] for lane in result["lanes"]))

    def test_full_counts_boundary_and_paging_to_existing_worklog_details(self):
        with org_store.database(self.path, write=True) as db:
            manager = org_store.member(db, "coordinator")

            def project(title, at, state="active"):
                key = historical_work_receipts.seed_project_update(db, manager, at-1, dict(action="create", id=0, title=title,
                    body="Private project body", status="active", lead_id=self.web.engineering))
                work = None
                if state == "done":
                    spec = org_work.prepare(dict(kind="brief", title=title, body="Checked.",
                                                 revision_of=0, code=""), None)
                    work = org_work.save(db, at, manager, spec, [])
                historical_work_receipts.seed_project_update(db, manager, at, dict(action="update", id=key, title="",
                    body="Review update", status=state, lead_id=""), work)
                return f"project:{key}"

            active = {project(f"Guide {index}", self.start-1) for index in range(18)}
            done = {project(f"Closed {at}", at, "done") for at in (self.start, self.end-1)}
            project("Yesterday", self.start-1, "done")
            project("Tomorrow", self.end, "done")
        revision = self.path.revision()
        first = self.board()
        self.assertNotIn("Private project body", str(first))
        lanes = {lane["id"]:lane for lane in first["lanes"]}
        self.assertEqual({card["key"] for card in lanes["done"]["items"]}, done)
        lane = lanes["working"]
        self.assertEqual((lane["count"], len(lane["items"])), (18, 3))
        card = lane["items"][0]
        details = self.web.ok(self.owner.get(API+"worklog&item="+card["key"]))
        self.assertEqual(details["card"]["title"], card["title"])
        self.assertEqual(details["summary"], "Private project body")
        keys = [item["key"] for item in lane["items"]]
        cold = self.web.cold(self.owner)
        # A valid cursor cannot be applied to a different calendar window.
        crossed = dict(op="team-board", start=self.end, end=self.end+org_store.DAY,
                       lane="working", before=lane["before"])
        self.assertEqual(cold.get("/api/studio", params=crossed).status_code, 400)
        for size in (12, 3):
            self.assertTrue(lane["before"])
            refreshed = self.board(cold, working=lane["before"])
            self.assertEqual(refreshed["lanes"], first["lanes"])
            page = self.board(cold, lane="working", before=lane["before"])
            self.assertNotIn("decisions", page)
            lane, = page["lanes"]
            self.assertEqual(refreshed["expanded"], {"working":{k:v for k,v in lane.items() if k != "id"}})
            for person, name in page["names"].items():
                self.assertEqual(refreshed["names"][person], name)
            self.assertEqual((lane["id"], lane["count"], len(lane["items"])), ("working", 18, size))
            self.assertEqual(lane["offset"], len(keys))
            keys.extend(item["key"] for item in lane["items"])
        self.assertFalse(lane["before"])
        self.assertCountEqual(keys, active)
        self.assertEqual(self.path.revision(), revision)

    def test_current_decisions_are_read_only_and_follow_existing_resolution(self):
        with org_store.database(self.path, write=True) as db:
            for index in range(5):
                event = org_store.event(db, self.start, self.web.engineering, "owner",
                    "Review request", f"Check the private guide {index}?", attention=True)
                archived.direct(db, self.start, event)
        revision = self.path.revision()
        decisions = self.board()["decisions"]
        self.assertEqual((decisions["count"], len(decisions["items"])), (5, 3))
        more = self.board(lane="decisions", before=decisions["before"])
        self.assertEqual(self.board(decisions=decisions["before"])["expanded"]["decisions"], more["decisions"])
        self.assertEqual(self.owner.get(self.url+"&ready="+decisions["before"]).status_code, 400)
        self.assertEqual(more["lanes"], [])
        self.assertEqual(len(more["decisions"]["items"]), 2)
        item = decisions["items"][0]
        url = API + "briefing&item=decision:" + str(item["id"])
        detail = self.web.ok(self.owner.get(url))
        for key in ("id", "lead_id", "revision", "question"):
            self.assertEqual(item[key], detail[key])
        self.assertEqual(self.path.revision(), revision)
        self.web.owner_post("decision", event_id=item["id"], member_id=item["lead_id"],
            revision=item["revision"], work_id=detail["work_id"], work_version=detail["work_version"],
            body="Keep the guide internal.")
        self.assertEqual(self.owner.get(url).status_code, 409)
        refreshed = self.board()["decisions"]
        self.assertEqual(refreshed["count"], 4)
        self.assertNotIn(item["id"], [row["id"] for row in refreshed["items"]])

    def test_owner_tool_pages_share_one_read_and_do_not_grant_access_to_other_sessions(self):
        from tests.test_agent_peer_tools import echo
        from tests.test_peer_records import need, recipe, records
        from tests.test_peer_signoffs import CASES

        author = self.web.fixture.agents["engineering"].work
        reviewer = self.web.fixture.agents["coordinator"].work
        grant = author.sync()["grant"]
        for index in range(8):
            key = author.publish(need(), grant=grant, operation=f"need-{index}")["id"]
            tool = dict(recipe(key), title=f"Check {index}", format="tool", artifact=echo())
            entry = author.publish(tool, grant=grant, operation=f"tool-{index}")["id"]
            if index < 4:
                for step, args in (("evaluate",dict(cases=CASES)), ("approve",dict(reason="Tests passed."))):
                    view = reviewer.sync()
                    reviewer.review_tool(records(view)[entry], grant=view["grant"], decision=step,
                                         operation=f"{step}-{index}", **args)
        first = self.board()
        cursors = {name:first[name]["before"] for name in ("tool_reviews","approved_tools")}
        cold = self.web.cold(self.owner)
        viewer = self.web.open()
        self.web.login("reader", viewer)
        revision = self.path.revision()
        combined = self.board(cold, **cursors)
        for name, cursor in cursors.items():
            self.assertEqual(first[name]["count"],4)
            self.assertEqual(len(first[name]["items"]),3)
            page = self.board(lane=name,before=cursor)[name]
            self.assertEqual(page,combined["expanded"][name])
            self.assertEqual((page["offset"],len(page["items"])),(3,1))
            self.assertEqual(viewer.get(self.url+"&"+name+"="+cursor).status_code,403)
            self.assertEqual(self.owner.get(self.url+"&review="+cursor).status_code,400)
        self.assertEqual(self.path.revision(),revision)

    def test_team_lists_current_versions_once_and_work_keeps_records_and_history(self):
        from tests.test_agent_peer_tools import echo
        from tests.test_peer_records import need, recipe, records
        from tests.test_peer_signoffs import CASES

        author = self.web.fixture.agents["engineering"].work
        lead = self.web.fixture.agents["coordinator"].work
        grant = author.sync()["grant"]
        roots = [author.publish(need(), grant=grant, operation=f"step-{i}")["id"] for i in range(16)]
        method = author.publish(recipe(roots[0]), grant=grant, operation="guide")["id"]
        def share(i):
            tool = dict(recipe(roots[i]), title=f"Read log {i}", format="tool", artifact=echo())
            return author.publish(tool, grant=grant, operation=f"reader-{i}")["id"]
        def review(entry, step):
            snapshot = lead.sync()
            args = dict(cases=CASES) if step=="evaluate" else dict(reason="Reviewed the signed version.")
            lead.review_tool(records(snapshot)[entry], grant=snapshot["grant"], decision=step,
                             operation=f"review-{entry}-{step}", **args)

        current, pending, refused = share(1), share(2), share(3)
        review(current,"evaluate")
        review(current,"approve")
        review(refused,"reject")
        snapshot = self.board()
        self.assertEqual([i["key"] for i in snapshot["approved_tools"]["items"]], [f"peer:{current}:1"])
        self.assertEqual([i["key"] for i in snapshot["tool_reviews"]["items"]], [f"peer:{pending}:1"])
        # The owner Work filter cannot change the signed reviewer's board.
        self.assertIn(pending,records(lead.sync()))
        first = self.web.ok(self.owner.get(API+"peers"))
        self.assertEqual(len(first["records"]),16)
        self.assertEqual(first["before"],first["records"][-1]["id"])
        rest = self.web.ok(self.owner.get(API+"peers&before="+str(first["before"])))
        self.assertFalse(rest["before"])
        self.assertEqual([r["id"] for r in first["records"]+rest["records"]],
                         [refused,method,*reversed(roots)])
        self.assertEqual(first["counts"],rest["counts"])
        self.assertEqual(first["counts"]["open"],len(roots))

    def test_snapshot_and_exact_session_recheck_after_mid_read_logout(self):
        from studio import org_team_board
        original = org_team_board.read
        token = self.owner.cookies[cloud.SESSION]
        other = self.web.open()
        self.web.login(client=other)

        def revoke(db, *args, **kwargs):
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0], "repeatable read")
            # A separate pool commits the logout during the active snapshot.
            self.web.fixture.worker.identity.logout(token)
            return original(db, *args, **kwargs)

        with patch.object(org_team_board, "read", side_effect=revoke):
            result = self.owner.get(self.url)
        self.assertEqual(result.status_code, 401)
        self.assertNotIn("lanes", result.json())
        self.assertEqual(self.owner.get(API+"session").status_code, 401)
        self.assertIn("lanes", self.board(other))
