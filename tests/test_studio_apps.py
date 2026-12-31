"""One operation on owner, invited human and independent signed transports."""
from contextlib import closing, contextmanager
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_mcp, app_semantics, cloud, cloud_apps, cloud_assembly, cloud_briefing
from studio import cloud_identity, cloud_people, cloud_view, org_apps, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_org_people_chat


TOOL = dict(name="availability", title="Availability", version="abcd", description="Look up a seat.",
            inputSchema={"type":"object", "properties":{"floor":{"type":"integer"}}})
ANSWER = dict(summary="Room with three seats.", data={"seats":3, "times":["Monday","Tuesday"]})
GRANT = dict(invoke=[TOOL["name"]], present=[TOOL["name"]], subscribe=True)
REQ = "request_abcdefghijkl"
CALL = dict(action="call", request_id=REQ, tool=TOOL["name"], version=TOOL["version"], arguments={"floor":2})


def commit_identity(service, validate):
    """Use the fixture's ordinary session authority at the same commit boundary."""
    def current(token, expected, pg):
        return (validate(token)==expected and pg is service.swarm.db_path.pool.local.connection
                and not pg.autocommit)
    def owner(token, expected, pg, *, fresh=True):
        return (expected.role=="owner" and current(token,expected,pg)
                and (not fresh or validate(token,fresh=True)==expected))
    def human(token, expected, pg):
        return expected.role in ("participant","viewer") and current(token,expected,pg)
    return SimpleNamespace(validate=validate, confirm_owner_commit=owner, confirm_current_commit=human)


def reviewed_preference(api, target, token="owner", **changes):
    """An intentional current preference choice, never a stale replay."""
    item = next(a for a in api(dict(action="catalog"), token)["items"] if a["id"] == target["app"])
    return dict(action="preferences", **target, preference_stamp=item["preference_stamp"], **changes)


