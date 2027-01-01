"""Offline Apps adapters and their original signed receivers, on disposable workspaces."""

from dataclasses import replace
import json
import os
from re import fullmatch
from psycopg import sql
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival as wire, agent_hiring, agent_peer_compute, agent_resources
from studio import agent_inference, agent_models, agent_studio_turn, model as model_contract
from studio.agent import Agent
from studio import app_resources, org_apps, org_arrivals, org_peer_compute as cpu, org_peer_resources
from studio import cloud, cloud_apps, cloud_assembly
from studio import org_peer_access, org_peer_services, org_shared_work, org_store
from studio.agent_store import digest
from studio.app_native import ConfirmAccount, Context
from tests import test_agent_host, test_peer_compute as sample, test_peer_resources, test_peer_services
from tests.test_agent_arrival import PROFILE
from tests.test_agent_hiring import NOW
from tests.native_pg_metrics import measure_reads, plan_blocks
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions
from tests.test_cloud_email_invites import ORIGIN
from tests.test_independent_founder import Independent
from tests.test_peer_resources import Resources as ResourceFixture


def menu(ctx):
    return {f"{app.id}.{tool.name}": tool for app in app_resources.APPS for tool in app.offer(ctx)}


def member(db, now, deployment, agent):
    row = db.execute("SELECT * FROM org_arrivals WHERE identity=%s AND state='placed'", (agent.identity,)).fetchone()
    return Context(db, now, row["member"], deployment=deployment, row=row)


def directory(ctx):
    registry = org_apps.Hub(native=app_resources.APPS)
    view = registry.read()
    view.attach(ctx, registry.native)
    return view


def selected(ctx, name):
    app, command = name.split(".")
    access = directory(ctx).access(ctx.db, ctx.now, ctx.actor, "studio." + app)
    if not access or not access.enabled or not access.permits("invoke", command):
        raise org_store.Conflict("This tool is unavailable.")
    return access.native, access.native.tools[command].describe()


def _native_comparison(db, now, packet, deployment):
    """Run the actual domain handler against the same untouched native state.

    Only this isolated, exclusive test schema may restore its own sequence
    positions after rolling back the comparison. PostgreSQL sequence allocation
    is deliberately nontransactional; the real signed App must receive exactly
    the same identity values that the original signed domain request received.
    """
    schema,=db.execute("SELECT current_schema()").fetchone()
    assert db.write and not db.scoped and fullmatch(r"test_[0-9a-f]{32}",schema)
    # Verify all persistent shared rows, receipts, grants and revision after
    # rollback. This is test-only synthetic data; no copied database image.
    def catalog():
        return list(map(tuple,db.execute("""SELECT relname,relkind FROM pg_class c JOIN pg_namespace n ON
            n.oid=c.relnamespace WHERE n.nspname=%s ORDER BY relname""",(schema,))))
    prior_catalog=catalog()
    tables=[name for name,kind in prior_catalog if kind in ("r","p")]
    rows_query=sql.SQL(" UNION ALL ").join(sql.SQL("SELECT {} AS name, coalesce(array_agg(to_jsonb(r)::text "
        "ORDER BY to_jsonb(r)::text),ARRAY[]::text[]) FROM {} r").format(sql.Literal(name),sql.Identifier(schema,name))
        for name in tables)
    def rows():
        return dict(map(tuple,db.execute(rows_query)))
    names=[name for name,kind in prior_catalog if kind=="S"]
    def sequences():
        return {name:tuple(db.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(
            sql.Identifier(schema,name))).fetchone()) for name in names}
    prior_rows,prior_sequences=rows(),sequences()
    try:
        with db.transaction(force_rollback=True):
            receipt=org_arrivals.exchange(db,now,packet,handler=True,deployment=deployment)
            expected=wire._verify(packet["workspace"],b"reply",receipt)["result"]
    except ValueError as exc:
        expected=type(exc)
    finally:
        assert catalog()==prior_catalog, "Native comparison changed fixture schema"
        for name,current in sequences().items():
            if current!=prior_sequences[name]:
                db.execute("SELECT setval(%s::regclass,%s,%s)",(
                    sql.Identifier(schema,name).as_string(),*prior_sequences[name]))
        assert sequences()==prior_sequences, "Native comparison changed fixture identity allocation"
        assert rows()==prior_rows, "Native comparison changed fixture authority or receipts"
    return expected


def signed(db, now, deployment, agent, name, *, key="", **args):
    """Compare the actual signed native App with its actual domain receiver."""
    ctx = member(db, now, deployment, agent)
    offer, tool = selected(ctx, name)

    def transport(request):
        row, fields, request_id, signer = org_arrivals.application(db, request)
        packet = dict(agent_apps.domain(fields), signature=fields["data"]["proof"])
        expected = _native_comparison(db,now,packet,deployment)
        current, _ = selected(replace(ctx, row=row), name)
        try:
            result = current.execute(fields["data"], SimpleNamespace(fields=fields)).data
        except ValueError as exc:
            if type(exc) is expected:
                raise
            raise AssertionError("Only the native tool refused this request.") from exc
        if expected != result:
            raise AssertionError("The native and direct signed receipts differ.")
        db.execute("UPDATE org_arrivals SET serial=%s WHERE id=%s", (fields["serial"], row["id"]))
        return org_arrivals.reply(row, "placed", request_id, signer, dict(item=result))

    with agent.store() as local:
        transport.studio_origin = wire._link(local)["origin"]
    return agent_apps.Client(agent, transport).call(offer.app.profile(), tool, args,
                                                    request_id=key or agent_apps.request_id())

def tools(client, name):
    app = next(a for a in client.catalog()["items"] if a["id"] == "studio." + name)
    return app, {t["name"]: t for t in client.tools(app)["items"]}


