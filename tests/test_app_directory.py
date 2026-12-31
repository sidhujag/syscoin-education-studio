"""Admin review is independent of personal use, grant issuance and provider effects."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_native, cloud_apps, org_apps, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps as setup
from tests.app_pg_observe import indexes, advance_identity
from tests.native_signed_checks import unvalidated_fks


_LIST = dict(action="managed")
_CATALOG = dict(action="catalog")
_REQUEST = "admin_request_001"
_DENIED = (ValueError, PermissionError)


class SharedApps(TestCase):
    def setUp(self):
        room = self.t = setup_fixture(self,setup.Apps())
        self.p, self.service = room.p, room.service
        self.service.pool = self.service.swarm.db_path.pool
        self.fresh = True
        self.service.identity = setup.commit_identity(self.service,self.validate)
        self.entry = room.entry
        self.entry.update(managed=True, coordinator=True)
        self.t.install()
        self.reopen()

    def reopen(self):
        empty = app_native.App("unused", "Unused", "", lambda ctx: ())
        self.service.swarm.org_apps = self.service.apps = org_apps.Hub(self.t.config, native=(empty,))

    def validate(self, token, fresh=False):
        return self.t.show.get(token) if not fresh or self.fresh else None

    def api(self, data, actor="owner"):
        if actor in ("coordinator", "member"):
            worker = self.p.agent if actor == "coordinator" else self.t.agent
            return agent_arrival.call(worker, "apps", data, self.p.exchange)["result"]
        return cloud_apps.portal(self.service, actor, self.t.show[actor], data)

    def review(self, enabled=True, *, actor="owner", app="resources"):
        return self.api(dict(action="install_preview", app=app, installed=enabled), actor)

    def plan(self, enabled=True, *, actor="owner", app="resources", request=_REQUEST):
        review = self.review(enabled, actor=actor, app=app)
        return dict(action="install_change", app=app, installed=enabled,
                    preview=review["preview"], request_id=request)

    def cycle(self):
        self.api(self.plan(False, request=_REQUEST+"-remove"))
        self.api(self.plan(request=_REQUEST+"-restore"))

    def open(self, app="resources", actor="owner"):
        item = next(row for row in self.api(_CATALOG, actor)["items"] if row["id"] == app)
        target = dict(app=app, revision=item["revision"])
        self.api(dict(action="preferences", enabled=True, pinned=True, subscribed=True,
                      preference_stamp=item["preference_stamp"], **target), actor)
        return target

    def test_owner_review_no_implicit_grants_or_private_data(self):
        self.assertTrue(self.api(_CATALOG)["manage"])
        self.assertFalse(self.api(_CATALOG)["items"])
        listed, = self.api(_LIST)["items"]
        self.assertEqual(set(listed), {"id", "name", "description", "provider", "installed", "permissions"})
        self.assertEqual(listed["permissions"], dict(invoke=True, present=True, subscribe=True))
        self.assertFalse(listed["installed"])
        review = self.review()
        self.assertEqual(review["item"], listed)
        self.assertEqual(review["affected"], 3)
        for term in (self.t.key, self.t.room.actor, "owner", "command", "/opt/", "availability"):
            self.assertNotIn(term, json.dumps(review))
        self.api(self.plan())
        for actor in ("owner", "guest", "member"):
            item, = self.api(_CATALOG, actor)["items"]
            self.assertFalse(item["enabled"] or item["pinned"] or item["subscribed"])
            self.assertRaises(_DENIED, self.api, dict(setup.CALL,app=item["id"],revision=item["revision"]), actor)
        self.t.discovery.assert_not_called()
        self.t.transport.assert_not_called()
        self.assertEqual(self.api(dict(setup.CALL, **self.open()))["item"]["state"], "succeeded")
        self.assertEqual(len(self.t.calls), 1)

    def test_current_catalog_seeks_exact_installation_journal_and_keeps_old_requests(self):
        from studio import app_directory
        from tests.app_pg_observe import measured_read
        original=self.plan()
        installed=self.api(original)["receipt"]
        target=self.open()
        prior_catalog={who:self.api(_CATALOG,who) for who in ("owner","member")}
        with self.p.db() as db:
            current=db.execute("SELECT * FROM org_app_installations").fetchone()
            def state():
                hub=self.service.apps.read()
                view=app_directory.Installations(db,hub)
                return (view.active,view.stamp)
            expected,small=measured_read(db,state)
            count=30000
            db.executemany("""INSERT INTO org_app_installations(app,policy,installed,epoch,curator,request,checksum,updated)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",((f"archived-{i%101}",current["policy"],i%2,str(i),current["curator"],
                f"archived_{i:016d}",current["checksum"],current["updated"]) for i in range(count)))
            actual,large=measured_read(db,state)
            self.assertEqual(actual,expected)
            self.assertLess(large,small*2+30)
            # No explicit INDEXED BY: a historical schema without the index
            # still has the same exact current installation and policy.
            # Flush native deferred integrity checks before index DDL in the
            # same transaction. Do not disable any constraint or trigger.
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            db.execute("DROP INDEX org_app_latest")
            self.assertEqual(state(),expected)
            db.execute("CREATE INDEX org_app_latest ON org_app_installations(app,id)")
        self.assertEqual({who:self.api(_CATALOG,who) for who in prior_catalog},prior_catalog)
        self.api(self.plan(False, request=_REQUEST+"remove"))
        self.entry["id"]="fresh"
        self.t.install()
        self.assertFalse(self.api(_CATALOG)["items"])
        # No current configured ID has a journal record, but the original
        # curator/request is still reserved by the withdrawn installation.
        self.assertRaises(_DENIED,self.api,self.plan(app="fresh",request=_REQUEST))
        self.assertTrue(self.api(self.plan(app="fresh",request=_REQUEST+"fresh"))["receipt"]["installed"])
        self.entry["id"]="resources"
        self.t.install()
        self.assertFalse(self.api(_CATALOG)["items"])
        self.assertEqual(self.api(original)["receipt"],installed)
        self.assertFalse(self.api(_CATALOG)["items"]) # Historical receipt, never reactivation.
        self.api(self.plan(request=_REQUEST+"restore"))
        row,=self.api(_CATALOG)["items"]
        self.assertNotEqual(row["revision"],target["revision"])
        self.assertFalse(row["enabled"] or row["subscribed"])
        self.t.transport.assert_not_called()

    def test_owner_fresh_and_no_ambient_parameters(self):
        self.fresh = False
        plan = self.plan()
        self.assertRaises(app_native.ConfirmAccount, self.api, plan)
        self.assertFalse(self.api(_CATALOG)["items"])
        self.fresh = True
        for extra in ("server", "command", "url", "access", "credential", "actor", "coordinator"):
            self.assertRaises(_DENIED, self.api, {**plan, extra: "extra"})
        for key, value in (("preview", "stale"), ("installed", 1), ("request_id", "x"),
                           ("app", "absent"), ("app", ["resources"])):
            self.assertRaises(_DENIED, self.api, {**plan, key:value})
        self.assertFalse(self.api(_CATALOG)["items"])
        self.api(plan)
        self.t.transport.assert_not_called()

    def test_coordinator_can_curate_without_service_access_but_cannot_use(self):
        other = dict(self.entry, id="owner-managed", coordinator=False)
        self.t.install(other)
        self.p.share(False)
        who = "coordinator"
        page = self.api(_CATALOG, who)
        self.assertTrue(page["manage"])
        self.assertFalse(page["items"])
        self.assertEqual([r["id"] for r in self.api(_LIST, who)["items"]], ["resources"])
        self.assertRaises(_DENIED, self.review, actor=who, app="owner-managed")
        self.assertEqual(self.review(actor=who)["affected"], 2)
        self.assertRaises(_DENIED, self.api, self.plan(), who)
        plan = self.plan(actor=who)
        self.assertRaises(_DENIED, self.api, plan)
        self.assertTrue(self.api(plan, who)["receipt"]["installed"])
        signed = self.p.sent[-1]
        self.assertRaises(_DENIED, self.p.exchange, signed)
        self.reopen()
        self.assertTrue(self.api(plan, who)["receipt"]["installed"])
        self.assertFalse(self.api(_CATALOG, who)["items"])
        target = self.open()
        self.assertRaises(_DENIED,self.api,dict(action="preferences",enabled=True,**target),who)
        self.assertRaises(_DENIED,self.api,dict(setup.CALL,**target),who)
        self.api(self.plan(False, actor=who, request=_REQUEST+"next"), who)
        self.assertFalse(self.api(_CATALOG)["items"])
        self.t.transport.assert_not_called()

    def test_signed_client_lost_commit_recovers_after_cold_restart(self):
        self.p.share(False)
        # Only the designated seat matters. Its occupant's name is not authority.
        with self.p.db() as db:
            db.execute("UPDATE org_members SET name='Dana Vale' WHERE id='coordinator'")

        def interrupted(request):
            reply = self.p.exchange(request)
            if request["data"]["action"] == "install_change":
                raise TimeoutError()
            return reply

        client = agent_apps.Client(self.p.agent, interrupted)
        item, = client.managed()["items"]
        preview = client.install_preview(item, installed=True)
        self.assertEqual(preview["affected"], 2)
        self.assertRaises(_DENIED, self.t.client.managed)
        self.assertRaises(_DENIED, self.t.client.install_preview, item, installed=True)
        self.assertRaises(_DENIED, self.t.client.install_change, preview, request_id=_REQUEST)
        self.assertRaises(TimeoutError, client.install_change, preview, request_id=_REQUEST)
        saved_at = self.p.now
        self.reopen()
        self.p.now += 90
        client = agent_apps.Client(self.p.agent, self.p.exchange)
        receipt = client.install_change(preview, request_id=_REQUEST)
        self.assertEqual(receipt, dict(request_id=_REQUEST, updated=saved_at, installed=True, app="resources"))
        self.assertTrue(client.managed()["items"][0]["installed"])
        self.assertFalse(client.catalog()["items"])
        removal = client.install_preview(item, installed=False)
        self.assertFalse(client.install_change(removal, request_id=_REQUEST+"off")["installed"])
        self.assertEqual(client.install_change(preview, request_id=_REQUEST), receipt)
        self.assertFalse(client.managed()["items"][0]["installed"])
        self.t.discovery.assert_not_called()
        self.t.transport.assert_not_called()

    def test_guest_and_signed_member_cannot_curate_even_with_invoke(self):
        plan = self.plan()
        for actor in ("member", "guest"):
            self.assertNotIn("manage", self.api(_CATALOG, actor))
            self.assertRaises(_DENIED, self.api, _LIST, actor)
            self.assertRaises(_DENIED, self.review, actor=actor)
            self.assertRaises(_DENIED, self.api, plan, actor)
        self.api(plan)
        for actor in ("member","guest"):
            self.assertTrue(self.open(actor=actor))
            self.assertRaises(_DENIED, self.api, self.plan(False,request=_REQUEST+"next"), actor)
        self.t.transport.assert_not_called()

    def test_removing_delegation_or_changing_seat_invalidates_review(self):
        plan = self.plan(actor="coordinator")
        self.entry["coordinator"] = False
        self.t.install()
        self.assertNotIn("manage", self.api(_CATALOG,"coordinator"))
        self.assertRaises(_DENIED, self.api, plan, "coordinator")
        self.entry.update(coordinator=True,revision="2")
        self.t.install()
        self.assertRaises(_DENIED, self.api, plan, "coordinator")
        self.p.share(False)
        plan = self.plan(actor="coordinator")
        # The founder cannot leave in today's product. Simulate a new holder of
        # the same seat, without changing either signed account or profile.
        with self.p.db() as db:
            db.execute("""UPDATE org_arrivals SET member=CASE WHEN member='coordinator'
                          THEN %s ELSE 'coordinator' END WHERE state='placed' AND member IN ('coordinator',%s)""",
                       (self.t.room.t.member, self.t.room.t.member))
        self.assertNotIn("manage", self.api(_CATALOG,"coordinator"))
        self.assertRaises(_DENIED, self.api, plan, "coordinator")
        self.assertTrue(self.api(_CATALOG,"member")["manage"])
        self.assertRaises(_DENIED, self.api, plan, "member")
        self.assertFalse(self.api(_CATALOG)["items"])
        self.api(self.plan(actor="member"), "member")

    def test_delegation_only_edit_preserves_opt_in_and_requires_new_review(self):
        self.api(self.plan())
        target = self.open()
        owner = self.plan(False, request=_REQUEST+"turnoff")
        previous = self.plan(False, actor="coordinator")
        self.entry["coordinator"] = False
        replacement = self.t.config.with_suffix(".new")
        replacement.write_text(json.dumps(dict(installations=[self.entry])))
        replacement.replace(self.t.config)
        self.reopen()
        item, = self.api(_CATALOG)["items"]
        self.assertEqual(item["revision"], target["revision"])
        self.assertTrue(item["enabled"] and item["pinned"] and item["subscribed"])
        self.assertRaises(_DENIED, self.api, previous, "coordinator")
        self.assertRaises(_DENIED, self.api, owner)
        self.assertEqual(self.api(dict(setup.CALL, **target))["item"]["state"], "succeeded")
        self.api(self.plan(False, request=_REQUEST+"turnoff"))
        self.assertFalse(self.api(_CATALOG)["items"])

    def test_removing_last_guest_membership_adjusts_current_count(self):
        plan = self.plan()
        self.assertEqual(self.review()["affected"], 3)
        channel = self.t.room
        channel.change(channel.room, 2, action="remove", id=channel.actor)
        self.assertEqual(self.review()["affected"], 2)
        self.assertRaises(_DENIED, self.api, plan)
        self.t.transport.assert_not_called()

    def test_roster_change_invalidates_review_without_exposing_anyone(self):
        review, plan = self.review(), self.plan()
        self.p.share(False)
        new = self.review()
        self.assertEqual((review["affected"],new["affected"]), (3,2))
        self.assertNotEqual(new["preview"],review["preview"])
        self.assertRaises(_DENIED, self.api, plan)
        self.p.share(True)
        self.assertEqual(self.review()["affected"], 3)
        self.assertRaises(_DENIED, self.api, plan)
        self.api(self.plan())

    def test_lost_commit_exact_retry_after_restart_never_reinstalls(self):
        plan = self.plan()
        result = self.api(plan)
        self.p.now += 180
        self.reopen()
        self.assertEqual(result, self.api(plan))
        self.assertRaises(_DENIED,self.api,dict(plan,request_id=_REQUEST+"late"))
        remove = self.plan(False, request=_REQUEST+"remove")
        self.assertRaises(_DENIED, self.api, dict(remove, request_id=_REQUEST))
        off = self.api(remove)
        self.assertEqual(result, self.api(plan))
        self.assertEqual(off, self.api(remove))
        self.assertFalse(self.api(_CATALOG)["items"])
        self.assertRaises(_DENIED,self.api,dict(plan,request_id=_REQUEST+"stale"))
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_installations").fetchone()[0],2)
            self.assertFalse(db.table_exists("org_turns"))
        self.t.transport.assert_not_called()

    def _owner_install_commit_refusal(self, installing):
        if not installing:
            self.api(self.plan(request=_REQUEST+"setup"))
        plan=self.plan(installing,request=_REQUEST+"fenced")
        self.t.show["alternate"]=self.t.owner
        workspace=self.service.swarm.db_path
        def rows():
            with store.database(workspace) as db:
                return [tuple(row) for row in db.execute("SELECT * FROM org_app_installations ORDER BY id")]
        before,revision=rows(),workspace.revision()
        def canceled(token,expected,pg,*,fresh=True):
            self.assertEqual((token,expected),("owner",self.t.owner))
            self.assertIs(pg,self.service.pool.local.connection)
            self.assertFalse(pg.autocommit)
            self.assertTrue(fresh)
            return False
        with patch.object(self.service.identity,"confirm_owner_commit",side_effect=canceled) as check:
            with self.assertRaises(app_native.ConfirmAccount):
                self.api(plan)
            check.assert_called_once()
        self.assertEqual(rows(),before)
        self.assertEqual(workspace.revision(),revision)
        receipt=self.api(plan,"alternate")
        self.assertEqual(receipt["receipt"]["installed"],installing)
        committed=rows()
        self.assertEqual(len(committed),len(before)+1)
        self.assertEqual(workspace.revision(),revision+1)
        self.assertEqual(self.api(plan,"alternate"),receipt)
        self.assertEqual(rows(),committed)
        self.assertEqual(workspace.revision(),revision+1)
        self.assertRaises(_DENIED,self.api,dict(plan,installed=not installing),"alternate")
        self.assertEqual(rows(),committed)
        self.t.transport.assert_not_called()

    def test_owner_install_requires_fresh_commit_authority(self):
        self._owner_install_commit_refusal(True)

    def test_owner_removal_requires_fresh_commit_authority(self):
        self._owner_install_commit_refusal(False)

    def test_concurrent_confirmations_resolve_one_commit(self):
        plan = self.plan()
        with ThreadPoolExecutor(max_workers=2) as workers:
            both = list(workers.map(self.api, (plan, plan)))
        self.assertEqual(both[0], both[1])
        self.assertTrue(both[0]["receipt"]["installed"])
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_installations").fetchone()[0], 1)
        owner = self.plan(False, request=_REQUEST+"off")
        coordinator = self.plan(False, actor="coordinator", request=_REQUEST+"other")
        self.api(coordinator, "coordinator")
        self.assertRaises(_DENIED, self.api, owner)
        self.assertFalse(self.api(_CATALOG)["items"])
        self.t.transport.assert_not_called()

    def test_no_grants_no_enable_even_for_curator(self):
        self.entry["access"] = {}
        self.t.install()
        review = self.review()
        self.assertEqual(review["affected"], 0)
        self.assertFalse(any(review["item"]["permissions"].values()))
        self.api(self.plan())
        self.assertTrue(self.api(_LIST)["items"][0]["installed"])
        for person in ("owner", "coordinator", "guest", "member"):
            self.assertFalse(self.api(_CATALOG, person)["items"])
        self.t.transport.assert_not_called()

    def test_legacy_migration_and_unrelated_service_keep_distinct_authority(self):
        self.entry.pop("managed")
        self.entry.pop("coordinator")
        self.assertNotIn("managed", self.entry)
        sibling = dict(self.entry, id="legacy", name="Unchanged")
        self.t.install(sibling)
        self.assertNotIn("manage", self.api(_CATALOG))
        old, other = self.open(), self.open("legacy")
        self.entry["managed"] = True
        self.t.install(sibling)
        self.assertEqual([r["id"] for r in self.api(_CATALOG)["items"]],["legacy"])
        self.api(self.plan())
        rows = {r["id"]:r for r in self.api(_CATALOG)["items"]}
        self.assertNotEqual(rows["resources"]["revision"], old["revision"])
        self.assertFalse(rows["resources"]["enabled"] or rows["resources"]["subscribed"])
        self.assertTrue(rows["legacy"]["enabled"] and rows["legacy"]["subscribed"])
        self.assertRaises(_DENIED, self.api, dict(setup.CALL,**old))
        self.api(self.plan(False,request=_REQUEST+"remove"))
        self.entry.pop("managed")
        self.t.install(sibling)
        self.reopen()
        self.assertEqual([r["id"] for r in self.api(_CATALOG)["items"]],["legacy"])
        self.assertEqual(self.api(dict(setup.CALL,**other))["item"]["state"],"succeeded")
        self.assertEqual(len(self.t.calls),1)

    def test_replaced_provider_and_grant_need_new_review_and_personal_enable(self):
        plan = self.plan()
        self.entry["server"] = dict(url="https://invalid.example/fixture", token_env="TEST_SECRET")
        self.t.install()
        self.assertRaises(_DENIED, self.api, plan)
        self.api(self.plan())
        first = self.open()
        self.entry["access"]["owner"] = dict(invoke=["availability"])
        self.t.install()
        self.assertFalse(self.api(_CATALOG)["items"])
        self.assertRaises(_DENIED, self.api, dict(setup.CALL,**first))
        self.api(self.plan(request=_REQUEST+"updated"))
        row, = self.api(_CATALOG)["items"]
        self.assertNotEqual(first["revision"],row["revision"])
        self.assertFalse(row["enabled"])
        self.entry["revision"] = "3"
        self.t.install()
        self.assertFalse(self.api(_CATALOG)["items"])
        self.t.transport.assert_not_called()

    def test_replaced_config_during_fresh_check_cannot_apply_previous_preview(self):
        plan = self.plan()
        def validate(token, fresh=False):
            if fresh:
                self.entry["revision"] = "replacement"
                self.t.install()
            return self.t.show[token]
        self.service.identity.validate = validate
        self.assertRaises(_DENIED,self.api, plan)
        self.assertFalse(self.api(_LIST)["items"][0]["installed"])

    def test_reinstall_invalidates_card_pins_updates_and_queued_preferences(self):
        self.api(self.plan())
        target = self.open()
        guest = self.open(actor="guest")
        self.api(dict(setup.CALL,**target))
        post = dict(source=setup.REQ,destination=self.t.dest,**target)
        preview = self.api(dict(action="preview",**post))
        self.api(dict(action="share",mode="live",request_id=setup.REQ+"vote",stamp=preview["stamp"],**post))
        updates = dict(action="updates")
        card, = self.api(updates,"guest")["items"]
        self.assertEqual(card["summary"],setup.ANSWER["summary"])
        from studio import org_app_chat
        from studio.agent_store import digest
        def assert_stamp(expected):
            with self.p.db() as db:
                hub=self.service.apps.read()
                actor=self.t.room.actor
                self.assertEqual(org_app_chat.stamp(db,self.p.now,hub,actor,self.t.room.room),
                    digest([hub.policy(db,self.p.now,actor),expected]))
        with self.p.db() as db:
            sequence=db.execute("SELECT seq FROM org_app_cards WHERE event=%s",(card["event"],)).fetchone()[0]
        assert_stamp(sequence)
        with self.p.db() as db:
            old = self.service.apps.read().policy(db,self.p.now,"guest")
        previous_preferences = {who: self.api(_CATALOG,who)["items"][0]["preference_stamp"]
                                for who in ("owner","guest")}
        self.cycle()
        self.reopen()
        assert_stamp(0)
        with self.p.db() as db:
            current = self.service.apps.read().policy(db,self.p.now,"guest")
        self.assertNotEqual(current, old)
        for who, prior in (("owner",target), ("guest",guest)):
            page = self.api(_CATALOG,who)
            self.assertFalse(page["pins"])
            self.assertFalse(page["items"][0]["enabled"] or page["items"][0]["subscribed"])
            self.assertRaises(_DENIED,self.api,dict(action="preferences",enabled=True,
                preference_stamp=previous_preferences[who],**prior),who)
            self.assertFalse(self.api(updates,who)["items"])
            self.open(actor=who)
            self.assertFalse(self.api(dict(action="shared",destination=self.t.dest),who)["items"])
        self.assertRaises(_DENIED,self.api,dict(action="vote",event=card["event"],stamp=card["stamp"],
                                               request_id=setup.REQ+"guest",choice=0),"guest")
        self.assertEqual(len(self.t.calls),1)

    def test_removed_then_readded_during_setup_blocks_old_request_before_send(self):
        self.api(self.plan())
        target = self.open()
        def setup_delay(*args, before_call):
            self.cycle()
            self.open()
            return self.t.invoke(*args, before_call=before_call)
        self.t.transport.side_effect = setup_delay
        self.assertRaises(_DENIED,self.api,dict(setup.CALL,**target))
        self.assertFalse(self.t.calls)

    def test_remove_during_io_settles_withheld_and_never_repeats(self):
        self.api(self.plan())
        target = self.open()
        def interrupted(*args, before_call):
            reply = self.t.invoke(*args, before_call=before_call)
            self.cycle()
            return reply
        self.t.transport.side_effect = interrupted
        self.assertRaises(_DENIED,self.api,dict(setup.CALL,**target))
        fresh = self.open()
        self.assertRaises(_DENIED,self.api,dict(setup.CALL,**fresh))
        self.assertFalse(self.api(dict(action="results",**fresh))["items"])
        with self.p.db() as db:
            row, = db.execute("SELECT state,summary,data FROM org_app_results").fetchall()
            self.assertEqual(tuple(row), ("withheld","","null"))
        self.assertEqual(len(self.t.calls),1)

    def test_success_and_ambiguous_receipts_survive_removal(self):
        self.api(self.plan())
        target = self.open()
        self.api(dict(setup.CALL,**target))

        def lose(*args, before_call):
            self.t.invoke(*args, before_call=before_call)
            raise TimeoutError()

        self.t.transport.side_effect = lose
        second = dict(setup.CALL,request_id=setup.REQ+"2")
        self.assertEqual(self.api(dict(second,**target))["item"]["state"], "unconfirmed")
        with self.p.db() as db:
            original = [tuple(r) for r in db.execute("SELECT * FROM org_app_results ORDER BY id")]
        self.cycle()
        self.reopen()
        target = self.open()
        for call in (setup.CALL, second):
            self.assertRaises(_DENIED,self.api,dict(call,**target))
        self.assertEqual(len(self.t.calls),2)
        with self.p.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM org_app_results ORDER BY id")], original)

    def test_cold_workspace_preserves_removal_and_original_receipt(self):
        install=self.plan()
        saved=self.api(install)
        self.api(dict(setup.CALL,**self.open()))
        self.api(self.plan(False,request=_REQUEST+"remove"))
        with self.p.db() as db:
            original=tuple(db.execute("SELECT state,summary,data FROM org_app_results").fetchone())
        self.reopen()
        self.assertEqual(self.api(install),saved)
        self.assertFalse(self.api(_CATALOG)["items"])
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_installations").fetchone()[0],2)
            self.assertEqual(tuple(db.execute("SELECT state,summary,data FROM org_app_results").fetchone()),original)
            self.assertFalse(unvalidated_fks(db))
    def test_invalid_config_flags_fail_closed(self):
        for flags in (dict(managed=1), dict(coordinator="yes"), dict(managed=False,coordinator=True)):
            self.entry.update(managed=True,coordinator=True)
            self.entry.update(flags)
            self.t.install()
            self.assertTrue(self.service.apps.read().unavailable)

    def test_one_catalog_snapshot_on_many_installations(self):
        self.t.install(*(dict(self.entry,id="many-"+str(i)) for i in range(200)))
        self.api(self.plan())
        with store.database(self.p.path) as db:
            from tests.native_signed_checks import measured
            statements=[]
            with measured(db,sql=statements):
                rows = self.service.apps.read().catalog(db,self.p.now,"owner",_CATALOG)
            self.assertEqual(len(rows["items"]),1)
            self.assertLessEqual(len(statements),2)

    def test_plain_configuration_adds_no_catalog_queries(self):
        self.entry.pop("managed")
        self.entry.pop("coordinator")
        # The native journal and preferences tables are always installed. Even
        # plain configuration must not reactivate a removed managed ID, or
        # discard an owner's existing preference. Exactly two bounded domain
        # reads cover the whole catalog, independent of configuration size.
        for count in (1, 200):
            with self.subTest(count=count):
                self.t.install(*(dict(self.entry, id="other-"+str(i)) for i in range(count-1)))
                with store.database(self.p.path) as db:
                    statements=[]
                    execute=db.execute
                    def capture(query, params=None):
                        statements.append((" ".join(query.split()),params))
                        return execute(query, params)
                    with patch.object(db,"execute",side_effect=capture):
                        rows = self.service.apps.read().catalog(db, self.p.now, "owner", _CATALOG)
                    self.assertTrue(rows["items"])
                    self.assertNotIn("manage", rows)
                    preferences, journal = statements
                    self.assertEqual(journal[0], "SELECT i.app,i.policy,i.installed,i.epoch FROM unnest(%s::text[]) AS k(app) JOIN LATERAL (SELECT app,policy,installed,epoch FROM org_app_installations WHERE app=k.app ORDER BY id DESC LIMIT 1) i ON TRUE")
                    self.assertEqual(journal[1], ([self.entry["id"]]+["other-"+str(i) for i in range(count-1)],))
                    self.assertEqual(preferences,("SELECT * FROM org_app_preferences WHERE actor=%s",("owner",)))


