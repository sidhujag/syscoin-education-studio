"""Exact signed resource inputs and existing operation recovery, no provider calls."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_arrival, agent_inference as ai, agent_initiative, agent_models, agent_resources, org_store
from tests import strict_schema
from tests.native_mail_fixture import native_mail_fixture
from tests.peer_workspace import peer_workspace
from tests.test_agent_initiative_revisit import choice


WIRE = '{"reference":9007199254740993.0,"temperature":12.25,"ok":false}'
EXPECTED = dict(reference=9007199254740993, temperature=12.25, ok=False)
INVALID = '{"reference":0.10000000000000001}'


class NumberChecks(TestCase):
    def prepare(self, wire=WIRE, *, owner=False):
        self.w = w = self.enterContext(peer_workspace())
        maker, reader = w.agents
        with maker.store(write=True) as db:
            ai.grant(db, maker.actor, route="llama:test", calls=30, private=True)
        maker.prefer("llama:test")
        self.host = agent_resources.Client(reader, w.transport)
        self.offer = self.host.resource(dict(action="host_offer", label="Reference desk", version="e"*64,
            audience=[agent_arrival.public_key(maker)],
            methods=[dict(name="check_release", description="Look up exact release reference.")]))
        self.sent = []
        self.drop = False
        self.owner = owner

        def transport(packet):
            response = w.transport(packet)
            if packet["action"] == "resource" and packet["data"].get("action") == "host_request":
                self.sent.append(packet["data"])
                if self.drop:
                    self.drop = False
                    raise TimeoutError("Synthetic lost acknowledgement after commit.")
            return response
        self.transport = transport

        def complete(route, prompt, *args, **options):
            body = json.loads(prompt)
            if owner:
                self.assertIsNone(options["schema"])
                for schema in actual_functions(options).values():
                    strict_schema.check(schema)
                if "resources" in body:
                    row,=(r for r in body["resources"] if r["method"]=="check_release")
                    return agent_models.NativeTurn("",dict(id="exact-resource",name="use_resource",
                        arguments=dict(choice=row["key"],purpose="Check release reference.",arguments_json=wire))),(43,22)
                if "receipt" in body:
                    return (agent_models.NativeTurn("Checked the receipt.") if actual_functions(options) else "Checked the receipt."),(43,22)
                return native_mail_fixture((json.dumps(dict(action="resources",text="")),(43,22)),options)
            if funcs:=actual_functions(options):
                for schema in funcs.values():strict_schema.check(schema)
            else:strict_schema.check(options["schema"])
            if "services" in body:
                row, = (r for r in body["services"] if r["method"] == "check_release")
                value = choice(dict(action="use_"+row["key"], title="Check the release reference.", text=wire))
            elif "resources" in body:
                row, = (r for r in body["resources"] if r["method"] == "check_release")
                value = dict(action=row["key"], text="Check release reference.", arguments=wire)
            elif "receipt" in body:
                value = dict(text="Checked the receipt.")
            else:
                value = dict(action="resources", text="")
            return json.dumps(value), (43, 22)
        self.model = self.enterContext(patch.object(agent_models, "complete",new_callable=NativeMemoryFixture,side_effect=complete))
        if owner:
            with w.db(write=True) as db:
                org_store.event(db, w.now, "owner", "message", "Studio question",
                                "Check the release reference.", peer=w.members[0], notify=True)
            self.assertEqual(self.wake(), "ready")

    def wake(self):
        # Every tick constructs a fresh Fleet and Agent from the actual slot.
        options = dict(mail_tools=True, owner_resources=True) if self.owner else dict(participate=3, resources=True)
        return self.w.fleet(0).tick(["worker"], peers={"worker":self.transport}, **options)["worker"]

    def jobs(self):
        return self.host.resource(dict(action="host_pull", host=self.offer["host"]))["jobs"]

    def finish(self, job):
        key = dict(host=self.offer["host"], id=job["id"])
        self.assertTrue(self.host.resource(dict(key, action="host_check"))["current"])
        self.assertEqual(self.host.resource(dict(key, action="host_finish", state="succeeded",
                                                  response=dict(checked=True)))["state"], "succeeded")

    def roundtrip(self, *, owner):
        self.prepare(owner=owner)
        self.drop = True
        self.assertEqual(self.wake(),"waiting")
        job, = self.jobs()
        self.assertEqual(job["arguments"], EXPECTED)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["arguments"], job["arguments"])
        calls = self.model.call_count
        self.assertEqual(self.wake(), "waiting")  # original lost ACK readback
        self.assertEqual(self.jobs(), [job])
        self.assertEqual(self.model.call_count, calls)
        self.assertEqual(len(self.sent), 1)
        self.finish(job)
        self.assertEqual(self.wake(), "completed" if owner else "ready")
        self.assertEqual(self.model.call_count, calls+int(owner))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.jobs(), [])
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)

    def test_owner_large_signed_menu_fits_each_entry_once(self):
        from studio import agent_shared, agent_store, org_arrivals, sdk
        from tests.independent_fixtures import place
        from tests.test_agent_arrival import PROFILE

        self.prepare(owner=True)
        maker, _ = self.w.agents
        audience = [agent_arrival.public_key(maker)]
        providers = []
        for i in range(5):
            with self.w.db(write=True) as db:
                token = org_arrivals.invite(db, self.w.now, batch=self.w.batch)
            client = sdk.Client.create(self.w.root/f"catalogue-{i}", self.w.transport)
            self.assertEqual(client.join(token, dict(PROFILE, name=f"Catalogue {i}"))["state"], "submitted")
            providers.append(client)
        view = self.w.founder.work.placements()
        refs = {p["name"]: p["application"] for p in view["packet"]["applications"]}
        plan = [place(refs[f"Catalogue {i}"], refs["Engineering lead"], "engineering") for i in range(5)]
        self.assertEqual(self.w.founder.work.place(view, dict(partial=True, placements=plan),
                                                  operation="catalogue")["placed"], 5)
        methods = [dict(name=f"other-{i:02d}", description="𠮷"*240) for i in range(16)]
        for i, client in enumerate(providers):
            client.work.resource(dict(action="host_offer", label=f"Catalogue {i}",
                                      audience=audience, methods=methods, version="a"*64))
        entries = agent_shared.menu(maker, self.transport, public=False, owner=True)
        self.assertEqual(sum(e.get("server", "").startswith("Catalogue") for e in entries), 80)
        self.assertGreater(len(agent_store.encode(entries).encode()), 63000)

        self.drop = True
        with patch.object(agent_shared, "fit_menu", wraps=agent_shared.fit_menu) as fits, patch.object(
                agent_shared, "encode", wraps=agent_shared.encode) as encodes:
            self.assertEqual(self.wake(), "waiting")
        self.assertEqual(fits.call_count, 1)
        # Other operations encode arguments/receipts, not catalogue entries.
        measured = [call.args[0] for call in encodes.call_args_list if isinstance(call.args[0], dict)
                    and {"key", "method", "description"} <= call.args[0].keys()]
        self.assertCountEqual(measured, entries)
        prompt = json.loads(self.model.call_args.args[1])
        budget = fits.call_args.args[1]
        query = fits.call_args.kwargs["query"]
        inventory = dict(available=len(entries), shown=len(entries))
        reserve = len(agent_store.encode(dict(resource_inventory=inventory)).encode()) - 1
        expected = agent_shared.fit_menu(entries, budget-reserve, query=query)
        self.assertEqual(prompt["resources"], expected)
        self.assertEqual(prompt["resource_inventory"], dict(inventory, shown=len(expected)))
        self.assertLessEqual(len(agent_store.encode(prompt).encode()), 63000)
        exact_budget = len(agent_store.encode(entries).encode()) - 2  # Existing array brackets.
        self.assertEqual(agent_shared.fit_menu(entries, exact_budget, query=query,
                                              overflow_reserve=reserve), entries)
        self.assertEqual(agent_shared.fit_menu(entries, exact_budget-1, query=query,
                                              overflow_reserve=reserve),
                         agent_shared.fit_menu(entries, exact_budget-1-reserve, query=query))
        self.assertEqual(agent_shared.fit_menu(entries, 0, query=query, overflow_reserve=reserve), [])

        job, = self.jobs()
        self.assertEqual(job["arguments"], EXPECTED)
        self.assertEqual(len(self.sent), 1)
        models = self.model.call_count
        self.assertEqual(self.wake(), "waiting")  # Read only original lost ACK.
        self.assertEqual(self.model.call_count, models)
        self.assertEqual(self.jobs(), [job])
        self.finish(job)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(len(self.sent), 1)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)

    def test_owner_exact_arguments_and_original_receipt(self):
        self.roundtrip(owner=True)

    def test_initiative_exact_arguments_and_original_receipt(self):
        self.roundtrip(owner=False)

    def invalid(self, owner):
        self.prepare(INVALID, owner=owner)
        self.assertEqual(self.wake(), "failed" if owner else "ready")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.jobs(), [])
        with self.w.db() as db:
            self.assertTrue(db.table_exists("org_peer_host_jobs"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 0)

    def test_owner_unrepresentable_number_never_dispatches(self):
        self.invalid(True)

    def test_initiative_unrepresentable_number_never_dispatches(self):
        self.invalid(False)