class Resources(TestCase):
    setUp = test_peer_resources.Resources.setUp
    tearDown = test_peer_resources.Resources.tearDown
    read = test_peer_resources.Resources.read

    def run_as(self, agent, name, **args):
        f = self.f
        with f.db(True) as db:
            return signed(db, f.now, f.service.config.deployment, agent, name, **args)

    def owner(self, name, *, key="", **args):
        f = self.f
        with f.db(True) as db:
            ctx = Context(db, f.now, "owner", deployment=f.service.config.deployment, request_id=key)
            offer, tool = selected(ctx, name)
            spec = offer.tools[tool["name"]]
            self.assertFalse(spec.channel)
            if spec.write or name.endswith(".inspect"):
                self.assertTrue(spec.fresh and spec.controls and offer.app.controls)
            data = dict(tool=spec.name, version=tool["version"], arguments=args,
                        request_id=key or agent_apps.request_id())
            return offer.execute(data, SimpleNamespace(controls=True, fresh=lambda: True)).data

    def test_discovery_no_effects_or_role_fallback(self):
        f = self.f
        with f.db() as db:
            ctx = member(db, f.now, f.service.config.deployment, self.agent)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            tools = menu(ctx)
            self.assertIn("studio.resources.catalog", tools)
            self.assertIn("studio.compute.status", tools)
            self.assertNotIn("studio.compute.submit", tools)
            self.assertNotIn("studio.resources.restrict", tools)
            self.assertNotIn("studio.services.request", tools)
            self.assertNotIn("studio.hosts.request", tools)
            self.assertFalse(menu(replace(ctx, row=None)))
            self.assertFalse(menu(replace(ctx, row=None, actor="human-guest")))
            self.assertFalse(menu(replace(ctx, row=dict(ctx.row, sponsor="hosted"))))
            self.assertFalse(menu(replace(ctx, actor="coordinator")))
            self.assertFalse(any(t.command.startswith("host_") and t.command != "host_result"
                                 for t in tools.values()))
            self.assertTrue(cpu.installed(db))
            self.assertFalse(db.execute("SELECT 1 FROM org_peer_cpu_grants LIMIT 1").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_peer_cpu_jobs LIMIT 1").fetchone())

    def test_owner_controls_require_fresh_session_and_control_lock(self):
        event = self.read()["use"]
        with self.f.db(True) as db:
            ctx = Context(db, self.f.now, "owner", deployment=self.f.service.config.deployment)
            offer, tool = selected(ctx, "resources.restrict")
            args = dict(batch=self.batch, id=event, reason="Check stale sources")
            data = dict(tool=tool["name"], version=tool["version"], arguments=args,
                        request_id=agent_apps.request_id())
            with self.assertRaises(ConfirmAccount):
                offer.execute(data, SimpleNamespace(controls=True, fresh=lambda: False))
            with self.assertRaises(org_store.Conflict):
                offer.execute(data, SimpleNamespace(controls=False, fresh=lambda: True))
            self.assertTrue(org_peer_resources.allowed(db, self.f.now, self.member, "knowledge"))

    def test_personal_disable_is_separate_from_cpu_quota_and_permission(self):
        self.allow_cpu()
        with self.f.db(True) as db:
            ctx = member(db, self.f.now, self.f.service.config.deployment, self.agent)
            initial = directory(ctx).access(db, self.f.now, self.member, "studio.compute")
            target = dict(action="preferences", app="studio.compute", revision=initial.profile()["revision"])
            directory(ctx).preferences(db, self.f.now, self.member, dict(target, enabled=False))
            with self.assertRaises(org_store.Conflict):
                selected(ctx, "compute.submit")
            self.assertFalse(directory(ctx).access(db, self.f.now, self.member, "studio.compute").enabled)
            directory(ctx).preferences(db, self.f.now, self.member, dict(target, enabled=True))
        self.assertEqual(self.run_as(self.agent, "compute.status")["grants"][0]["used"], 0)

    def test_use_page_checks_each_seat_in_one_roster(self):
        first = self.read()["use"]
        grant = self.manager.catalog()["resources"]["knowledge"]
        self.manager.knowledge(grant=grant, purpose="Check support information", query="Compiler")
        with self.f.db() as db, patch.object(org_peer_access, "Scope", wraps=org_peer_access.Scope) as snapshots:
            before = app_resources.owner_uses(db, self.f.now)
            self.assertEqual([e["allowed"] for e in before["events"]], [True, True])
            self.assertEqual(snapshots.call_count, 1)
        self.manager.restrict(first, operation="hold", reason="Review the source")
        after = self.owner("resources.uses")
        self.assertEqual([e["allowed"] for e in after["events"]], [True, False])
        self.assertEqual([e["blocked"] for e in after["events"]], [False, True])

    def test_owner_hold_and_restore_are_the_same_decision_in_settings_and_apps(self):
        event = self.read()["use"]
        args = dict(batch=self.batch, id=event, reason="Confirm selected source")
        key = agent_apps.request_id()
        self.f.api(dict(args, action="resource_restrict", operation=key))
        decision = self.owner("resources.restrict", key=key, **args)
        self.assertEqual((decision["action"], decision["event"]), ("restrict", event))
        with self.assertRaises(org_store.Conflict):
            self.owner("resources.restrict", key=key, **dict(args, reason="Different purpose"))

        release = agent_apps.request_id()
        self.owner("resources.restore", key=release, **args)
        current = self.reader.catalog()["resources"]["knowledge"]
        self.f.api(dict(args, action="resource_restore", operation=release))
        self.f.api(dict(args, action="resource_restrict", operation=key))
        self.assertEqual(self.reader.catalog()["resources"]["knowledge"], current)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0], 2)

    def test_receipt_inspection_hold_and_owner_restore(self):
        token = self.run_as(self.agent, "resources.catalog")["resources"]["knowledge"]
        event = self.read(token)["use"]
        page = self.owner("resources.uses")
        self.assertEqual(page, test_peer_resources.Resources.board(self))
        signed_page = self.run_as(self.f.agent, "resources.uses")
        self.assertEqual(page["events"], signed_page["events"])
        checked = self.run_as(self.f.agent, "resources.inspect", id=event)
        agent_resources.verify(checked, workspace=self.reader.workspace, event=event)
        self.assertEqual(checked, self.owner("resources.inspect", batch=page["batch"], id=event))
        hold = dict(id=event, key="review-receipt-01", reason="Check stale sources")
        receipt = self.run_as(self.f.agent, "resources.restrict", **hold)
        self.assertEqual(self.manager.restrict(event, operation=hold["key"], reason=hold["reason"]), receipt)
        with self.assertRaises(ValueError):
            self.read(token)
        restore = dict(id=event, reason="Corrected the sources", key="restore-access-01")
        with self.assertRaises(org_store.Conflict):
            self.owner("resources.restore", batch="old", **restore)
        first = self.owner("resources.restore", batch=self.batch, **restore)
        self.assertEqual(self.owner("resources.restore", batch=self.batch, **restore), first)
        self.assertNotEqual(token, self.reader.catalog()["resources"]["knowledge"])
        with self.assertRaises(ValueError):
            self.read(token)
        self.owner("resources.restrict", batch=self.batch, **dict(hold, id=self.read()["use"]))
        self.assertNotIn("knowledge", self.reader.catalog()["resources"])
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0], 3)

    def test_manager_decision_receipt_after_pause(self):
        self.read()
        grant = self.manager.catalog()["grant"]
        page = self.run_as(self.f.agent, "resources.review", grant=grant)
        target, = page["offered"]
        choice = dict(grant=grant, target=target, stamp=page["offered"][target], reason="Excessive use")
        key = "resolve-event-01"
        result = self.run_as(self.f.agent, "resources.decision", key=key, **choice)
        self.assertEqual(result, {"state": "restricted"})
        with self.f.db(True) as db:
            org_shared_work.change(db, self.f.now, org_store.settings(db)["goal"], False)
        checksum = digest(dict(choice, action="supervise", operation=key))
        reply = self.run_as(self.f.agent, "resources.receipt", operation=key, checksum=checksum)
        self.assertEqual(reply, dict(committed=True, result=result))
        with self.f.db() as db:
            ctx = member(db, self.f.now, "test", self.f.agent)
            self.assertEqual(set(menu(ctx)), {"studio.resources.receipt"})

    def test_signed_restriction_and_fresh_owner_restore_on_apps(self):
        f = self.f
        f.service.apps = org_apps.Hub(native=app_resources.APPS)
        f.user.expires_at = f.now + 200
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: f.now)))
        event = self.read()["use"]
        client = agent_apps.Client(f.agent, f.send)
        app, ops = tools(client, "resources")
        view = client.call(app, ops["inspect"], dict(id=event), request_id=agent_apps.request_id())["data"]
        self.assertEqual(view, self.manager.inspect(event))
        key = agent_apps.request_id()
        body = dict(id=event, reason="Check the cited documents")
        ruling = client.call(app, ops["restrict"], body, request_id=key)["data"]
        self.assertEqual(self.manager.restrict(event, operation=key, reason=body["reason"]), ruling)
        self.assertNotIn("knowledge", self.reader.catalog()["resources"])
        with f.db() as db:
            owner, operation = selected(Context(db, f.now, "owner"), "resources.restore")
        data = dict(action="call", app=owner.app.id, revision=owner.app.profile()["revision"],
                    tool="restore", version=operation["version"], request_id=agent_apps.request_id(),
                    arguments=dict(batch=self.batch, id=event, reason="Checked the sources"))
        reply = cloud.Service.handle(f.service, "apps", data, f.session, "", "")
        self.assertEqual(json.loads(reply.body)["item"]["data"]["action"], "restore")
        self.assertIn("knowledge", self.reader.catalog()["resources"])

    def allow_cpu(self):
        with self.f.db(True) as db:
            sample.sample(db, self.f.now)
        current = self.owner("compute.overview")
        who = next(a for a in current["actors"] if a["actor"] == self.member)
        self.assertEqual(current["hosts"], self.f.api()["compute"]["hosts"])
        terms = dict(member=self.member, scope=who["scope"], slot=sample.SLOT, revision=1, limit=1,
                     minutes=20, batch=current["batch"], key="owner-permit-001")
        with self.assertRaises(org_store.Conflict):
            self.owner("compute.grant", **dict(terms, scope="0" * 64))
        grant = self.owner("compute.grant", **terms)
        self.assertEqual(self.owner("compute.grant", **terms), grant)
        token = self.run_as(self.agent, "compute.status")["grants"][0]
        self.assertEqual(token["id"], grant["id"])
        return token

    def test_settings_recovers_apps_permission_without_a_second_approval_or_pre_read(self):
        with self.f.db(True) as db:
            sample.sample(db, self.f.now)
        seat = next(a for a in self.owner("compute.overview")["actors"] if a["actor"] == self.member)
        key = agent_apps.request_id()
        terms = dict(scope=seat["scope"], slot=sample.SLOT, revision=1, limit=2, minutes=20, batch=self.batch)
        receipt = self.owner("compute.grant", key=key, member=self.member, **terms)
        request = dict(terms, action="compute_grant", operation=key, actor=self.member)
        with patch.object(cpu, "owner", wraps=cpu.owner) as overview:
            grant, = self.f.api(request)["compute"]["grants"]
            overview.assert_called_once()
        self.assertEqual((grant["id"], grant["limit"], grant["used"]), (receipt["id"], 2, 0))
        self.f.api(dict(request, limit=3), expected=409)
        self.f.api(dict(request, batch="older"), expected=409)
        self.assertEqual(self.f.api()["compute"]["grants"], [grant])

    def test_cpu_one_reservation_one_execution_same_attestation(self):
        token = self.allow_cpu()
        args = dict(grant=token["grant"], program=sample.PROGRAM, purpose=sample.PURPOSE, key="sample-request-01")
        queued = self.run_as(self.agent, "compute.submit", **args)
        self.assertEqual(queued, self.run_as(self.agent, "compute.submit", **args))
        status = self.run_as(self.agent, "compute.status")
        self.assertEqual((status["grants"][0]["used"], status["jobs"]), (1, [queued]))
        report = self.run_as(self.f.agent, "compute.overview")
        self.assertNotIn(sample.PROGRAM, str(report))
        self.assertNotIn(token["grant"], str(report))
        f = self.f
        with f.db(True) as db:
            deployment = f.service.config.deployment
            item = cpu.claim(db, f.now, sample.SLOT, 1, sample.IMAGE, deployment=deployment)
            self.assertTrue(cpu.preflight(db, f.now, sample.SLOT, 1, item, deployment=deployment))
            self.assertFalse(cpu.preflight(db, f.now, sample.SLOT, 1, item, deployment=deployment))
            self.assertTrue(cpu.finish(db, f.now, sample.SLOT, 1, item, "[10,4]"))
        job = queued["id"]
        done = self.run_as(self.agent, "compute.pull", grant=token["grant"], id=job)
        inspected = self.owner("compute.inspect", batch=self.batch, id=job)
        self.assertEqual(self.run_as(f.agent, "compute.inspect", id=job), inspected)
        self.assertEqual(f.api(dict(action="compute_inspect", batch=self.batch, id=job))["inspection"], inspected)
        self.assertEqual(done["proof"], inspected["proof"])
        facts = agent_peer_compute.verify(inspected, workspace=self.reader.workspace, job=job)
        self.assertEqual((facts["output"], facts["operation"]), ("[10,4]", args["key"]))

    def test_cpu_owner_revoke_cancels_before_claim(self):
        token = self.allow_cpu()
        self.run_as(self.agent, "compute.submit", key="sample-request-01", grant=token["grant"],
                    program=sample.PROGRAM, purpose=sample.PURPOSE)
        args = dict(batch=self.batch, id=token["id"], key="owner-revoke-001")
        proof = self.owner("compute.revoke", **args)
        self.assertEqual(proof["state"], "revoked")
        self.assertEqual(self.owner("compute.revoke", **args), proof)
        self.assertEqual(self.owner("compute.overview")["jobs"][0]["state"], "cancelled")
        self.assertEqual(self.run_as(self.agent, "compute.status")["grants"], [])

    def test_cpu_supervisor_revokes_only_current_permission(self):
        grant = self.allow_cpu()
        args = dict(id=grant["id"], key="manager-revoke-01", reason="Capacity pressure")
        result = self.run_as(self.f.agent, "compute.revoke", **args)
        self.assertEqual(result, self.run_as(self.f.agent, "compute.revoke", **args))
        self.assertEqual(result["request"]["data"]["operation"], args["key"])
        self.assertEqual(self.run_as(self.agent, "compute.status")["grants"], [])

    def test_portal_and_signed_apps_cpu_recover_exact_operation(self):
        f, service = self.f, self.f.service
        service.apps = org_apps.Hub(native=app_resources.APPS)
        f.user.expires_at = f.now + 200
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: f.now)))
        with f.db(True) as db:
            sample.sample(db, f.now)

        def owner(action, **data):
            answer = cloud.Service.handle(service, "apps", dict(action=action, **data), f.session, "", "")
            self.assertEqual(answer.status_code, 200)
            return json.loads(answer.body)

        app = next(a for a in owner("catalog")["items"] if a["id"] == "studio.compute")
        target = dict(app=app["id"], revision=app["revision"])
        ops = {t["name"]: t["version"] for t in owner("tools", **target)["items"]}

        def apply(tool, key, **args):
            return owner("call", **target, tool=tool, version=ops[tool],
                         arguments=args, request_id=key)["item"]

        report = apply("overview", agent_apps.request_id())["data"]
        seat = next(a for a in report["actors"] if a["actor"] == self.member)
        terms = dict(batch=report["batch"], member=self.member, scope=seat["scope"], slot=sample.SLOT,
                     revision=1, limit=1, minutes=20)
        consent, request = agent_apps.request_id(), agent_apps.request_id()
        grant = apply("grant", consent, **terms)["data"]
        service.identity.validate.assert_any_call(f.session, fresh=True)
        self.assertEqual(apply("grant", consent, **terms), owner("receipt", **target, request_id=consent)["item"])
        client = agent_apps.Client(self.agent, f.send)
        cpu_app, ops_cpu = tools(client, "compute")
        status = client.call(cpu_app, ops_cpu["status"], {}, request_id=agent_apps.request_id())["data"]
        token, = status["grants"]
        self.assertEqual(token["id"], grant["id"])
        program = dict(purpose=sample.PURPOSE, grant=token["grant"], program=sample.PROGRAM)

        def lose_after_commit(packet):
            f.send(packet)
            raise TimeoutError()

        with self.assertRaises(TimeoutError):
            agent_apps.Client(self.agent, lose_after_commit).call(cpu_app, ops_cpu["submit"], program,
                                                                  request_id=request)
        cold = agent_apps.Client(self.agent, f.send)
        receipt = cold.receipt(cpu_app, request)
        self.assertEqual(receipt["state"], "succeeded")
        self.assertNotIn("data", receipt)
        self.assertEqual(cold.call(cpu_app, ops_cpu["submit"], program, request_id=request), receipt)
        status = cold.call(cpu_app, ops_cpu["status"], {}, request_id=agent_apps.request_id())["data"]
        job, = status["jobs"]
        self.assertEqual((job["state"], status["grants"][0]["used"]), ("queued", 1))
        inspected = apply("inspect", agent_apps.request_id(), batch=report["batch"], id=job["id"])["data"]
        self.assertEqual(inspected["request"]["data"]["operation"], request)
        self.assertEqual(inspected["request"]["action"], "compute")
        self.assertEqual(inspected, f.api(dict(action="compute_inspect", batch=self.batch, id=job["id"]))["inspection"])
        with f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_grants").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_results WHERE data!='null'").fetchone()[0], 0)


