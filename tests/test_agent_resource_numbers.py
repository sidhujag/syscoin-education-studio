"""Exact signed resource inputs and existing operation recovery, no provider calls."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_inference as ai, agent_initiative, agent_models, agent_resources, org_store
from tests import strict_schema
from tests.peer_workspace import peer_workspace
from tests.test_agent_initiative_revisit import choice


WIRE = '{"reference":9007199254740993.0,"temperature":12.25,"ok":false}'
EXPECTED = dict(reference=9007199254740993, temperature=12.25, ok=False)
LEGACY = dict(EXPECTED, reference=9007199254740992.0)
INVALID = '{"reference":0.10000000000000001}'


class NumberChecks:
    def prepare(self, wire=WIRE, *, owner=False):
        self.w = w = self.enterContext(peer_workspace(postgres=self.postgres))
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
            strict_schema.check(options["schema"])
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
        self.model = self.enterContext(patch.object(agent_models, "complete", side_effect=complete))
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

    def roundtrip(self, *, owner, legacy=False):
        self.prepare(owner=owner)
        self.drop = True
        if legacy:
            # Simulate an already committed pre-upgrade model receipt, whose
            # proposal stores only the raw JSON string. Actual host admission
            # and acknowledgement loss still use the signed wire.
            with patch.object(agent_initiative._Offer, "unpack", lambda self,value: ("Personal board decision.",value)):
                self.assertEqual(self.wake(), "waiting")
        else:
            self.assertEqual(self.wake(), "waiting")
        job, = self.jobs()
        self.assertEqual(job["arguments"], LEGACY if legacy else EXPECTED)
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

    def test_owner_exact_arguments_and_original_receipt(self):
        self.roundtrip(owner=True)

    def test_initiative_exact_arguments_and_original_receipt(self):
        self.roundtrip(owner=False)

    def test_initiative_legacy_receipt_keeps_the_original_argument_checksum(self):
        self.roundtrip(owner=False, legacy=True)

    def invalid(self, owner):
        self.prepare(INVALID, owner=owner)
        self.assertEqual(self.wake(), "failed" if owner else "ready")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.jobs(), [])
        with self.w.db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_host_jobs'").fetchone():
                self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 0)

    def test_owner_unrepresentable_number_never_dispatches(self):
        self.invalid(True)

    def test_initiative_unrepresentable_number_never_dispatches(self):
        self.invalid(False)


class LocalNumbers(NumberChecks, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class PostgresNumbers(NumberChecks, TestCase):
    postgres = True