class InstallationAudience(TestCase):
    def _check(self):
        from contextlib import contextmanager
        from studio import app_directory, agent_peers, org_arrivals
        from tests.independent_fixtures import place
        from tests.test_agent_arrival import PROFILE
        f=setup_fixture(self,SharedApps())
        p=f.p
        def scalar(db,now,hub,item):
            actors=[key for key in item.access if not key.startswith("agent:")]
            actors += [name for name,key in db.execute(
                "SELECT member,public_key FROM org_arrivals WHERE state='placed' AND sponsor=''")
                if "agent:"+key in item.access]
            return sorted({who for actor in actors if (who:=org_apps._identity(db,now,actor,hub.owner))
                           and who[0] in item.access})

        original=store.database
        def measure(actor, candidate):
            steps=[]
            @contextmanager
            def counted(path,write=False):
                from tests.native_signed_checks import measured
                with original(path,write=write) as db:
                    with measured(db,work=steps):
                        yield db
            with patch.object(store,"database",counted), patch.object(app_directory,"_audience",candidate):
                result=f.review(actor=actor)
            return result,sum(steps)

        def compare(actor="owner",wide=False):
            old,prior=measure(actor,scalar)
            new,work=measure(actor,app_directory._audience)
            self.assertEqual(new,old)
            if wide:
                self.assertLess(work*4,prior)
            return new,work

        self.assertEqual(compare()[0]["affected"],3)
        # A retained matching key cannot replace the identity that the final
        # grant check actually uses. Exercise distinct later placement states
        # in a rollback-only synthetic archive; no new provider or seat admission.
        from uuid import uuid4
        with p.db() as db:
            hub=f.service.apps.read()
            item=hub.items["resources"]
            before=scalar(db,p.now,hub,item)
            self.assertIn(f.t.key,{k for k,_ in before})
            row=dict(db.execute("""SELECT * FROM org_arrivals WHERE public_key=%s
                                      AND state='placed' AND sponsor='' ORDER BY id DESC LIMIT 1""",
                                (f.t.key.removeprefix("agent:"),)).fetchone())
            cols=[key for key in row if key!="id"]
            for state,sponsor,matching in (("placed","",False),("placed","",True),
                                           ("left","",True),("placed","synthetic-host",False)):
                with self.subTest(state=state,sponsor=sponsor,matching=matching), db.transaction(force_rollback=True):
                    current=dict(row,identity=uuid4().hex,reference=uuid4().hex,
                                 public_key=row["public_key"] if matching else uuid4().hex+uuid4().hex,
                                 state=state,sponsor=sponsor)
                    db.execute(f"INSERT INTO org_arrivals({','.join(cols)}) VALUES({','.join('%s' for _ in cols)})",
                               tuple(current[k] for k in cols))
                    expected=scalar(db,p.now,hub,item)
                    actual=app_directory._audience(db,p.now,hub,item)
                    self.assertEqual(actual,expected)
                    self.assertNotEqual(actual,before)
                    self.assertEqual(f.t.key in {k for k,_ in actual},bool(sponsor) or state=="placed" and matching)
            self.assertEqual(app_directory._audience(db,p.now,hub,item),before)
        # Place genuine independent signers in a wide reporting tree, with
        # the app configured for their own exact public keys.
        agents=[p.submit(f"Colleague {i:02d}") for i in range(94)]
        founder=agent_peers.Client(p.agent,p.exchange)
        def reviewed():
            # This test is an explicit external SDK traversal, not an agent
            # model prompt. Each mutation uses fresh exact signed chart pages.
            pages=list(founder.placement_pages())
            self.assertTrue(all(page["stamp"]==pages[0]["stamp"] for page in pages))
            rows={row["name"]:row for page in pages for row in page["packet"]["applications"]}
            return pages[0],rows
        chart,rows=reviewed()
        managers=[place(rows[f"Colleague {i:02d}"]["application"],sector=f"Department {i}",rank="manager")
                  for i in range(6)]
        self.assertEqual(founder.place(chart,dict(partial=True,placements=managers),operation="wide-managers")["placed"],6)
        for start in range(6,94,40):
            chart,rows=reviewed()
            reports=[place(rows[f"Colleague {i:02d}"]["application"],rows[f"Colleague {(i-6)//15:02d}"]["application"],
                           sector=f"Department {(i-6)//15}") for i in range(start,min(start+40,94))]
            self.assertEqual(founder.place(chart,dict(partial=True,placements=reports),operation=f"wide-{start}")["placed"],len(reports))
        for agent in agents:
            self.assertEqual(agent_arrival.call(agent,"status",{},p.exchange)["state"],"placed")
            f.entry["access"]["agent:"+agent_arrival.public_key(agent)]=f.entry["access"][f.t.key]
        f.t.install()
        self.assertEqual(compare(wide=True)[0]["affected"],97)
        self.assertEqual(compare("coordinator",wide=True)[0]["affected"],97)
        p.share(False)
        self.assertEqual(compare(wide=True)[0]["affected"],2)
        self.assertEqual(compare("coordinator",wide=True)[0]["affected"],2)
        p.share(True)
        old=f.plan()
        self.assertEqual(agent_arrival.call(agents[-1],"leave",{},p.exchange)["state"],"left")
        self.assertEqual(compare(wide=True)[0]["affected"],96)
        self.assertRaises(_DENIED,f.api,old)
        # Same signer returns in a new seat; the count returns but the exact
        # old preview cannot authorize the replacement placement.
        p.now+=1
        with p.db() as db:
            invitation=org_arrivals.invite(db,p.now,batch=p.batch)
        self.assertEqual(agent_arrival.join(agents[-1],invitation,dict(PROFILE,name="Colleague 93"),p.exchange)["state"],"submitted")
        chart,rows=reviewed()
        replacement=rows["Colleague 93"]
        self.assertFalse(replacement["current"])
        manager=rows["Colleague 05"]
        self.assertTrue(manager["current"])
        self.assertEqual(founder.place(chart,dict(partial=True,placements=[
            place(replacement["application"],manager["application"],"Department 5")]),operation="rejoin")["placed"],1)
        self.assertEqual(compare(wide=True)[0]["affected"],97)
        self.assertRaises(_DENIED,f.api,old)

        # One configured current agent with a large restored archive of
        # retired placements. No history or index is rewritten by a read.
        f.entry["access"]={k:v for k,v in f.entry["access"].items() if not k.startswith("agent:") or k==f.t.key}
        f.t.install()
        expected,small=compare()
        with p.db() as db:
            row=dict(db.execute("SELECT * FROM org_arrivals WHERE state='placed' AND member!='coordinator' LIMIT 1").fetchone())
            cols=list(row)
            base=db.execute("SELECT max(id) FROM org_arrivals").fetchone()[0]
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                personality,interests,active,created_at,retired_at)
                VALUES(%s,'coordinator','engineering','staff',%s,'Former researcher','Global','','',0,1,2)""",
                ((f"retired-{i}",f"Retired {i}") for i in range(12000)))
            db.executemany(f"INSERT INTO org_arrivals({','.join(cols)}) VALUES({','.join('%s' for _ in cols)})",
                (tuple(dict(row,id=base+i+1,member=f"retired-{i}",name=f"Retired {i}",
                    identity=f"{i+1:032x}",public_key=f"{i+1:064x}",reference=f"{i+100000:032x}")[k] for k in cols)
                 for i in range(12000)))
            advance_identity(db,"org_arrivals")
            # Refresh the two populations changed by this archive load. Keep
            # unrelated seat metadata on the same statistics as the baseline.
            db.execute("ANALYZE org_members, org_arrivals")
            schema=indexes(db)
        actual,large=compare()
        self.assertEqual(actual,expected)
        self.assertLessEqual(large,small+100)
        with store.database(p.path) as db:
            self.assertEqual(indexes(db),schema)
        with p.db() as db:
            for index in ("org_active_role","org_arrival_placed_member","org_arrival_member_latest"):
                db.execute("DROP INDEX "+index)
            schema=indexes(db)
        self.assertEqual(compare()[0],expected)
        with store.database(p.path) as db:
            self.assertEqual(indexes(db),schema)
            self.assertFalse(unvalidated_fks(db))
        f.t.transport.assert_not_called()
        f.t.discovery.assert_not_called()

    def test_installation_audience_reuses_current_scope(self):
        self._check()


class OwnerInstallCommit(TestCase):
    """Only a current freshly confirmed owner can commit a new installation journal row."""
    from tests import test_vercel_http as web
    setUp,open,identity,login=(web.VercelHTTP.setUp,web.VercelHTTP.open,
                               web.VercelHTTP.identity,web.VercelHTTP.login)

    def _after_last_fresh_read(self, *, installing):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from psycopg.pq import TransactionStatus
        from studio import cloud
        from studio.agent_store import digest
        from tests.test_vercel_http import API

        entry=dict(id="synthetic-install",name="Synthetic install",provider="Fixture",
                   description="Synthetic read-only configuration.",revision="1",managed=True,
                   server={"command":["/never/run-fixture"]},
                   access={"owner":{"invoke":["lookup"]}})
        path=Path(self.enterContext(TemporaryDirectory()))/"apps.json"
        path.write_text(json.dumps({"installations":[entry]}))
        self.config=replace(self.config,apps_file=str(path))
        self.service=cloud.Service(self.config,self.pool)
        self.client=self.open()
        self.login()
        old=self.client.cookies[cloud.SESSION]
        cold=cloud.Service(self.config,self.pool)
        alternate=self.open(cold)
        self.login(client=alternate)
        other=alternate.cookies[cloud.SESSION]
        self.assertNotEqual(old,other)
        principals=(self.service.identity.validate(old,fresh=True),cold.identity.validate(other,fresh=True))
        self.assertTrue(all(user and user.role=="owner" for user in principals))
        self.assertEqual(principals[0].email,principals[1].email)

        def api(client,data):
            result=client.post(API+"apps",json=data)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()

        def plan(client,desired,request):
            data=dict(action="install_preview",app=entry["id"],installed=desired)
            preview=api(client,data)
            self.assertEqual(preview["affected"],1)
            return dict(data,action="install_change",preview=preview["preview"],request_id=request)

        if not installing:
            initial=plan(alternate,True,"managed_setup_fixture")
            self.assertTrue(api(alternate,initial)["receipt"]["installed"])
        data=plan(self.client,installing,"managed_commit_fixture")
        workspace=self.service.swarm.db_path
        def rows():
            with store.database(workspace) as db:
                return [tuple(r) for r in db.execute("SELECT * FROM org_app_installations ORDER BY id")]
        before=rows()
        revision=workspace.revision()
        staged=[]
        auth=self.service.identity
        validate=auth.validate

        def revoke_after_read(token, *, fresh=False):
            user=validate(token,fresh=fresh)
            pg=getattr(self.pool.local,"connection",None)
            if fresh and token==old and user and pg is not None and not staged:
                row=pg.execute("""SELECT app,policy,installed,epoch,curator,request,checksum
                    FROM org_app_installations WHERE curator=%s AND request=%s""",
                    (self.service.apps.owner,data["request_id"])).fetchone()
                if row:
                    self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                    self.assertEqual((row[0],row[1],row[2],row[4],row[5],row[6]),
                        (entry["id"],org_apps.Installation.configured(entry).profile["revision"],
                         int(installing),self.service.apps.owner,data["request_id"],digest(data)))
                    self.assertRegex(row[3],r"^[0-9a-f]{32}$")
                    staged.append(row)
                    def revoke():
                        self.assertEqual(rows(),before)
                        self.assertEqual(workspace.revision(),revision)
                        cold.identity.logout(old)
                        self.assertIsNone(cold.identity.validate(old))
                        self.assertIsNotNone(cold.identity.validate(other,fresh=True))
                    with ThreadPoolExecutor(max_workers=1) as worker:
                        worker.submit(revoke).result(timeout=5)
            return user

        with patch.object(auth,"validate",side_effect=revoke_after_read):
            response=self.client.post(API+"apps",json=data)
        self.assertEqual(len(staged),1,"The actual final fresh read did not observe a staged installation write.")
        after=rows()
        if response.status_code==200:
            self.assertEqual(len(after),len(before)+1)
            self.assertEqual(workspace.revision(),revision+1)
            self.assertEqual(after[:-1],before)
            self.assertEqual(self.client.get(API+"session").status_code,401)
            self.assertEqual(alternate.get(API+"session").status_code,200)
            self.fail("Managed installation committed after logout before fresh commit.")
        self.assertEqual((response.status_code,after,workspace.revision()),(428,before,revision),
                         (response.text,staged))
        self.assertEqual(self.client.get(API+"session").status_code,401)
        self.assertEqual(alternate.get(API+"session").status_code,200)
        first=api(alternate,data)
        self.assertEqual(first["receipt"]["installed"],installing)
        self.assertEqual(first["receipt"]["request_id"],data["request_id"])
        committed=rows()
        self.assertEqual(len(committed),len(before)+1)
        self.assertEqual(workspace.revision(),revision+1)
        self.assertEqual(api(alternate,data),first)
        self.assertEqual(rows(),committed)
        self.assertEqual(workspace.revision(),revision+1)
        self.assertEqual(alternate.post(API+"apps",json=dict(data,installed=not installing)).status_code,409)
        self.assertEqual(rows(),committed)

    def test_install_cannot_commit_after_the_last_fresh_read(self):
        self._after_last_fresh_read(installing=True)

    def test_removal_cannot_commit_after_the_last_fresh_read(self):
        self._after_last_fresh_read(installing=False)