class Services(TestCase):
    def setUp(self):
        self.s = s = test_peer_services.SignedServices()
        self.addCleanup(s.doCleanups)
        s.setUp()
        s.share()
        s.approve()

    def call(self, name, **args):
        s = self.s
        with s.w.db(write=True) as db:
            return signed(db, s.w.now, s.deployment, s.w.reopen(0), "services." + name, **args)

    def plan(self):
        page = self.call("list")
        self.assertEqual(page, self.s.menu())
        service, = page["services"]
        args = dict(grant=page["grant"], grant_id=service["grant_id"], revision=service["revision"],
                    target=service["target"], method="check", arguments=dict(id="private-input"),
                    purpose="Verify the release candidate.")
        preview = self.call("preview", **args)
        self.assertEqual(preview["max_micros"], 80)
        self.assertEqual(self.s.usage(), (0, 0, 0))
        self.s.transport.assert_not_called()
        return dict(args, digest=preview["digest"], key="service-request-001")

    def test_preview_charge_once_and_collect_after_reopen(self):
        s, args = self.s, self.plan()
        first = self.call("request", **args)
        self.assertEqual(first, self.call("request", **args))
        self.assertEqual(s.usage(), (0, 80, 1))
        s.transport.assert_not_called()
        self.assertTrue(s.tick())
        self.assertFalse(s.tick())
        done = self.call("result", grant=args["grant"], operation=args["key"])
        self.assertEqual(done["response"], {"state": "worker-only"})
        self.assertEqual(s.usage(), (25, 0, 1))
        s.transport.assert_called_once()
        with s.w.db() as db:
            event, = org_peer_resources.overview(db, s.parent, s.w.now)["events"]
            view = org_peer_resources.inspect(db, s.w.now, s.parent, event["id"])
            self.assertEqual(view["service"]["receipt"], done["receipt"])
            for private in ("private-input", "worker-only", test_peer_services._KEY):
                self.assertNotIn(private, str(view))
        s.revoke()
        receipt = self.call("result", grant=args["grant"], operation=args["key"])
        self.assertNotIn("response", receipt)
        self.assertEqual(receipt["receipt"], done["receipt"])

    def test_precommit_rollback_then_withdrawal_does_not_dispatch(self):
        s, args = self.s, self.plan()
        with self.assertRaises(InterruptedError), s.w.db(write=True) as db:
            signed(db, s.w.now, s.deployment, s.w.reopen(0), "services.request", **args)
            raise InterruptedError()
        self.assertEqual(s.usage(), (0, 0, 0))
        self.assertEqual(self.call("request", **args)["state"], "queued")
        s.revoke()
        self.assertTrue(s.tick())  # The worker records a hold without calling the service.
        self.assertEqual(self.call("result", grant=args["grant"], operation=args["key"])["state"], "held")
        self.assertEqual(s.usage(), (0, 0, 1))
        self.assertFalse(s.tick())
        s.transport.assert_not_called()

    def test_unknown_after_dispatch_keeps_reservation_without_resend(self):
        s, args = self.s, self.plan()
        self.call("request", **args)
        s.transport.side_effect = test_peer_services.PowerLoss
        with self.assertRaises(test_peer_services.PowerLoss):
            s.tick()
        s.w.now += 121
        self.assertTrue(s.tick())
        self.assertEqual(self.call("request", **args)["state"], "unknown")
        with self.assertRaises(org_store.Conflict):
            self.call("request", **dict(args, purpose="Reusing an earlier operation"))
        self.assertEqual(self.call("result", grant=args["grant"], operation=args["key"])["state"], "unknown")
        self.assertFalse(s.tick())
        self.assertEqual(s.usage(), (0, 80, 1))
        s.transport.assert_called_once()

    def test_replaced_plan_denied_on_both_paths(self):
        args = self.plan()
        with self.assertRaises(org_store.Conflict):
            self.call("request", **dict(args, arguments=dict(id="changed-input")))
        self.assertEqual(self.s.usage(), (0, 0, 0))
        self.s.transport.assert_not_called()

    def test_approval_scopes_both_recipients_once_per_preview(self):
        s = self.s
        with s.w.db() as db:
            placed = [r[0] for r in db.execute("SELECT member FROM org_arrivals WHERE state='placed' AND sponsor='' ORDER BY id")]
            self.assertTrue(set(s.w.members) <= set(placed))
            expected = [(member, org_peer_resources.token(db, s.w.now, member, "services"))
                        for member in placed]
            with patch.object(org_peer_access, "Scope", wraps=org_peer_access.Scope) as snapshots:
                preview = org_peer_services.approval(db, s.w.now, s.deployment)
                self.assertEqual(preview, [s.deployment, expected])
                self.assertEqual(snapshots.call_count, 1)
        with s.w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (s.w.members[1],))
            _, changed = org_peer_services.approval(db, s.w.now, s.deployment)
            self.assertEqual(changed, [(member, None if member == s.w.members[1] else scope)
                                      for member, scope in expected])
        s.share(False)
        with s.w.db() as db:
            self.assertIsNone(org_peer_services.approval(db, s.w.now, s.deployment))

    def test_apps_request_recovered_by_direct_signed_client_keeps_original_use(self):
        s, plan = self.s, self.plan()
        s.w.service.apps = org_apps.Hub(native=app_resources.APPS)
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: s.w.now)))
        client = agent_apps.Client(s.w.reopen(0), s.w.transport)
        app, ops = tools(client, "services")
        key = plan.pop("key")
        first = client.call(app, ops["request"], plan, request_id=key)["data"]
        direct = dict(plan, action="request", operation=key)
        with patch.object(org_peer_resources, "_record", side_effect=AssertionError("Repeated use")):
            self.assertEqual(s.call(direct), first)
            self.assertTrue(s.tick())
            done = s.call(direct)
            self.assertEqual(done["response"], {"state": "worker-only"})
            s.denied(dict(direct, purpose="Another task"))
        self.assertEqual(s.usage(), (25, 0, 1))
        s.transport.assert_called_once()
        with s.w.db() as db:
            item, = org_peer_resources.overview(db, s.parent, s.w.now)["events"]
            self.assertEqual((item["reference"], item["state"]), (first["id"], "succeeded"))
            self.assertNotIn("private-input", str(item))

    def test_apps_sdk_preview_and_recovery_charge_once(self):
        s = self.s
        s.w.service.apps = org_apps.Hub(native=app_resources.APPS)
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: s.w.now)))
        client = agent_apps.Client(s.w.reopen(0), s.w.transport)
        app, ops = tools(client, "services")
        page = client.call(app, ops["list"], {}, request_id=agent_apps.request_id())["data"]
        service, = page["services"]
        args = dict(grant=page["grant"], grant_id=service["grant_id"], revision=service["revision"],
                    target=service["target"], method="check", arguments=dict(id="private-input"),
                    purpose="Verify the release candidate.")
        estimate = client.call(app, ops["preview"], args, request_id=agent_apps.request_id())["data"]
        self.assertEqual(s.usage(), (0, 0, 0))
        key = agent_apps.request_id()
        plan = dict(args, digest=estimate["digest"])
        request = client.call(app, ops["request"], plan, request_id=key)["data"]
        cold = agent_apps.Client(s.w.reopen(0), s.w.transport)
        self.assertEqual(cold.call(app, ops["request"], plan, request_id=key), cold.receipt(app, key))
        self.assertEqual(s.usage(), (0, 80, 1))
        s.transport.assert_not_called()
        self.assertTrue(s.tick())
        lookup = dict(operation=key, grant=page["grant"])
        result = cold.call(app, ops["result"], lookup, request_id=agent_apps.request_id())["data"]
        self.assertEqual(result, s.call(dict(lookup, action="result")))
        self.assertEqual((result["id"], result["state"], s.usage()), (request["id"], "succeeded", (25, 0, 1)))
        s.transport.assert_called_once()


