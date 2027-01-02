"""Two synthetic personal stores, an in-process signed board, and no providers."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_history, agent_peer_tools, agent_peer_work, agent_peers
from studio import agent_resources, agent_wasm, app_knowledge as app, app_mcp, org_apps, org_arrivals, org_library_view
from studio import org_peer_resources as resources, org_peers, org_shared_work, org_store as store
from studio.agent_store import digest, encode
from studio.app_native import Context
from tests import peer_reviews
from tests.native_pg_metrics import advance_fixture_identity
from tests.native_signed_checks import measured, assert_read_only, unvalidated_fks
from tests.peer_workspace import peer_workspace
from tests.test_agent_peer_tools import BLIND, TRAIN, USE, echo
from tests.test_peer_records import evidence, need, recipe


class Knowledge(TestCase):
    def setUp(self):
        self.start(deny_network=True)

    def start(self, *, deny_network):
        if deny_network:
            for method in ("socket.socket.connect", "socket.getaddrinfo"):
                self.enterContext(patch(method, side_effect=AssertionError("Offline only")))
        self.w = self.enterContext(peer_workspace())
        self.sharing(True)
        self.a, self.b = [agent_peers.Client(agent, self.w.transport) for agent in self.w.agents]
        self.grants = [client.sync()["grant"] for client in (self.a, self.b)]
        self.target = self.a.publish(need(), grant=self.grants[0], operation="post-request")["id"]

    def sharing(self, on):
        with self.w.db(write=True) as db:
            org_shared_work.change(db, self.w.now, self.w.goal, on)

    def tools(self, index):
        with self.w.db() as db:
            member = self.w.members[index]
            row = db.execute("SELECT * FROM org_arrivals WHERE member=%s ORDER BY id DESC", (member,)).fetchone()
            c = Context(db, self.w.now, member, row=row)
            return {tool.name: tool for tool in app.APP.offer(c)}

    def owner(self, name, **args):
        with self.w.db() as db:
            c = Context(db, self.w.now, "owner")
            return next(t for t in app.APP.offer(c) if t.name == name).handler(c, args).data

    def call(self, index, name, request="request-0000000001", *, rollback=False, **args):
        # Exercise the handler with an actual signed domain packet. The Apps
        # ingress additionally checks that packet against its outer signature.
        agent = self.w.reopen(index)
        tool = self.tools(index)[name]
        if tool.channel == "reference-search":
            packet = agent_arrival._request(agent, "history", agent_history.selector(args["query"]), "")
        else:
            client = agent_peers.Client(agent, self.w.transport)
            data = dict(args, action=tool.command, operator=client._tag)
            if tool.operation:
                data["operation"] = request
            packet = agent_arrival._request(agent, tool.channel, data, "")
        with self.w.db(write=True) as db:
            row, fields, _, _ = org_arrivals.application(db, packet)
            self.assertEqual(org_arrivals._state(db, row), "placed")
            signed = agent_history.verify_intent(packet)[1] if tool.channel == "reference-search" else packet
            c = Context(db, self.w.now, row["member"], row=row, signed=signed, request_id=request)
            result = tool.handler(c, args)
            db.execute("UPDATE org_arrivals SET serial=%s WHERE id=%s", (fields["serial"], row["id"]))
            if rollback:
                raise InterruptedError()
            return result.data

    def count(self, table):
        with self.w.db() as db:
            return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def publish(self, item, request="publish-000000001"):
        result = self.call(0, "publish_method", request, grant=self.grants[0], item=item)
        if item.get("format") == "tool":
            with self.w.db(write=True) as db:
                peer_reviews.review(db, self.w.now, result["id"])
        return result

    def acquire(self, target, request="acquire-000000001", purpose="Check a build label."):
        return self.call(1, "acquire_tool", request, grant=self.grants[1], target=target, purpose=purpose)

    def test_same_current_public_key_private_selector_and_no_artifact_in_search(self):
        target = self.publish(dict(recipe(self.target), format="tool", artifact=echo()))["id"]
        key = f"tool:{target}"
        with patch.object(org_peers.Board, "fetch", side_effect=AssertionError("No fetch")), \
                patch.object(agent_wasm, "run", side_effect=AssertionError("No execution")):
            card, = self.owner("search", query=key)["items"]
            detail = self.owner("open_reference", query=key)
            query = detail["citation"]
            result = self.call(1, "search", query=query)
            item, = result["tools"]
            self.assertEqual(item["key"], card["key"])
            self.assertEqual((item["title"], item["target"], item["version"]),
                             (detail["title"], self.target, detail["revision"]))
            self.assertEqual(self.call(1, "search", query=query), result)
            earlier = self.b._send(agent_history.selector(query), channel="history")["library"]
            self.assertEqual(item.pop("status"), detail["status"])
            self.assertEqual(item.pop("task_key"), detail["task_key"])
            item.pop("key")
            self.assertEqual(earlier, result)
        self.assertNotIn("(module", encode([card, detail, result]))
        self.assertEqual(self.count("org_peer_use"), 2)
        with self.w.db() as db:
            for row in db.execute("SELECT id,request FROM org_peer_use"):
                self.assertNotIn(query, row["request"])
                self.assertEqual(set(json.loads(row["request"])["data"]), {"selector", "purpose"})
                record = resources.inspect(db, self.w.now, None, row["id"])
                agent_resources.verify(record, workspace=self.b.workspace, event=row["id"])

    def test_signed_reference_scope_uses_selected_current_people(self):
        from studio import org_knowledge, org_peer_access, org_roster
        with self.w.db(write=True) as db:
            info=dict(sector="engineering",kind="note",title="Amber manual",source="Handbook",now=self.w.now)
            public=org_knowledge.remember(db,shared=True,body="Choose chapter six.",**info)
            private=org_knowledge.remember(db,member_id=self.w.members[1],body="Private exception.",**info)
        method=self.publish(recipe(self.target),request="method-scope")["id"]
        tool=self.publish(dict(recipe(self.target),format="tool",artifact=echo()),request="tool-scope")["id"]
        queries=(f"knowledge:{public}",f"knowledge:{private}","knowledge:9223372036854775807",
                 f"method:{method}",f"tool:{tool}")
        def read(query):
            reply=self.b._send(agent_history.selector(query),channel="history")
            return reply["library"],reply.get("binding")
        expected=[read(query) for query in queries]
        self.assertEqual([row["id"] for row in expected[0][0]["notes"]],[public])
        self.assertFalse(expected[1][0]["notes"])
        self.assertFalse(expected[2][0]["notes"])
        self.assertEqual([row["id"] for row in expected[3][0]["contributions"]],[method])
        self.assertEqual([row["id"] for row in expected[4][0]["tools"]],[tool])
        with self.w.db(write=True) as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"reference-worker-{i:05d}" for i in range(100)]
            db.executemany(org_roster._INSERT,((actor,"coordinator" if i==0 else actors[(i-1)//16],
                "studio","manager" if i*16+1<len(actors) else "staff",
                f"Unrelated worker {i}","Reviewer","Global","","",self.w.now)
                for i,actor in enumerate(actors)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,placed) VALUES(%s,'placed',%s,%s,%s,%s,'fixture',%s,%s)""",
                ((self.w.batch,actor,f"{i+10000:064x}",f"{i+20000:064x}",f"{i+30000:032x}",
                  self.w.now+3600,self.w.now) for i,actor in enumerate(actors)))
        for query,prior in zip(queries,expected):
            with patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as full, \
                    patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as project:
                actual=read(query)
            self.assertEqual(actual,prior)
            full.assert_not_called()
            self.assertTrue(project.call_args_list)
            for call in project.call_args_list:
                selected=call.args[1]
                self.assertFalse(set(actors)&set(selected))

    def test_public_owner_navigation_uses_existing_cursors_and_denies_guests(self):
        for i in range(9):
            self.a.publish(dict(recipe(self.target), title=f"Label guide {i}"),
                           grant=self.grants[0], operation=f"put-{i}")
        with self.w.db() as db:
            original = org_library_view.page(db, self.w.now, kind="writing", search="label")
            self.assertEqual(list(app.APP.offer(Context(db, self.w.now, "human-noaccess"))), [])
        first = self.owner("search", query="label", kind="writing")
        second = self.owner("search", query="label", kind="writing", before=first["before"])
        self.assertEqual(first["items"] + second["items"], original["items"])
        self.assertEqual(len(original["items"]), 9)
        self.assertTrue(all(row["key"].startswith("method:") for row in original["items"]))
        self.assertFalse(second["before"])
        self.assertRaises(store.Conflict, self.owner, "search", query="other", before=first["before"])
        self.sharing(False)
        self.assertFalse(self.tools(0))
        self.assertRaises(store.Conflict, self.owner, "open_reference", query=first["items"][0]["key"])

    def pending_requests(self):
        self.w.service.apps = self.w.service.swarm.org_apps = org_apps.Hub(native=(app.APP,))
        from types import SimpleNamespace
        from studio import cloud_apps, organization
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: self.w.now)))
        with self.w.db() as db:
            version = store.settings(db)["version"]
        event = organization.act(self.w.service.swarm, dict(action="message", member_id=self.w.members[1],
            body="Which public requests are open?", version=version, request_id=agent_apps.request_id()),
            now=self.w.now)["event_id"]
        worker = self.w.reopen(1)
        inbox = agent_arrival.call(worker, "poll", {}, self.w.transport)["result"]
        message = next(m for m in inbox["messages"] if m["id"] == event)
        client = agent_apps.Client(worker, self.w.transport, owner_dm=message)
        entry, = client.catalog(app.APP.id)["items"]
        tool = client.describe(entry, client.tools(entry, "opportunities")["items"][0])
        def page(**args):
            request = agent_apps.request_id()
            reply = client.call(entry, tool, args, request_id=request)
            proof = dict(app=app.APP.id, revision=entry["revision"], request_id=request, approval=tool["approval"])
            client.check_answer([proof])
            return reply["data"], proof
        return client, page

    def test_public_request_checks_include_empty_pages_and_ignore_unrelated_records(self):
        client, read = self.pending_requests()
        first, proof = read()
        self.assertEqual(len(first["items"]), 1)
        self.a.publish(recipe(self.target), grant=self.grants[0], operation="guide")
        client.check_answer([proof])
        self.a.withdraw(self.target, reason="Done", grant=self.grants[0], operation="remove")
        with self.assertRaises(ValueError):
            client.check_answer([proof])
        empty, proof = read()
        self.assertEqual(empty["items"], [])
        self.a.publish(dict(need(), title="Next"), grant=self.grants[0], operation="new")
        with self.assertRaises(ValueError):
            client.check_answer([proof])

    def test_later_page_rechecks_the_original_selector_and_lease(self):
        key = self.a.publish(need(exclusive=True), grant=self.grants[0], operation="exclusive")["id"]
        for i in range(16):
            self.a.publish(dict(need(), title=f"Review {i}"), grant=self.grants[0], operation=f"request-{i}")
        self.call(1, "claim", grant=self.grants[1], target=key, seconds=45)
        client, read = self.pending_requests()
        first, early = read()
        self.assertTrue(first["before"])
        later, proof = read(before=first["before"])
        self.assertEqual(later["items"][0]["state"], "claimed")
        self.a.publish(dict(need(), title="Newest"), grant=self.grants[0], operation="next")
        client.check_answer([proof])
        with self.assertRaises(ValueError):
            client.check_answer([early])
        self.w.now += 46
        with self.assertRaises(ValueError):
            client.check_answer([proof])

    def test_reserve_release_commit_rollback_and_lost_confirmation(self):
        target = self.a.publish(need(exclusive=True), grant=self.grants[0], operation="exclusive")["id"]
        offers = self.call(1, "opportunities")
        self.assertTrue(any(r["id"] == target and r["exclusive"] for r in offers["items"]))
        select = dict(grant=offers["grant"], target=target, seconds=45)
        request = "reservation-0000001"
        self.assertRaises(InterruptedError, self.call, 1, "claim", request, rollback=True, **select)
        self.assertEqual(self.count("org_peer_claims"), 0)
        read = dict(operation=request, checksum=digest(dict(action="claim", operation=request, **select)))
        self.assertFalse(self.call(1, "method_receipt", **read)["committed"])
        claim = self.call(1, "claim", request, **select)
        self.assertEqual(claim, self.b.claim(operation=request, **select))
        self.assertEqual(self.call(1, "method_receipt", **read)["result"], claim)
        self.assertFalse(self.call(0, "method_receipt", **read)["committed"])
        self.assertRaises(store.Conflict, self.call, 1, "method_receipt", operation=request, checksum=digest("wrong"))
        self.assertEqual(self.count("org_peer_claims"), 1)
        self.assertRaises(store.Conflict, self.publish, recipe(target))
        leave = dict(grant=offers["grant"], target=target, lease=claim["lease"])
        ended = self.b.release(operation="release-00000001", **leave)
        self.assertEqual(self.call(1, "release", "release-00000001", **leave), ended)
        self.assertEqual(self.call(1, "claim", request, **select), dict(id=target, state="ended"))
        self.assertEqual(self.count("org_peer_claims"), 0)
        self.assertEqual(self.count("org_peer_writes"), 4)
        self.assertEqual(self.call(1, "method_receipt", **read)["result"], dict(id=target, state="ended"))

    def test_cross_client_publish_replay_live_evidence_and_withdrawal(self):
        item = recipe(self.target)
        response = self.publish(item)
        target = response["id"]
        key = f"method:{target}"
        self.assertEqual(self.a.publish(item, operation="publish-000000001", grant=self.grants[0]), response)
        self.assertRaises(store.Conflict, self.publish, dict(item, body="Changed"))
        self.assertEqual(self.count("org_peer_entries"), 2)
        self.assertRaises(ValueError, self.call, 0, "report_evidence", "self-00000000001",
                          grant=self.grants[0], item=evidence(target, "pass", "old"))
        report = evidence(target, "pass", "first")
        args = dict(item=report, grant=self.grants[1])
        saved = self.b.publish(operation="report-000000001", **args)
        self.assertEqual(self.call(1, "report_evidence", "report-000000001", **args), saved)
        self.assertEqual(self.owner("open_reference", query=key)["status"], "checked")
        self.assertRaises(store.Conflict, self.call, 1, "report_evidence", "new-000000000001",
                          grant=self.grants[1], item=evidence(target, "used", "next", validation=digest("wrong")))
        use = evidence(target, "used", "next", validation=report["receipt"])
        self.call(1, "report_evidence", "use-000000000001", grant=self.grants[1], item=use)
        self.assertEqual(self.owner("open_reference", query=key)["status"], "proven")
        self.assertRaises(store.Conflict, self.call, 1, "withdraw", "remove-000000001",
                          grant=self.grants[1], target=target)
        self.call(1, "withdraw", "remove-000000001", grant=self.grants[1], target=saved["id"])
        self.assertEqual(self.owner("open_reference", query=key)["status"], "untested")
        remove = dict(grant=self.grants[0], target=target, reason="Retired")
        result = self.call(0, "withdraw", "retire-000000001", **remove)
        self.assertEqual(self.a.withdraw(operation="retire-000000001", **remove), result)
        self.assertRaises(store.Conflict, self.owner, "open_reference", query=key)
        self.assertFalse(self.call(1, "search", query=key)["contributions"])

    def test_acquire_once_revalidate_after_hold_and_separate_previous_route(self):
        target = self.publish(dict(recipe(self.target), format="tool", artifact=echo()))["id"]
        baseline = self.b.fetch(target, grant=self.grants[1], purpose="Read the public method.")
        self.assertEqual(self.acquire(target), baseline)
        self.assertEqual(self.acquire(target), baseline)
        board = dict(action="fetch", target=target, purpose="Check a build label.",
                     operation="acquire-000000001", grant=self.grants[1])
        self.assertEqual(self.b._send(board), baseline)
        self.assertEqual(self.count("org_peer_use"), 2)
        with self.assertRaisesRegex(store.Conflict, "Check the tool or skill"):
            self.acquire(target, purpose="Changed request.")
        with self.w.db(write=True) as db:
            row = resources.inspect(db, self.w.now, None, 2)
            agent_resources.verify(row, workspace=self.b.workspace, event=2)
            resources.restrict(db, None, self.w.now, 2, "pause", "Recheck access.")
        self.assertNotIn("acquire_tool", self.tools(1))
        self.assertFalse(self.call(1, "search", query=f"tool:{target}")["tools"])
        with self.w.db(write=True) as db:
            resources.restrict(db, None, self.w.now, 2, "restore", "Approved again.", restore=True)
        self.assertRaises(store.Conflict, self.acquire, target)
        self.assertEqual(self.acquire(target, request="fresh-0000000001"), baseline)
        self.a.withdraw(target, grant=self.grants[0], operation="stop")
        self.assertRaises(store.Conflict, self.acquire, target, request="fresh-0000000001")

    def test_private_team_methods_do_not_enter_the_public_library(self):
        target = self.a.publish(need(audience="team"), grant=self.grants[0], operation="team")["id"]
        item = dict(recipe(target), format="tool", artifact=echo())
        self.assertRaises(store.Conflict, self.publish, item)
        ref = self.a.publish(item, grant=self.grants[0], operation="team-only")["id"]
        self.assertNotIn(target, [r["id"] for r in self.call(0, "opportunities")["items"]])
        self.assertFalse(self.call(0, "search", query=f"tool:{ref}")["tools"])
        self.assertFalse(self.owner("search", query=f"tool:{ref}")["items"])
        self.assertRaises(store.Conflict, self.acquire, ref)

    def invoke(self, index, name, request=None, *, lose=False, **args):
        def transport(packet):
            reply = self.w.transport(packet)
            if lose and packet["data"]["action"] == "call":
                raise TimeoutError()
            return reply
        self.w.service.apps = self.w.service.swarm.org_apps = org_apps.Hub(native=(app.APP,))
        agent = self.w.reopen(index)
        with agent.store() as db:
            transport.studio_origin = agent_arrival._link(db)["origin"]
        client = agent_apps.Client(agent, transport)
        catalog, = client.catalog(app.APP.id)["items"]
        item, = client.tools(catalog, name)["items"][:1]
        self.assertEqual(item["name"], name)
        self.assertNotIn("inputSchema", item)
        self.assertIn("inputSchema", client.describe(catalog, item))
        return client.call(catalog, item, args, request_id=request or agent_apps.request_id())

    def test_signed_publish_schema_matches_supported_artifact_contract(self):
        try:
            from httpx2 import HTTPStatusError
        except ImportError:
            from httpx import HTTPStatusError
        self.w.service.apps = self.w.service.swarm.org_apps = org_apps.Hub(native=(app.APP,))
        client = agent_apps.Client(self.w.reopen(0), self.w.transport)
        profile, = client.catalog(app.APP.id)["items"]
        listing = next(t for t in client.tools(profile)["items"] if t["name"] == "publish_method")
        detail = client.describe(profile, listing)
        self.assertEqual(detail["version"], listing["version"])
        artifact = detail["inputSchema"]["properties"]["item"]["properties"]["artifact"]["oneOf"][0]["properties"]
        for direction in ("input", "output"):
            self.assertEqual(artifact["contract"]["properties"][direction]["enum"], list(agent_wasm.TYPES))
        self.assertEqual(artifact["abi"]["const"], agent_wasm.ABI)
        self.assertEqual(artifact["runtime"]["const"], "wasmtime==" + agent_wasm.ENGINE)
        self.assertEqual(artifact["source"]["maxLength"], agent_wasm.LIMITS["source_bytes"])

        item = dict(recipe(self.target), format="tool", artifact=echo())
        args = dict(grant=self.grants[0], item=item)
        for kind in agent_wasm.TYPES:
            # Specifying any supported type is permitted; this doesn't run the program.
            candidate = echo(kind)
            agent_peer_tools.validate(candidate)
            app_mcp._validate(detail, dict(args, item=dict(item, artifact=candidate)))
        for candidate in (dict(echo(), contract=dict(input="number", output="string")),
                          dict(echo(), contract=dict(input="string", output="decimal")),
                          dict(echo(), abi="studio.wasm.utf8.v2"),
                          dict(echo(), runtime="wasmtime==50.0.0")):
            with self.subTest(contract=candidate["contract"], abi=candidate["abi"], runtime=candidate["runtime"]):
                bad = dict(args, item=dict(item, artifact=candidate))
                self.assertRaises(ValueError, agent_peer_tools.validate, candidate)
                self.assertRaises(app_mcp.Rejected, app_mcp._validate, detail, bad)
                with patch.object(org_peers.Board, "add", side_effect=AssertionError("Invalid schema reached the board")) as add:
                    self.assertRaises((ValueError, HTTPStatusError), client.call, profile, detail, bad,
                                      request_id=agent_apps.request_id())
                    add.assert_not_called()
        # A valid tool and the older artifact-free recipe still use ordinary signed publication.
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Never execute on posting")):
            before = self.count("org_peer_entries")
            valid = client.call(profile, detail, args, request_id=agent_apps.request_id())
            legacy = client.call(profile, detail, dict(args, item=recipe(self.target)), request_id=agent_apps.request_id())
            self.assertEqual((valid["state"], valid["data"]["state"], legacy["state"]),
                             ("succeeded", "pending", "succeeded"))
            self.assertEqual(self.count("org_peer_entries"), before + 2)

    def test_exact_native_reservations(self):
        self._exact_native_reservations()

    def _exact_native_reservations(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from studio import cloud_apps
        # Actual independent signed peer operations and full native Apps ingress.
        w=self.w
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: w.now)))
        def root(title,exclusive=True):
            return self.a.publish(dict(need(exclusive=exclusive),title=title),grant=self.grants[0],operation="request-"+title)["id"]
        keys=[root(f"reserve-{i}") for i in range(6)]
        archive=root("archive",False)
        output=self.a.publish(recipe(archive),grant=self.grants[0],operation="archive-output")["id"]
        self.a.close(archive,grant=self.grants[0],operation="archive-close")
        def bounded(fn):
            database=store.database;work=[]
            @contextmanager
            def observed(path,write=False,**options):
                with database(path,write=write,**options) as db:
                    with measured(db,work=work):
                        yield db
            with patch.object(store,"database",observed):
                result=fn()
            self.assertTrue(work)
            return result,sum(work)
        def counters():
            return self.count("org_peer_writes"),self.count("org_coord_events"),self.count("org_coord_audience")
        def claim(index,*,recovered=False):
            target=keys[index];request=f"native-reservation-{index:04}"
            args=dict(target=target,grant=self.grants[1],seconds=45)
            if recovered:
                original=self.b.claim(operation=request,**args)
                counts=counters()
            result,cost=bounded(lambda:self.invoke(1,"claim",request,**args))
            live=result["data"]
            self.assertEqual(live,self.b.claim(operation=request,**args))
            if recovered:
                self.assertEqual(live,original)
                self.assertEqual(counters(),counts)
            return live,cost
        def release(index,live):
            return bounded(lambda:self.invoke(1,"release",f"native-release-{index:04}",target=keys[index],grant=self.grants[1],lease=live["lease"]))
        first,small_claim=claim(0)
        recovered,small_recover=claim(1,recovered=True)
        ended,small_release=release(0,first)
        self.assertEqual(ended["data"],dict(id=keys[0],state="open"))
        with w.db(write=True) as db:
            # A genuine neighboring closed root and output, not a new worker run.
            entry=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(archive,)).fetchone())
            contribution=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=%s",(output,)).fetchone())
            base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            n=6000
            fields=",".join(entry);values=",".join("%("+k+")s" for k in entry)
            sql="INSERT INTO org_peer_entries("+fields+") VALUES("+values+")"
            db.executemany(sql,(dict(entry,id=base+i) for i in range(1,n+1)))
            db.executemany(sql,(dict(contribution,id=base+n+i,target=base+i) for i in range(1,n+1)))
            # Refresh only the archive workload. Replanning unrelated roster
            # tables here would compare different statistics across the two claims.
            db.execute("ANALYZE org_peer_entries")
            advance_fixture_identity(db,"org_peer_entries")
            self.assertFalse(unvalidated_fks(db))
        fresh,cost=claim(2)
        self.assertLess(cost,small_claim+500)
        native,cost=claim(3,recovered=True)
        self.assertLess(cost,small_recover+500)
        ended,cost=release(2,fresh)
        self.assertEqual(ended["data"],dict(id=keys[2],state="open"))
        self.assertLess(cost,small_release+500)
        counts=counters()
        args=dict(target=keys[2],grant=self.grants[1],seconds=45)
        request="native-reservation-0002"
        op=dict(action="claim",operation=request,**args)
        proof=dict(operation=request,checksum=digest(op))
        self.assertEqual(self.b._send(op),dict(id=keys[2],state="claimed",until=fresh["until"]))
        self.assertEqual(self.invoke(1,"method_receipt",**proof)["data"]["result"],dict(id=keys[2],state="ended"))
        self.assertEqual(counters(),counts)
        self.assertEqual(self.call(1,"claim",request,**args),dict(id=keys[2],state="ended"))
        self.assertEqual(counters(),counts)
        # Rollback is not a receipt or a coordination event. Lost app response
        # after real commit recovers the same exact current domain lease.
        args=dict(target=keys[4],grant=self.grants[1],seconds=45)
        request="native-reservation-0004"
        self.assertRaises(InterruptedError,self.call,1,"claim",request,rollback=True,**args)
        self.assertEqual(counters(),counts)
        self.assertRaises(TimeoutError,self.invoke,1,"claim",request,lose=True,**args)
        current=self.invoke(1,"claim",request,**args)
        self.assertNotIn("data",current)
        proof=dict(operation=request,checksum=digest(dict(action="claim",operation=request,**args)))
        live=self.invoke(1,"method_receipt",**proof)["data"]["result"]
        self.assertEqual(live,self.b.claim(operation=request,**args))
        self.assertFalse(self.invoke(0,"method_receipt",**proof)["data"]["committed"])
        self.assertEqual(counters(),(counts[0]+1,counts[1]+1,counts[2]+2))
        w.now=live["until"]+1
        replacement=self.a.claim(keys[4],grant=self.grants[0],operation="replacement",seconds=300)
        self.assertNotEqual(replacement["lease"],live["lease"])
        stale=self.call(1,"method_receipt",**proof)["result"]
        self.assertEqual(stale,dict(id=keys[4],state="ended"))
        self.assertEqual(self.b.reconcile(request),{k:v for k,v in live.items() if k!="lease"})
        with w.db() as db:
            saved=db.execute("SELECT result FROM org_peer_writes WHERE operation=%s",(request,)).fetchone()[0]
            self.assertEqual(json.loads(saved),live)
            self.assertEqual(db.execute("SELECT lease FROM org_peer_claims WHERE entry=%s",(keys[4],)).fetchone()[0],replacement["lease"])

    def test_lost_apps_reply_recovers_only_the_exact_live_reservation(self):
        target = self.a.publish(need(exclusive=True), grant=self.grants[0], operation="exclusive")["id"]
        grant = self.invoke(1, "opportunities")["data"]["grant"]
        selection = dict(grant=grant, target=target, seconds=300)
        request = "reservation-0000001"
        self.assertRaises(TimeoutError, self.invoke, 1, "claim", request, lose=True, **selection)
        retry = self.invoke(1, "claim", request, **selection)
        self.assertEqual(retry["state"], "succeeded")
        self.assertNotIn("data", retry)
        read = dict(operation=request, checksum=digest(dict(action="claim", operation=request, **selection)))
        saved = self.invoke(1, "method_receipt", **read)["data"]["result"]
        self.assertEqual(saved, self.b.claim(operation=request, **selection))
        self.assertFalse(self.invoke(0, "method_receipt", **read)["data"]["committed"])
        self.invoke(1, "release", grant=grant, target=target, lease=saved["lease"])
        ended = self.invoke(1, "method_receipt", **read)["data"]["result"]
        self.assertEqual(ended, dict(id=target, state="ended"))
        self.assertEqual(self.count("org_peer_claims"), 0)
        self.assertEqual(self.count("org_peer_writes"), 4)

    def test_actual_personal_learning_blind_check_and_fresh_use(self):
        author, reader = self.w.agents
        goal = self.a.sync()["goal"]
        with author.store(write=True) as db:
            args = dict(objective=goal, now=self.w.now, request_id="learn")
            learned = agent_peer_tools.create(db, author.actor, TRAIN, name="Build tag",
                                             purpose="Extract the first label", **args)
            artifact = agent_peer_tools.share(db, author.actor, learned["id"], learned["version"], now=self.w.now)
        item = dict(recipe(self.target), title="Build tag", format="tool", artifact=artifact)
        target = self.invoke(0, "publish_method", item=item, grant=self.grants[0])["data"]["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, target, peer_reviews.LABELS)
        selected, = self.invoke(1, "search", query="Build tag")["data"]["tools"]
        self.assertEqual(selected["id"], target)
        public = dict(grant=self.grants[1], target=target, purpose="Check a build label.")
        request = "acquire-000000001"
        current = self.invoke(1, "acquire_tool", request, **public)["data"]
        self.assertNotIn("data", self.invoke(1, "acquire_tool", request, **public))
        # Two reference grants and one distinct acquisition.
        self.assertEqual(self.count("org_peer_use"), 3)
        self.assertEqual(current["record"]["fingerprint"], agent_peer_tools.fingerprint(current["artifact"]))
        with reader.store(write=True) as db:
            binding = agent_peer_work._link(db)
            args = dict(objective=goal, now=self.w.now)
            check = agent_peer_tools.evaluate(db, reader.actor, current["artifact"], BLIND, request_id="check", **args)
            self.assertEqual((check["ok"], check["passed"]), (True, 2))
        def commitment(value):
            return digest([binding, goal, target, value])
        def post(result, receipt, sample, **fields):
            proof = dict(evidence(target, result, "local"), receipt=commitment(receipt["receipt_id"]),
                         sample=commitment(digest(sample)), cost_micros=receipt["cost_micros"], **fields)
            self.invoke(1, "report_evidence", "evidence-00000-" + result, grant=self.grants[1], item=proof)
        post("pass", check, BLIND)
        self.assertRaises(store.Conflict, self.acquire, target)
        updated = self.invoke(1, "acquire_tool", **public)["data"]
        self.assertEqual(updated["validation"], commitment(check["receipt_id"]))
        with self.w.reopen(1).store(write=True) as db:
            run = agent_peer_tools.run(db, reader.actor, updated["artifact"], USE, request_id="fresh", **args)
            self.assertTrue(run["fresh"])
            self.assertEqual(run["value"], "tested")
            self.assertEqual(agent_peer_tools.run(db, reader.actor, artifact, USE, request_id="fresh", **args), run)
        post("used", run, USE, validation=commitment(run["validation_ref"]))
        current = self.owner("open_reference", query=f"tool:{target}")
        self.assertEqual((current["checks"], current["uses"], current["status"]), (1, 1, "proven"))
        self.assertNotIn(USE, encode(current))
        self.assertNotIn("gamma", encode(current))

    def test_excluded_guide_examples_cannot_displace_an_eligible_search_hit(self):
        from studio import org_guides
        from tests.independent_fixtures import CARD
        with self.w.db(write=True) as db:
            who = store.member(db, self.w.members[0])
            # Seven newer excluded results fill the page plus its lookahead.
            examples = ["Verify both builds."] + ["Keep the report confidential."] * 6 + ["Consult Work #17."]
            for i, example in enumerate(examples):
                fields = dict(CARD, title=f"Release packaging {i}", id=0, revision=0, source_note=0,
                              action="share_studio", example=example)
                result = org_guides.apply(db, who, {}, dict(guide=fields), self.w.now)
                self.assertIn("Shared", result)
            excluded = db.execute("SELECT id,revision FROM org_guides WHERE author=%s AND title=%s",
                                  (who["id"], fields["title"])).fetchone()
        page = self.call(1, "search", query="Release packaging")
        # Public starter guides can also use the word "release" in an example.
        guide, = [item for item in page["guides"] if item["key"].startswith("guide:")]
        self.assertEqual((guide["title"], guide["example"]), ("Release packaging 0", "Verify both builds."))
        self.assertEqual(self.call(1, "search", query=guide["key"])["guides"], [guide])
        self.assertNotIn("confidential", json.dumps(page))
        self.assertNotIn("Consult Work #", json.dumps(page))
        key = f"guide:{excluded['id']}:{excluded['revision']}"
        self.assertFalse(self.call(1, "search", query=key).get("guides"))

    def test_shared_notes_supersession_starter_guides_and_private_exclusion(self):
        from studio import org_knowledge
        with self.w.db(write=True) as db:
            info = dict(sector="engineering", kind="note", title="Amber manual", source="Handbook", now=self.w.now)
            public = org_knowledge.remember(db, shared=True, body="Choose chapter six.", **info)
            private = org_knowledge.remember(db, member_id=self.w.members[1], body="Private exception.", **info)
        rows = self.call(1, "search", query="Amber manual")["notes"]
        key = f"knowledge:{public}"
        self.assertEqual([r["key"] for r in rows], [key])
        self.assertFalse(self.call(1, "search", query=f"knowledge:{private}")["notes"])
        self.assertEqual(self.owner("open_reference", query=key)["body"], rows[0]["body"])
        with self.w.db(write=True) as db:
            org_knowledge.supersede(db, public, title="Amber manual", body="Choose chapter seven.",
                                     source="Handbook", now=self.w.now)
        self.assertFalse(self.call(1, "search", query=key)["notes"])
        self.assertRaises(store.Conflict, self.owner, "open_reference", query=key)
        updated, = self.call(1, "search", query="Amber manual")["notes"]
        self.assertEqual(updated["body"], "Choose chapter seven.")
        starter = next(r for r in self.owner("search", kind="guide")["items"] if r["key"].startswith("starter:"))
        guide, = self.call(1, "search", query=starter["key"])["guides"]
        self.assertEqual((guide["title"], guide["key"]), (starter["title"], starter["key"]))

    def test_withdrawn_objection_and_replacement_have_distinct_versions(self):
        first = self.publish(recipe(self.target))["id"]
        wrong = evidence(first, "fail", "failure")
        ref = self.call(1, "report_evidence", "challenge-0000001", grant=self.grants[1], item=wrong)["id"]
        self.call(1, "withdraw", "retire-challenge", grant=self.grants[1], target=ref)
        current = self.owner("open_reference", query=f"method:{first}")
        self.assertEqual((current["status"], current["evidence"]), ("contested", []))
        item = recipe(self.target, replaces=first)
        self.assertRaises(ValueError, self.call, 1, "publish_method", "wrong-0000000001",
                          grant=self.grants[1], item=item)
        replacement = self.publish(item, request="replace-00000001")["id"]
        self.assertFalse(self.call(1, "search", query=f"method:{first}")["contributions"])
        updated, = self.call(1, "search", query=f"method:{replacement}")["contributions"]
        self.assertEqual((updated["status"], updated["version"]), ("untested", 2))
        self.assertEqual(self.count("org_peer_proofs"), 1)

    def test_large_payload_stays_on_original_transfer_without_an_extra_use(self):
        artifact = echo()
        artifact["source"] = artifact["source"][:-1] + "(;" + "a" * 22_000 + ";))"
        row = dict(recipe(self.target), format="tool", artifact=artifact)
        target = self.a.publish(row, grant=self.grants[0], operation="legacy")["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, target)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Never execute on transfer")):
            self.assertRaises(store.Conflict, self.acquire, target)
            original = self.b.fetch(target, grant=self.grants[1], purpose="Check the method.")
        self.assertEqual(original["artifact"], artifact)
        self.assertEqual(self.count("org_peer_use"), 1)

    def test_metadata_only_and_ten_thousand_unrelated_tasks(self):
        import re
        item = dict(recipe(self.target), format="tool", artifact=echo())
        target = self.publish(item)["id"]
        key=f"tool:{target}"
        def inspect():
            work,sql=[],[]
            # Native standalone snapshot is server-enforced read only.
            with self.w.db() as db, measured(db,work=work,sql=sql):
                c = Context(db, self.w.now, "owner")
                offered = {t.name: t for t in app.offer(c)}
                result = offered["search"].handler(c, {"query": "first error"}).data
                self.assertEqual(result["items"][0]["key"], key)
                opened=offered["open_reference"].handler(c, {"query": key}).data
                self.assertEqual(opened["key"], key)
                actor = self.w.members[1]
                row = db.execute("SELECT * FROM org_arrivals WHERE member=%s", (actor,)).fetchone()
                worker = Context(db, self.w.now, actor, row=row)
                with patch.object(org_peers, "Board", side_effect=AssertionError("Metadata only")):
                    items = [tool.describe() for tool in app.offer(worker)]
                    self.assertTrue(any(t["name"] == "acquire_tool" for t in items))
                    self.assertNotIn(item["title"], encode(items))
            assert_read_only(sql)
            self.assertFalse(any(re.search(r"\b(?:org_peer_artifacts|org_peer_task_events)\b",q,re.I)
                                 for q in sql),sql)
            self.assertTrue(work)
            return (result,opened,items),sum(work)
        small,small_cost=inspect()
        with self.w.db(write=True) as db:
            db.execute("""INSERT INTO org_peer_entries(goal,actor,seat,name,created,kind,target,audience,circle,details,state,title_key)
                SELECT goal,actor,seat,name,created,kind,target,audience,circle,details,state,title_key
                FROM org_peer_entries CROSS JOIN generate_series(1,10000) WHERE id=%s""", (self.target,))
            db.execute("ANALYZE")
        large,large_cost=inspect()
        self.assertEqual(large,small)
        self.assertLess(large_cost,small_cost+500)
        with patch.object(org_peers.org_peer_tasks, "attach", side_effect=AssertionError("No task scan")):
            self.assertEqual(self.call(1, "search", query=key)["tools"][0]["id"], target)
            self.assertEqual(self.acquire(target)["artifact"], echo())


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL.")
class UnguardedNativeReservations(TestCase):
    def test_exact_native_reservations_unguarded(self):
        fixture = Knowledge()
        self.addCleanup(fixture.doCleanups)
        fixture.start(deny_network=False)
        fixture._exact_native_reservations()