class Apps(TestCase):
    def setUp(self):
        self.room = room = setup_fixture(self,test_org_people_chat.HumanChat())
        self.p, self.service, self.agent = room.p, room.p.service, room.t.a
        self.service.pool = self.service.swarm.db_path.pool
        # Write test messages after the fixture's placement, even on earlier wall clocks.
        for module in (cloud_apps, cloud_people, cloud_briefing, cloud_view):
            self.enterContext(patch.object(module, "time", SimpleNamespace(time=lambda: self.p.now)))
        self.dest = dict(thread=room.thread, root=0)
        agent_arrival.call(self.agent, "status", {}, self.p.exchange)
        self.key = "agent:" + agent_arrival.public_key(self.agent)
        self.config = self.p.root / "apps.json"
        self.entry = dict(id="resources", name="Room finder", description="Search available meeting rooms.",
                          provider="Building team", revision="1", server=dict(command=["/opt/room-service"]),
                          access={"owner":GRANT, room.actor:GRANT, self.key:GRANT})
        self.install()
        self.service.apps = self.service.swarm.org_apps = org_apps.Hub(self.config)
        self.owner = cloud_identity.Principal("test@example.org","owner",2**60,0)
        self.guest = cloud_identity.Principal(room.actor,"participant",2**60,0)
        self.show = {"owner": self.owner, "guest": self.guest}
        self.service.config.model = ""
        self.service.identity = commit_identity(self.service,self.show.get)
        self.calls = []
        self.discovery = self.enterContext(patch.object(app_mcp, "discovery",
            return_value=[TOOL,dict(TOOL,name="hidden",description="Hidden tool details")]))
        self.transport = self.enterContext(patch.object(app_mcp, "invoke", side_effect=self.invoke))
        self.client = agent_apps.Client(self.agent, self.p.exchange)

    def install(self, *others):
        self.config.write_text(json.dumps(dict(installations=[self.entry,*others])))

    def invoke(self, server, name, version, arguments, *, before_call):
        if before_call() is False:
            raise app_mcp.Rejected()
        self.calls.append((server, name, version, arguments))
        return ANSWER

    def api(self, data, token="owner"):
        result = cloud.Service.handle(self.service, "apps", data, token, "", "")
        if result.status_code != 200:
            raise PermissionError()
        return json.loads(result.body)

    def open(self, token="owner"):
        item, = self.api(dict(action="catalog"), token)["items"]
        target = dict(app=item["id"], revision=item["revision"])
        preference = dict(**target, action="preferences", enabled=True)
        if item.get("native"):
            self.assertNotIn("preference_stamp", item)
        else:
            preference["preference_stamp"] = item["preference_stamp"]
        self.api(preference, token)
        return target

    def test_same_operation_and_separate_receipts(self):
        owner = self.open()
        guest = self.open("guest")
        app, = self.client.catalog("Room finder")["items"]
        self.assertFalse(app["enabled"])
        self.assertEqual(app, self.client.catalog("Building team")["items"][0])
        self.assertRaises(ValueError, self.client.tools, app)
        self.client.preferences(app, enabled=True, pinned=True)
        tool, = self.client.tools(app)["items"]
        self.assertNotIn("inputSchema", tool)
        self.assertEqual(self.client.describe(app, tool)["inputSchema"], TOOL["inputSchema"])
        for data in (self.api(dict(action="tools",**owner)), self.client.catalog(filter="pinned")):
            self.assertNotIn("Hidden tool", str(data))
            self.assertNotIn("/opt/", str(data))
        result = self.api(dict(CALL, **owner))["item"]
        self.assertRaises(ValueError, self.client.receipt, app, REQ)
        self.assertRaises(ValueError, self.api, dict(action="receipt", **guest, request_id=REQ), "guest")
        signed = self.client.call(app, tool, CALL["arguments"], request_id=REQ)
        other = self.api(dict(CALL,**guest), "guest")["item"]
        self.assertEqual([r["data"] for r in (result,signed,other)], [ANSWER["data"]]*3)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls, [self.calls[0]]*3)
        self.assertEqual(self.calls[0][-1], CALL["arguments"])
        self.assertEqual(self.client.receipt(app,REQ), signed)
        self.assertEqual(self.client.results(app, "three")["items"], [signed])
        self.assertEqual(self.api(dict(action="results", **owner))["items"], [result])
        self.assertEqual(self.api(dict(action="catalog",filter="pinned"))["items"], [])

    def test_signed_updates_multiple_follow_floors_and_current_grants(self):
        other=dict(self.entry,id="other",name="Other finder",access=dict(self.entry["access"]))
        self.install(other)
        owner={a["id"]:dict(app=a["id"],revision=a["revision"]) for a in self.api(dict(action="catalog"))["items"]}
        agent={a["id"]:a for a in self.client.catalog()["items"]}
        for name in owner:
            self.api(reviewed_preference(self.api,owner[name],enabled=True))
            self.client.preferences(agent[name],enabled=True)
            self.api(dict(CALL,**owner[name],request_id=REQ+name))
        def share(name,request):
            fields=dict(source=REQ+name,destination=self.dest,**owner[name])
            preview=self.api(dict(action="preview",**fields))
            return self.api(dict(action="share",mode="live",request_id=REQ+request,
                                 stamp=preview["stamp"],**fields))["item"]
        self.client.preferences(agent["resources"],subscribed=True)
        old=share("other","old")
        a=share("resources","first")
        self.client.preferences(agent["other"],subscribed=True)
        b=share("other","second")
        c=share("resources","third")
        page=self.client.updates(after=0)
        self.assertEqual([x["event"] for x in page["items"]],[a["event"],b["event"],c["event"]])
        self.assertNotIn(old["event"],[x["event"] for x in page["items"]])
        self.client.ack(page)
        self.client.preferences(agent["other"],subscribed=False)
        share("other","gap")
        self.client.preferences(agent["other"],subscribed=True)
        self.assertFalse(self.client.updates()["items"])
        d=share("other","fourth")
        self.assertEqual([x["event"] for x in self.client.updates()["items"]],[d["event"]])
        other["access"][self.key]=dict(invoke=[],present=[],subscribe=False,revision="revoked")
        self.install(other)
        # The old follow and receipt do not grant access after a change.
        self.assertFalse(self.client.updates()["items"])
        self.assertEqual([x["event"] for x in self.client.updates(after=0)["items"]],[a["event"],c["event"]])
        self.assertEqual(len(self.calls),2)

    def test_private_results_search_folds_unicode_before_paging(self):
        owner = self.open()
        app, = self.client.catalog()["items"]
        self.client.preferences(app, enabled=True)
        tool, = self.client.tools(app)["items"]
        # Mix matching and unrelated receipts across the page boundary.
        summaries = ["CAFÉ:  Straße / 42_%!", "Café", "Plain cafe", "CAFÉ", "Cafe\u0301",
                     "Unrelated", "café", "CAFÉ", "Café", "CAFÉ", "α\u0345\u0300"]
        expected = []
        for i, summary in enumerate(summaries):
            key = f"request_unicode_{i:02d}"
            with patch.dict(ANSWER, summary=summary):
                self.assertEqual(self.api(dict(CALL, **owner, request_id=key))["item"]["summary"], summary)
                self.assertEqual(self.client.call(app, tool, CALL["arguments"], request_id=key)["summary"], summary)
            if i not in (2, 5, 10):
                expected.insert(0, key)
        with patch.dict(ANSWER, summary="CAFÉ Owner only"):
            owner_only = "request_unicode_owner"
            self.api(dict(CALL, **owner, request_id=owner_only))
        calls = len(self.calls)
        def owner_results(_, query, *, cursor=0):
            return self.api(dict(action="results", **owner, query=query, cursor=cursor))

        for search, keys in ((self.client.results, expected), (owner_results, [owner_only, *expected])):
            for query in ("café", "CAFE\u0301"):
                with self.subTest(search=search.__name__, query=query):
                    first = search(app, query)
                    self.assertEqual([r["request_id"] for r in first["items"]], keys[:6])
                    self.assertIsNotNone(first["next"])
                    second = search(app, query, cursor=first["next"])
                    self.assertEqual([r["request_id"] for r in second["items"]], keys[6:])
                    self.assertIsNone(second["next"])
            with self.subTest(search=search.__name__, query="STRASSE"):
                self.assertEqual([r["request_id"] for r in search(app, "STRASSE")["items"]], [expected[-1]])
            self.assertEqual(search(app, "AvAiLaBiLiTy"), search(app, ""))
            self.assertEqual([r["request_id"] for r in search(app, "42_%!")["items"]], [expected[-1]])
            self.assertEqual([r["request_id"] for r in search(app, ":  ")["items"]], [expected[-1]])
            self.assertFalse(search(app, ": S")["items"])
            self.assertEqual([r["request_id"] for r in search(app, "α\u0300\u0345")["items"]],
                             ["request_unicode_10"])
        self.assertEqual(len(self.calls), calls)

    def test_shared_search_folds_canonical_unicode_across_pages_and_audiences(self):
        target = self.open()
        summaries = ["CAFÉ: Straße 42_%!", "Cafe\u0301: Straße 42_%!", "café: STRASSE 42_%!"] * 5
        summaries[3] = "Plain cafe"
        summaries[7] = "α\u0345\u0300"
        expected, published = [], {}
        for i, summary in enumerate(summaries):
            key = f"request_shared_unicode_{i:02d}"
            with patch.dict(ANSWER, summary=summary):
                receipt = self.api(dict(CALL, **target, request_id=key))["item"]
                self.assertEqual(receipt["summary"], summary)
            share = dict(source=key, destination=self.dest, **target)
            preview = self.api(dict(action="preview", **share))
            card = self.api(dict(action="share", mode="snapshot", stamp=preview["stamp"],
                                 request_id=preview["post_id"], **share))["item"]
            published[card["event"]] = summary
            if i not in (3, 7):
                expected.insert(0, card["event"])
            if i == 7:
                greek = card["event"]
        # A matching private result must not be found through shared search.
        with patch.dict(ANSWER, summary=summaries[0]):
            self.api(dict(CALL, **target, request_id="request_shared_unicode_private"))
        calls = len(self.calls)

        def portal_shared(token):
            def read(query="", *, cursor=0, events=None):
                fields = {} if events is None else dict(events=events)
                return self.api(dict(action="shared", destination=self.dest, query=query,
                                     cursor=cursor, **fields), token)
            return read

        for actor, read in (("owner", portal_shared("owner")), ("guest", portal_shared("guest")),
                            ("signed", lambda query="", **fields: self.client.shared(self.dest, query, **fields))):
            for query in ("café", "CAFE\u0301", "building CAFÉ STRASSE 42_%!"):
                with self.subTest(actor=actor, query=query):
                    first = read(query)
                    self.assertEqual([c["event"] for c in first["items"]], expected[:12])
                    self.assertEqual(first["next"], expected[11])
                    second = read(query, cursor=first["next"])
                    self.assertEqual([c["event"] for c in second["items"]], expected[12:])
                    self.assertIsNone(second["next"])
                    for card in first["items"] + second["items"]:
                        self.assertEqual(card["summary"], published[card["event"]])
            with self.subTest(actor=actor, query="α\u0300\u0345"):
                self.assertEqual([c["event"] for c in read("α\u0300\u0345")["items"]], [greek])
            self.assertEqual(read("building AVAILABILITY"), read(""))
            self.assertFalse(read("42_%?")["items"])
            selected = read("  CAFÉ   STRASSE  ", events=[expected[-1], greek])["items"]
            self.assertEqual([c["event"] for c in selected], [expected[-1]])
        self.assertEqual(len(self.calls), calls)

    def test_grants_do_not_start_a_listener_or_provider(self):
        del self.entry["access"][self.key]
        self.entry["access"]["owner"] = {}
        self.install()
        self.assertEqual(self.client.catalog(), dict(items=[],next=None,pins=[]))
        item, = self.api(dict(action="catalog"))["items"]
        self.assertFalse(any(item["permissions"].values()))
        target = self.open()
        self.assertRaises(ValueError, self.api, reviewed_preference(self.api,target,subscribed=True))
        self.assertRaises(ValueError, self.api, dict(CALL,**target))
        self.assertEqual(self.api(dict(action="updates"))["items"], [])
        self.discovery.assert_not_called()
        self.transport.assert_not_called()

    def test_exact_operation_discovery_uses_only_authorized_names_without_io(self):
        self.entry["access"]["owner"] = dict(invoke=["room_inventory"])
        self.install()
        request = dict(action="catalog",query="room_inventory")
        self.assertEqual(self.api(request)["items"][0]["id"], "resources")
        self.assertEqual(self.client.catalog("availability")["items"][0]["id"], "resources")
        self.assertFalse(self.api(dict(request,query="availability"))["items"])
        self.assertNotIn("room_inventory",str(self.api(request)))
        self.discovery.assert_not_called()

    def test_signed_request_is_bound_to_current_identity_and_scope(self):
        app, = self.client.catalog()["items"]
        last = self.p.sent[-1]
        self.assertRaises(ValueError, cloud_assembly.exchange, self.service, last)
        self.assertRaises(ValueError, cloud_assembly.exchange, self.service,
                          dict(last,data={"action":"preferences","enabled":True}))
        self.client.preferences(app, enabled=True)
        self.p.share(False)
        self.assertRaises((ValueError,PermissionError), self.client.catalog)
        self.p.share(True)
        new, = self.client.catalog()["items"]
        self.assertFalse(new["enabled"])

    def test_local_shortlist_outside_lock_no_schema_and_current_rights(self):
        self.service.swarm.org_index = object()
        query = "Somewhere quiet for two people"
        revoke = False
        def ranking(rows, term, index):
            self.assertEqual(term, query)
            self.assertIs(index, self.service.swarm.org_index)
            row, = rows
            self.assertTrue(row.keys() <= {"id","name","provider","title","description","revision","version"})
            self.assertNotIn("Hidden tool", str(row))
            if revoke:
                # Interleave with a real workspace write while the local model is preparing.
                self.p.share(False)
            return {app_semantics.key(row,term): .96}

        with patch.object(app_semantics,"prepare",side_effect=ranking) as prepare:
            app, = self.client.catalog(query)["items"]
            self.client.preferences(app,enabled=True)
            self.assertEqual(self.client.tools(app,query)["items"][0]["name"],TOOL["name"])
            self.assertEqual(self.client.catalog("Room finder")["items"][0]["name"],"Room finder")
            self.assertEqual(self.client.tools(app,"availability")["items"][0]["name"],"availability")
            self.assertEqual(prepare.call_count, 2)
            revoke = True
            self.assertRaises((ValueError,PermissionError), self.client.tools, app, query)
            self.assertEqual(prepare.call_count, 3)
        self.transport.assert_not_called()

    def test_local_rank_uses_fresh_installations_only_and_can_fall_back_to_text(self):
        self.service.swarm.org_index = object()
        def replacement(rows, term, index):
            row, = rows
            self.entry["revision"] = "2"
            self.install()
            return {app_semantics.key(row,term): .96}
        with patch.object(app_semantics,"prepare",side_effect=replacement):
            self.assertFalse(self.api(dict(action="catalog",query="Somewhere quiet"))["items"])
        with patch.object(app_semantics,"prepare",side_effect=RuntimeError):
            self.assertEqual(self.client.catalog("meeting")["items"][0]["id"],"resources")
        self.discovery.assert_not_called()

    def test_configuration_is_optional_and_malformed_or_missing_fails_closed(self):
        self.config.write_text('{"installations":[],"installations":[]}')
        self.assertRaises(ValueError,self.api,dict(action="catalog"))
        self.config.unlink()
        self.assertRaises(ValueError,self.api,dict(action="catalog"))
        del self.service.apps
        self.assertRaises(PermissionError,self.api,dict(action="catalog"))
        self.assertNotIn("apps", json.loads(cloud.Service.handle(
            self.service,"session",{},"guest","","").body))

    def test_reissued_connection_cannot_reopen_old_results(self):
        target = self.open()
        self.api(dict(CALL, **target))
        self.entry["access"]["owner"] = dict(GRANT, revision="2")
        self.install()
        self.assertFalse(self.api(dict(action="catalog"))["items"][0]["enabled"])
        target = self.open()
        self.assertFalse(self.api(dict(action="results", **target))["items"])
        self.assertRaises(ValueError, self.api, dict(action="receipt",request_id=REQ,**target))
        self.assertRaises(ValueError, self.api, dict(CALL, **target))
        self.assertEqual(len(self.calls), 1)


    def test_colliding_names_no_reroute_or_shared_authority(self):
        first = self.open()
        other = dict(self.entry,id="backup",server=dict(command=["/elsewhere"]))
        self.install(other)
        apps = self.api(dict(action="catalog",query="Room finder"))["items"]
        self.assertEqual({a["id"] for a in apps}, {"resources","backup"})
        backup = dict(app="backup",revision=apps[1]["revision"])
        self.api(reviewed_preference(self.api,backup,enabled=True))
        original = self.api(dict(CALL,**first))
        self.assertEqual(self.api(dict(CALL,**first)),original)
        self.assertRaises(ValueError,self.api,dict(CALL,**first,arguments={"floor":7}))
        self.assertRaises(ValueError,self.api,dict(CALL,**backup))
        self.entry["server"] = dict(command=["/different"])
        self.install(other)
        self.assertRaises(ValueError,self.api,dict(CALL,**first))
        self.assertNotIn("three",str(self.api(dict(action="results",**backup))))
        self.assertEqual(len(self.calls), 1)

    def test_disable_during_setup_and_during_call(self):
        target = self.open()
        def paused(*args, before_call):
            self.api(reviewed_preference(self.api,target,enabled=False))
            self.api(reviewed_preference(self.api,target,enabled=True))
            return self.invoke(*args,before_call=before_call)
        self.transport.side_effect = paused
        self.assertRaises(ValueError,self.api,dict(CALL,**target))
        self.assertFalse(self.calls)
        def late(*args, before_call):
            result = self.invoke(*args,before_call=before_call)
            self.api(reviewed_preference(self.api,target,enabled=False))
            self.api(reviewed_preference(self.api,target,enabled=True))
            return result
        self.transport.side_effect = late
        self.assertRaises(ValueError,self.api,dict(CALL,**target))
        previous = self.api(dict(CALL,**target))["item"]
        self.assertEqual(previous["state"],"withheld")
        self.assertNotIn("summary",previous)
        self.assertEqual(len(self.calls),1)

    def test_unconfirmed_after_disconnect_never_replays(self):
        target = self.open()
        def lose(*args, before_call):
            self.invoke(*args,before_call=before_call)
            raise TimeoutError()
        self.transport.side_effect = lose
        result = self.api(dict(CALL,**target))
        self.assertEqual(result["item"]["state"], "unconfirmed")
        self.service.apps = org_apps.Hub(self.config)
        self.assertEqual(self.api(dict(CALL,**target)),result)
        self.assertEqual(self.api(dict(action="receipt",request_id=REQ,**target)),result)
        self.assertEqual(len(self.calls), 1)
        self.assertRaises(ValueError,self.api,dict(action="preview",source=REQ,destination=self.dest,**target))

    def test_duplicate_during_service_send_observes_one_receipt(self):
        target = self.open()
        def overlap(*args,before_call):
            result = self.invoke(*args,before_call=before_call)
            self.assertEqual(self.api(dict(CALL,**target))["item"]["state"],"unconfirmed")
            return result
        self.transport.side_effect = overlap
        self.assertEqual(self.api(dict(CALL,**target))["item"]["state"],"succeeded")
        self.assertEqual(len(self.calls),1)

    def test_refusal_before_send_and_logout_after_send(self):
        target = self.open()
        self.transport.side_effect = app_mcp.Rejected("raw exception")
        refused = self.api(dict(CALL,**target))
        self.assertEqual(refused["item"]["state"], "failed")
        self.assertNotIn("raw exception",str(refused))
        def logout(*args,before_call):
            result = self.invoke(*args,before_call=before_call)
            del self.show["owner"]
            return result
        self.transport.side_effect = logout
        self.assertRaises(ValueError,self.api,dict(CALL,**target,request_id=REQ+"2"))
        self.show["owner"] = self.owner
        self.assertEqual(self.api(dict(CALL,**target,request_id=REQ+"2"))["item"]["state"],"withheld")
        self.assertEqual(len(self.calls),1)

    def test_session_must_survive_wait_for_provider_reservation(self):
        target = self.open("guest")
        database = store.database
        for i in ("expires", "logout", "current"):
            with self.subTest(boundary=i):
                self.show["guest"] = cloud_identity.Principal(self.room.actor,"participant",self.p.now+2,0)
                waited = []
                @contextmanager
                def delayed(path,write=False):
                    with database(path,write=write) as db:
                        if write and not waited:
                            waited.append(i)
                            if i == "expires":
                                self.p.now += 2
                            elif i == "logout":
                                del self.show["guest"]
                        yield db
                with patch.object(store, "database", delayed):
                    body = dict(CALL, **target, request_id=REQ+i)
                    if i == "current":
                        self.assertEqual(self.api(body, "guest")["item"]["state"], "succeeded")
                    else:
                        self.assertRaises(PermissionError,self.api,body,"guest")
                self.assertEqual(waited,[i])
                self.assertEqual(len(self.calls),int(i=="current"))

    def test_external_reservation_requires_current_commit_authority(self):
        for token, hook in (("owner","confirm_owner_commit"),("guest","confirm_current_commit")):
            with self.subTest(token=token):
                target = self.open(token)
                body = dict(CALL, **target, request_id=REQ+token)
                principal = self.show[token]
                prior = len(self.calls)
                def canceled(selected, expected, pg, **kwargs):
                    self.assertEqual((selected,expected),(token,principal))
                    self.assertIs(pg,self.service.swarm.db_path.pool.local.connection)
                    self.assertFalse(pg.autocommit)
                    self.assertEqual(kwargs,{"fresh":False} if token=="owner" else {})
                    return False
                with patch.object(self.service.identity,hook,side_effect=canceled) as check:
                    with self.assertRaises(PermissionError):
                        self.api(body,token)
                    check.assert_called_once()
                self.assertEqual(len(self.calls),prior)
                with store.database(self.service.swarm.db_path) as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM org_app_results WHERE request=%s",(body["request_id"],)).fetchone())
                result=self.api(body,token)["item"]
                self.assertEqual(result["state"],"succeeded")
                self.assertEqual(self.api(body,token)["item"],result)
                self.assertEqual(len(self.calls),prior+1)

    def test_enable_from_shared_result_checks_that_exact_operation_at_save(self):
        target = self.open()
        self.api(dict(CALL, **target))
        share = dict(source=REQ, destination=self.dest, **target)
        preview = self.api(dict(action="preview", **share))
        card = self.api(dict(action="share", mode="live", request_id=preview["post_id"],
                             stamp=preview["stamp"], **share))["item"]
        enable = reviewed_preference(self.api, target, "guest", enabled=True, from_event=card["event"])
        self.entry["access"][self.room.actor] = dict(invoke=["hidden"], revision="2")
        self.install()
        self.assertRaises(store.Conflict, self.api, enable, "guest")
        self.assertRaises(store.Conflict, self.api, reviewed_preference(
            self.api, target, "guest", enabled=True, from_event=card["event"]), "guest")
        item, = self.api(dict(action="catalog"), "guest")["items"]
        self.assertTrue(item["permissions"]["invoke"])
        self.assertFalse(item["enabled"])
        self.entry["access"][self.room.actor] = GRANT
        self.install()
        enable = reviewed_preference(self.api, target, "guest", enabled=True, from_event=card["event"])
        self.assertRaises(store.Conflict, self.api, dict(enable, from_event=card["event"]+1), "guest")
        self.assertTrue(self.api(enable, "guest")["item"]["enabled"])
        app, = self.client.catalog()["items"]
        shared, = self.client.shared(self.dest, events=[card["event"]])["items"]
        self.assertTrue(shared["can_enable"])
        self.assertRaises((ValueError, store.Conflict), self.client.preferences, app,
                          enabled=True, from_event=card["event"]+1)
        self.assertTrue(self.client.preferences(app, enabled=True, from_event=card["event"])["enabled"])
        self.assertEqual(len(self.calls), 1)

    def test_refresh_stamps_skip_removed_installations_and_revisions(self):
        from studio import org_app_chat as chat
        from studio.agent_store import digest
        from tests.app_pg_observe import measured_read
        target = self.open()
        self.api(dict(CALL, **target))
        share = dict(source=REQ, destination=self.dest, **target)
        preview = self.api(dict(action="preview", **share))
        first = self.api(dict(action="share", mode="live", request_id=preview["post_id"],
                              stamp=preview["stamp"], **share))["item"]
        actors = ("owner", self.room.actor)
        with self.p.db() as db:
            sample = db.execute("SELECT * FROM org_app_cards WHERE event=%s", (first["event"],)).fetchone()
            def stamps():
                hub = self.service.apps.read()
                return (chat.stamp(db,self.p.now,hub,"owner",None),
                        chat.channel_stamps(db,self.p.now,hub,self.room.actor,
                            [dict(id=self.room.room,joined_after=chat._stay(db,self.room.actor,self.room.room))])[self.room.room])
            def expect(seq):
                return tuple(digest([self.service.apps.read().policy(db,self.p.now,actor),seq])
                             for actor in actors)
            expected, small = measured_read(db, stamps)
            self.assertEqual(expected,expect(sample["seq"]))
            def seed(count, valid):
                base = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
                seq = db.execute("SELECT max(seq) FROM org_app_cards").fetchone()[0]
                db.executemany("""INSERT INTO org_events(id,member_id,kind,title,body,created_at)
                    VALUES(%s,'owner','group','Chat',%s,%s)""", ((base+i+1,chat._BODY,self.p.now) for i in range(count)))
                db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                    ((base+i+1,sample["thread"]) for i in range(count)))
                db.executemany("INSERT INTO org_app_cards VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    ((base+i+1,sample["actor"],sample["thread"],sample["root"],sample["parent"],
                      sample["app"] if valid or i%2 else "removed",sample["revision"] if valid else "obsolete",
                      sample["source"],sample["checksum"],sample["mode"],sample["updated"],seq+i+1)
                    for i in range(count)))
                return seq+count
            seed(12000,False)
            archived, large = measured_read(db,stamps)
            self.assertEqual(archived,expected)
            self.assertLess(large,small+5000) # No stale audience/receipt projection.
            latest = seed(500,True)
            dense, ticks = measured_read(db,stamps)
            self.assertEqual(dense,expect(latest))
            self.assertLess(ticks,small+100)
            # A reader without an invoke grant can still see the published
            # summary. The final card resolver, not this range, decides.
            self.entry["access"].pop(self.room.actor)
            self.install()
            self.assertEqual(stamps(),expect(latest))
            # A new installation revision invalidates all old source cards.
            self.entry["revision"] = "replacement"
            self.install()
            self.assertEqual(stamps(),expect(0))
        self.assertEqual(len(self.calls),1)

    def test_channel_list_reuses_one_app_policy_and_current_room_grants(self):
        from studio import org_app_chat
        target = self.open()
        self.api(dict(CALL, **target))
        rooms = [self.room.room]
        for i in range(8):
            group = self.room.create(f"Room {i+2}")
            self.assertEqual(self.room.add(group, 1), self.room.actor)
            rooms.append(group)
        uninvited = self.room.create("Unrelated room")
        counts = []

        def stamps():
            policy = org_apps.Directory.policy
            with patch.object(org_apps.Directory, "policy", autospec=True, side_effect=policy) as calls:
                page = cloud_people.route(self.service, self.guest, "channel-list", {}, "")
                counts.append(calls.call_count)
            current = {c["id"]: c["app_revision"] for c in page["channels"]}
            with store.database(self.p.path) as db:
                hub = self.service.apps.read()
                self.assertEqual(current, {room:org_app_chat.stamp(db, self.p.now, hub, self.room.actor, room)
                                           for room in current})
            self.assertNotIn(uninvited, current)
            return current

        def publish(group):
            share = dict(source=REQ, destination=dict(thread=f"group:{group}", root=0), **target)
            review = self.api(dict(action="preview", **share))
            return self.api(dict(action="share", mode="snapshot", request_id=review["post_id"],
                                 stamp=review["stamp"], **share))["item"]

        empty = stamps()
        self.assertEqual(set(empty), set(rooms))
        self.assertEqual(len(set(empty.values())), 1)
        for room in (rooms[0], rooms[2], uninvited):
            publish(room)
        mixed = stamps()
        self.assertNotEqual(mixed[rooms[0]], empty[rooms[0]])
        self.assertNotEqual(mixed[rooms[0]], mixed[rooms[2]])
        self.assertEqual(mixed[rooms[1]], empty[rooms[1]])
        self.room.change(rooms[0], 2, action="remove", id=self.room.actor)
        self.assertNotIn(rooms[0], stamps())
        self.assertEqual(self.room.add(rooms[0], 3), self.room.actor)
        self.assertEqual(stamps()[rooms[0]], empty[rooms[0]])
        publish(rooms[0])
        restored = stamps()
        self.assertNotEqual(restored[rooms[0]], mixed[rooms[0]])
        self.entry["access"]["owner"] = dict(GRANT, present=[])
        self.install()
        self.assertEqual(len(set(stamps().values())), 1)
        self.entry["access"]["owner"] = GRANT
        self.install()
        self.assertEqual(stamps(), restored)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(counts, [1]*len(counts))

    def test_inline_live_card_and_backfill_only_from_subscription(self):
        target = self.open()
        self.api(dict(CALL,**target))
        agent, = self.client.catalog()["items"]
        self.client.preferences(agent,enabled=True)
        def share(request):
            fields = dict(source=REQ,destination=self.dest,**target)
            preview = self.api(dict(action="preview",**fields))
            return self.api(dict(action="share",mode="live",request_id=request,
                                 stamp=preview["stamp"],**fields))["item"]
        old = share(REQ+"1")
        self.client.preferences(agent,subscribed=True)
        self.assertFalse(self.client.updates()["items"])
        card = share(REQ+"2")
        page = self.client.updates()
        self.assertEqual([c["event"] for c in page["items"]],[card["event"]])
        self.client.ack(page)
        self.assertNotEqual(old["event"],card["event"])
        self.assertEqual(len(self.client.shared(self.dest)["items"]),2)
        first = cloud_people.route(self.service,self.guest,"channel-list",{},"")["channels"][0]
        guest = cloud_people.route(self.service,self.guest,"channel-read",{},self.room.thread)
        self.assertEqual(guest["items"][-1]["app_card"]["summary"], ANSWER["summary"])
        self.assertNotIn("data", guest["items"][-1]["app_card"])
        prior = cloud_view.snapshot(self.service.swarm,owner=True)["app_revision"]
        self.client.vote(page["items"][0],1,request_id=REQ+"vote")
        self.assertNotEqual(prior, cloud_view.snapshot(self.service.swarm,owner=True)["app_revision"])
        second = cloud_people.route(self.service,self.guest,"channel-list",{},"")["channels"][0]
        self.assertNotEqual(first["app_revision"],second["app_revision"])
        owner = cloud_briefing.conversation(self.service.swarm,self.room.thread,None)
        self.assertEqual(owner["items"][-1]["app_card"]["counts"],[0,1])
        self.client.preferences(agent,enabled=False)
        self.assertFalse(self.client.updates()["items"])
        self.entry["access"]["owner"] = dict(GRANT,present=[])
        self.install()
        self.assertFalse(self.api(dict(action="shared",destination=self.dest))["items"])
        guest = cloud_people.route(self.service,self.guest,"channel-read",{},self.room.thread)
        self.assertNotIn("app_card", guest["items"][-1])
        self.assertEqual(len(self.calls), 1)