class CurrentResourceCohort(TestCase):
    def test_active_approval_and_cpu_views_ignore_archives(self):
        self._cohort()


    def _cohort(self):
        from studio import cloud_learning, cloud_services, org_coord_events
        from tests.peer_workspace import peer_workspace
        self.enterContext(patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":test_peer_services._KEY,
            "CLOUD_SERVICE_CONNECTIONS":json.dumps([test_peer_services.profile("service_read")])}))
        send=self.enterContext(patch.object(cloud_services,"_exchange",side_effect=AssertionError("No provider call")))
        w=self.enterContext(peer_workspace())
        deployment=w.service.config.deployment
        actor,reader=w.members

        def nodes(plan):
            yield plan
            for child in plan.get("Plans",()):
                yield from nodes(child)

        def snapshot():
            with w.db() as db:
                scope=org_peer_access.Scope(db,w.now,"owner",owner=True)
                with measure_reads() as work, patch.object(db,"execute",wraps=db.execute) as lookup:
                    rows=org_coord_events.current_placements(db,scope._members)
                self.assertEqual(lookup.call_count,1)
                self.assertEqual(len(work.statements),1)
                requested,=lookup.call_args.args[1]
                self.assertCountEqual(requested,scope._members)
                plan,=work.plans
                self.assertEqual(plan["Actual Rows"]*plan["Actual Loops"],len(rows))
                arrivals,=[n for n in nodes(plan) if n.get("Relation Name")=="org_arrivals"]
                self.assertEqual(arrivals["Node Type"],"Index Scan",plan)
                self.assertEqual(arrivals["Index Name"],"org_arrival_member_latest",plan)
                self.assertEqual(arrivals["Scan Direction"],"Backward",plan)
                self.assertRegex(arrivals["Index Cond"],r'\bmember\s*=\s*(?:[A-Za-z_][A-Za-z0-9_]*\.)?member\b')
                self.assertEqual(arrivals["Actual Loops"],len(requested),plan)
                self.assertLessEqual(arrivals["Actual Rows"],1,plan)
                self.assertFalse(arrivals.get("Filter"),plan)
                self.assertFalse(any(arrivals.get(k,0) for k in (
                    "Rows Removed by Filter","Rows Removed by Index Recheck","Lossy Heap Blocks")),plan)
                limit,=[n for n in nodes(plan) if n["Node Type"]=="Limit" and
                        any(child is arrivals for child in nodes(n))]
                self.assertEqual(limit["Actual Loops"],len(requested),plan)
                self.assertLessEqual(limit["Actual Rows"],1,plan)
                approval=org_peer_services.approval(db,w.now,deployment)
                compute=cpu._View(db,w.now,deployment).members
                board=cloud_learning._scope(db,w.now,deployment=deployment)
                return rows,approval,compute,board,(work.blocks,plan_blocks(arrivals),len(requested))

        baseline=snapshot()
        with w.db(write=True) as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
               personality,interests,active,created_at,retired_at)
               VALUES(%s,'coordinator','engineering','staff',%s,'Old role','Global','','',0,1,2)""",
               ((f"archive-{i}",f"Former person {i}") for i in range(10000)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
               VALUES(%s,'placed',%s,%s,%s,1)""",
               ((w.batch,f"archive-{i}",f"archive-ref-{i}","old") for i in range(10000)))
        again=snapshot()
        self.assertEqual(again[:4],baseline[:4])
        small,small_seek,count=baseline[4]
        large,large_seek,again_count=again[4]
        self.assertEqual(again_count,count)
        self.assertGreaterEqual(small,small_seek)
        self.assertGreaterEqual(large,large_seek)
        # One backward seek per exact current member can gain a B-tree
        # level after 10,000 archived rows. Keep the original +2 allowance
        # on all other work, and allow only one extra index page per seek.
        self.assertLessEqual(large-large_seek,small-small_seek+2)
        self.assertLessEqual(large_seek,small_seek+count)
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(reader,))
        current=snapshot()
        self.assertIn(reader,current[0])
        self.assertIsNone(dict(current[1][1])[reader])
        self.assertNotIn(reader,current[2])
        self.assertNotEqual(current[3]["scope"],baseline[3]["scope"])
        target,=[item for item in current[3]["targets"] if item["action"]=="service_read"]
        data=dict(action="grant",actor=actor,team=False,operation="service_read",target=target["target"],
                  managed=True,max_micros=80,limit_micros=120,day_limit=3,expires_at=w.now+3600,
                  evidence="Current receipt",remedy="Inspect uncertainty",confirm=True,request_id="current-approval")
        with self.assertRaises(org_store.Conflict), w.db(write=True) as db:
            cloud_learning.decide(db,w.now,dict(data,scope=baseline[3]["scope"]),deployment=deployment)
        with w.db(write=True) as db:
            result=cloud_learning.decide(db,w.now,dict(data,scope=current[3]["scope"]),deployment=deployment)["result"]
        worker=agent_resources.Client(w.reopen(0),w.transport)
        self.assertEqual(worker.services()["services"][0]["grant_id"],result["id"])
        with w.db(write=True) as db:
            cloud_learning.decide(db,w.now,dict(result,action="revoke",request_id="revoke-current"),deployment=deployment)
        self.assertEqual(worker.services()["services"],[])
        revoked=snapshot()
        # A later non-placed receipt cannot resurrect the old placement.
        with w.db(write=True) as db:
            db.execute("""INSERT INTO org_arrivals(batch,identity,state,member,reference,invite_hash,expires)
                VALUES(%s,'retired-projection','left',%s,'retired-projection','fixture',0)""",(w.batch,reader))
        latest=snapshot()
        self.assertNotIn(reader,latest[0])
        self.assertNotIn(reader,dict(latest[1][1]))
        self.assertNotIn(reader,latest[2])
        self.assertNotEqual(latest[3]["scope"],revoked[3]["scope"])
        self.assertEqual(latest[1][1],[(member,grant) for member,grant in revoked[1][1] if member!=reader])
        self.assertEqual(latest[2],revoked[2])
        send.assert_not_called()


class Hosts(TestCase):
    def setUp(self):
        self.h = h = test_agent_host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.second_host()
        self.assertEqual(h.sweep(), "idle")

    def call(self, name, **args):
        with self.h.f.db() as db:
            return signed(db, NOW, "fixture", self.h.f.agent, "hosts." + name, **args)

    def test_capacity_then_launch_from_two_real_signers(self):
        h = self.h
        host, = self.call("list")["hosts"]
        self.assertEqual([host], h.hosts())
        self.assertEqual(h.sweep(), "idle")
        ref = dict(grant=host["grant"], host=host["host"])
        for method, args in (("capacity", {}), ("launch_workers", dict(people=[PROFILE]))):
            key = "request-host-" + method
            fields = dict(ref, key=key, method=method, arguments=args, purpose="Check release reproducibility.")
            queued = self.call("request", **fields)
            self.assertEqual(queued["state"], "queued")
            self.assertEqual(self.call("request", **fields), queued)
            self.assertEqual(agent_hiring.summary(h.provider, h.cfg)["used"], 0)
            self.assertEqual(h.sweep(), "completed")
            receipt = self.call("result", **ref, operation=key)
            self.assertEqual(h.result(dict(ref, operation=key)), receipt)
            if method == "capacity":
                self.assertEqual(receipt["response"]["remaining"], 2)
            else:
                person, = receipt["response"]["people"]
                self.assertEqual(person["name"], PROFILE["name"])
                self.assertEqual(agent_hiring.summary(h.provider, h.cfg)["used"], 1)
                self.assertEqual(receipt, self.call("request", **fields))
                self.assertEqual(h.sweep(), "idle")
        with h.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 1)
        h.f.request.assert_not_called()

    def test_expired_offer_still_returns_completed_receipt_but_no_new_work(self):
        h = self.h
        host, = self.call("list")["hosts"]
        args = dict(grant=host["grant"], host=host["host"])
        key = "sample-capacity-01"
        self.call("request", **args, key=key, method="capacity", arguments={}, purpose="Check space")
        self.assertEqual(h.sweep(), "completed")
        with h.f.db() as db:
            ctx = member(db, NOW + 181, "fixture", h.f.agent)
            self.assertNotIn("studio.hosts.request", menu(ctx))
            answer = signed(db, NOW + 181, "fixture", h.f.agent, "hosts.result", **args, operation=key)
            self.assertEqual(answer["response"]["remaining"], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)

    def test_signed_host_launch_and_lost_reply_use_one_operator_slot(self):
        h = self.h
        service = SimpleNamespace(swarm=SimpleNamespace(db_path=h.f.path), apps=org_apps.Hub(native=app_resources.APPS),
                                  config=SimpleNamespace(deployment="fixture"))
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: NOW)))

        def send(packet):
            return cloud_assembly.exchange(service, packet)

        def lose(packet):
            send(packet)
            raise TimeoutError()

        lose.studio_origin = send.studio_origin = h.cfg.origin
        client = agent_apps.Client(h.f.agent, send)
        app, ops = tools(client, "hosts")
        listed = client.call(app, ops["list"], {}, request_id=agent_apps.request_id())["data"]
        host, = listed["hosts"]
        self.assertEqual(h.sweep(), "idle")
        key = agent_apps.request_id()
        ref = dict(host=host["host"], grant=host["grant"])
        request = dict(ref, method="launch_workers", purpose="Verify builds", arguments=dict(people=[PROFILE]))
        with self.assertRaises(TimeoutError):
            agent_apps.Client(h.f.agent, lose).call(app, ops["request"], request, request_id=key)
        self.assertEqual(client.call(app, ops["request"], request, request_id=key), client.receipt(app, key))
        self.assertEqual(h.sweep(), "completed")
        self.assertEqual(h.sweep(), "idle")
        lookup = dict(ref, operation=key)
        result = client.call(app, ops["result"], lookup, request_id=agent_apps.request_id())["data"]
        self.assertEqual(result, h.result(lookup))
        self.assertEqual((result["state"], agent_hiring.summary(h.provider, h.cfg)["used"]), ("succeeded", 1))
        with h.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 1)

    def test_restrict_then_restore_requires_new_offer_and_no_launch(self):
        h = self.h
        host, = self.call("list")["hosts"]
        args = dict(grant=host["grant"], host=host["host"], key="launch-request-01",
                    method="launch_workers", arguments=dict(people=[PROFILE]), purpose="Check release")
        self.call("request", **args)
        with h.f.db() as db:
            event, = org_peer_resources.overview(db, None, NOW)["events"]
            org_peer_resources.restrict(db, None, NOW, event["id"], "hold", "Review available resources")
            ctx = member(db, NOW, "fixture", h.f.agent)
            self.assertIsNone(directory(ctx).access(db, NOW, ctx.actor, "studio.hosts"))
            self.assertIsNotNone(directory(ctx).access(db, NOW, ctx.actor, "studio.compute"))
            self.assertIsNotNone(directory(ctx).access(db, NOW, ctx.actor, "studio.resources"))
            org_peer_resources.restrict(db, None, NOW, event["id"], "clear", "Reviewed", restore=True)
        self.assertEqual(h.sweep(), "idle")
        newer, = self.call("list")["hosts"]
        self.assertNotEqual(newer["grant"], host["grant"])
        with self.assertRaises(org_store.Conflict):
            self.call("request", **args)
        self.assertEqual(agent_hiring.summary(h.provider, h.cfg)["used"], 0)


ROUTE="llama:private-studio"


class OptionalSelection(TestCase):
    def setUp(self):
        # Record the fixture's real synthetic transport origin at join time.
        # The existing resource fixture otherwise leaves its local origin blank.
        self.enterContext(patch.object(Independent.send,"studio_origin",ORIGIN,create=True))
        q=self.q=setup_fixture(self,ResourceFixture())
        self.addCleanup(q.tearDown)
        f=self.f=q.f
        f.service.apps=f.service.swarm.org_apps=org_apps.Hub(native=app_resources.APPS)
        f.user.expires_at=f.now+200
        self.enterContext(patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:f.now)))
        self.agent=f.agent
        self.events=[q.read()["use"] for _ in range(17)]
        self.sent=[]
        def wire(packet):
            self.sent.append(packet)
            return f.send(packet)
        with self.agent.store() as db:
            placed=agent_studio_turn.scope(db)
        self.assertTrue(placed)
        wire.studio_origin=placed[0]
        self.wire=wire
        self.config=dict(studio_scope=placed,studio_actions=["apps","services"],steps=17)
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=wire))

    def reader(self,actor=None):
        actor=actor or self.agent
        with actor.store() as db:
            config=dict(self.config,studio_scope=agent_studio_turn.scope(db))
        reader=agent_studio_turn.NativeReader(actor,self.wire,config,current=lambda _db:True,
            observer=lambda:True,ticket="optional-current-"+actor.identity,snapshot=None)
        self.addCleanup(reader.close)
        return reader

    def perform(self,reader,kind,call_id,operation=None,selection=None):
        key,=[k for k,p in reader._menu().items() if p["studio"]==kind and
              (operation is None or p.get("tool",{}).get("name")==operation)]
        result=reader.choose(key,call_id,selection)
        self.assertEqual(result["state"],"read",str(result))
        reader.finish_delivery(call_id,True)
        observation=result["observations"][-1]
        self.assertEqual((observation["source"],observation["audience"]),("studio_tool","agent_private"))
        return key,observation["result"]

    def catalog(self,reader):
        self.perform(reader,"catalog","catalog")
        key,=[k for k,p in reader._menu().items() if p["studio"]=="tools" and p["app"]["id"]=="studio.resources"]
        result=reader.choose(key,"resources")
        self.assertEqual(result["state"],"read",str(result))
        reader.finish_delivery("resources",True)
        return result["observations"][-1]["result"]

    def page(self,reader):
        listing=self.catalog(reader)
        self.assertIn("uses",[r["name"] for r in listing["items"]])
        self.perform(reader,"describe","uses-contract","uses")
        key,first=self.perform(reader,"call","first","uses")
        data=first["data"]
        self.assertEqual([r["id"] for r in data["events"]],list(reversed(self.events[1:])))
        self.assertGreater(data["before"],0)
        return key,first

    def calls(self):
        return [p["data"] for p in self.sent if p["action"]=="apps" and
                p["data"].get("action")=="call" and p["data"].get("tool")=="uses"]

    def test_actual_optional_page_through_native_reader(self):
        reader=self.reader()
        key,first=self.page(reader)
        cursor=first["data"]["before"]
        plans=[p for p in reader._menu().values() if p["studio"]=="call" and p["tool"]["name"]=="uses"]
        choice,=plans
        self.assertEqual(agent_studio_turn.selection_schema(choice)["required"],[])
        self.assertEqual(agent_studio_turn.selection_schema(choice)["properties"]["before"]["type"],"integer")
        print("OPTIONAL_NATIVE_CANDIDATE",json.dumps(dict(first=[r["id"] for r in first["data"]["events"]],
            cursor=cursor,offered=[agent_studio_turn.describe(p) for p in plans])),flush=True)
        key2,second=self.perform(reader,"call","second","uses",dict(before=cursor))
        self.assertEqual(key,key2)
        self.assertEqual([r["id"] for r in second["data"]["events"]],self.events[:1])
        self.assertEqual(second["data"]["before"],0)
        self.assertEqual(reader.choose(key,"repeat",dict(before=cursor)),{"state":"unavailable"})
        self.assertEqual([p["arguments"] for p in self.calls()],[{},{"before":cursor}])
        # Independent exact current signed SDK reads the same selected page.
        client=agent_apps.Client(self.agent,self.wire)
        app,=[a for a in client.catalog(filter="enabled")["items"] if a["id"]=="studio.resources"]
        tool,=[t for t in client.tools(app)["items"] if t["name"]=="uses"]
        contract=client.describe(app,tool,source_check=True)
        direct=client.call(app,contract,dict(before=cursor),request_id=agent_apps.request_id(),source_check=True)
        self.assertEqual(direct["data"],second["data"])
        client.check_source(app,direct["request_id"],direct["source_stamp"])
        agent_studio_turn.recheck(self.agent,[r for r in reader.records if r["kind"]=="call"],current=reader.current)
        self.assertEqual([p["arguments"] for p in self.calls()],[{},{"before":cursor},{"before":cursor}])
        print("OPTIONAL_SIGNED_PARITY",json.dumps(dict(cursor=cursor,second=[r["id"] for r in direct["data"]["events"]])),flush=True)

    def test_known_signed_cursor_can_be_first_native_read(self):
        # A previously read current signed manager page supplies the exact boundary.
        before=self.q.manager.overview()["before"]
        self.assertGreater(before,0)
        reader=self.reader()
        self.catalog(reader)
        self.perform(reader,"describe","uses-contract","uses")
        _,result=self.perform(reader,"call","known-cursor-first","uses",{"before":before})
        self.assertEqual([r["id"] for r in result["data"]["events"]],self.events[:1])
        self.assertEqual(result["data"]["before"],0)
        self.assertEqual([p["arguments"] for p in self.calls()],[{"before":before}])
        agent_studio_turn.recheck(self.agent,[r for r in reader.records if r["kind"]=="call"],current=reader.current)
        print("OPTIONAL_KNOWN_CURSOR_FIRST",before,flush=True)

    def test_fixed_empty_and_exact_map_zero_fields_and_current_scope(self):
        reader=self.reader()
        self.catalog(reader)
        self.perform(reader,"describe","uses-contract","uses")
        self.perform(reader,"describe","zero-contract","catalog")
        rec=reader.records
        with self.agent.store() as db:
            def menus(args,records=rec,**changes):
                return list(agent_studio_turn.menu(db,{"arguments":json.dumps(args)},dict(self.config,**changes),records).values())
            def use(plans,name="uses"):
                item,=[p for p in plans if p["studio"]=="call" and p["tool"]["name"]==name]
                return item
            fixed=use(menus({"studio_inputs":{}}))
            self.assertEqual(fixed["arguments"],{})
            self.assertIsNone(agent_studio_turn.selection_schema(fixed))
            with self.assertRaises(ValueError):
                agent_studio_turn.select(fixed,{"before":self.events[1]})
            pin=digest([fixed["app"]["id"],fixed["app"]["revision"],fixed["tool"]["name"],fixed["tool"]["version"]])
            explicit=use(menus({"studio_inputs":{pin:{"before":self.events[1]}}}))
            self.assertEqual(agent_studio_turn.select(explicit,None)["arguments"],{"before":self.events[1]})
            zero=use(menus({}),"catalog")
            self.assertEqual(zero["arguments"],{})
            self.assertIsNone(agent_studio_turn.selection_schema(zero))
            private=use(menus({},local_attention=True,attention_pin={"source":"synthetic"}))
            self.assertEqual(private["arguments"],{})
            self.assertIsNone(agent_studio_turn.selection_schema(private))
            self.assertTrue(any(p["studio"]=="services" for p in menus({})))
            self.assertFalse(any(p["studio"]=="call" for p in menus({},studio_scope=["stale"])))
            dynamic=use(menus({}))
            self.assertNotIn("arguments",dynamic)
            self.assertEqual(agent_studio_turn.select(dynamic,None)["arguments"],{})
            self.assertEqual(agent_studio_turn.select(dynamic,"")["arguments"],{})
            self.assertEqual(agent_studio_turn.select(dynamic,{"before":self.events[1]})["arguments"],{"before":self.events[1]})
            for bad in ({"unknown":1},{"before":"not an id"}):
                with self.assertRaises(ValueError):
                    agent_studio_turn.select(dynamic,bad)
            # Numeric ranges are enforced by Studio\u2019s full native schema, not the portable subset.
            from studio import app_mcp
            with self.assertRaises(app_mcp.Rejected):
                app_mcp._validate(dynamic["tool"],{"before":-1})
        local=self.reader(self.q.agent)
        listing=self.catalog(local)
        self.assertNotIn("uses",[r["name"] for r in listing["items"]])
        self.assertFalse(self.calls())

    def test_actual_ordinary_model_selects_earlier_page_and_separate_services_read(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=15,budget_micros=0,studio_actions=["apps","services"]))
        goal=self.agent.goal("Inspect earlier resource-use receipts as well as the first page.")
        model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        def step(answer=None):
            if answer is not None:model.side_effect=answer
            return Agent(self.agent.path).run(goal=goal,steps=1)
        def choose(name,predicate=lambda _item:True):
            def turn(_route,prompt,**kw):
                packet=json.loads(prompt)
                key,=[k for k,v in packet["methods"].items() if v["name"]==name and predicate(v)]
                return json.dumps(dict(action=key,text="",next="keep")),(30,8)
            return turn
        for decision in (choose("services"),choose("catalog"),
                choose("inspect_app",lambda p:p["app"]=="studio.resources"),
                choose("inspect_operation",lambda p:p["operation"]=="uses"),choose("uses")):
            for answer in (decision,None):
                result=step(answer)
                self.assertEqual(result["state"],"ready",str(result))
        chosen={}
        def observe(_route,prompt,**kw):
            packet=json.loads(prompt)
            item=packet["studio_observations"][-1]
            self.assertEqual((item["source"],item["audience"]),("studio_tool","agent_private"))
            data=item["result"]["data"]
            self.assertEqual([r["id"] for r in data["events"]],list(reversed(self.events[1:])))
            self.assertGreater(data["before"],0)
            chosen["cursor"]=data["before"]
            key,=[k for k,v in packet["methods"].items() if v["name"]=="uses"]
            offer=packet["methods"][key]
            self.assertEqual(offer["selection"],"arguments")
            schema=actual_functions(kw)["work_tool"]
            args=dict(choice=key,text={"before":data["before"]})
            if "next" in schema["properties"]:args["next"]="keep"
            self.assertTrue(model_contract._matches(args,schema))
            print("OPTIONAL_ORDINARY_CANDIDATE",json.dumps(dict(cursor=data["before"],offered=offer)),flush=True)
            return json.dumps(dict(action=key,text={"before":data["before"]},next="keep")),(30,8)
        self.assertEqual(step(observe)["state"],"ready")
        self.assertEqual(step()["state"],"ready")
        def finish(_route,prompt,**kw):
            packet=json.loads(prompt)
            item=packet["studio_observations"][-1]
            self.assertEqual((item["source"],item["audience"]),("studio_tool","agent_private"))
            data=item["result"]["data"]
            self.assertEqual([r["id"] for r in data["events"]],self.events[:1])
            self.assertEqual(data["before"],0)
            return json.dumps(dict(action="answer",text="Read both exact receipt pages.",next="keep")),(30,8)
        self.assertEqual(step(finish)["text"],"Read both exact receipt pages.")
        self.assertEqual([p["arguments"] for p in self.calls()],[{},{"before":chosen["cursor"]}])
        direct=[p["data"] for p in self.sent if p["action"]=="resource" and p["data"].get("action")=="services"]
        self.assertTrue(direct)
