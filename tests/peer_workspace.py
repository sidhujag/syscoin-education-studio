"""Two separately operated personal slots, one Studio, and no network transport."""
from base64 import urlsafe_b64encode
from contextlib import ExitStack, contextmanager
import os
from secrets import token_bytes
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import agent_arrival, agent_cloud, cloud, cloud_assembly, cloud_usage
from studio import org_runtime, org_store, organization
from studio.agent import Agent
from tests.test_assembly_journey import _Pool, _Workspace, _chart
from tests.test_org_formation import current, place


GOAL = "Which missing package has no rule to make its build target?"
_ORIGIN = "https://peers.example.invalid"


def _pool(stack, postgres):
    if postgres:
        from tests.pg_fixture import pg_pool
        return stack.enter_context(pg_pool())
    # The same encrypted slot code on the offline block-table adapter from #36.
    pool = _Pool()
    stack.callback(pool.db.close)
    return pool


def _service(pool, postgres):
    config = cloud.Config(_ORIGIN, "123-test.apps.googleusercontent.com", "owner@example.org", (),
                          urlsafe_b64encode(token_bytes(32)).decode(), "gpt-6.2-astra", deployment="fixture")
    if postgres:
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"):
            service = cloud.Service(config, pool)
        service.vault.write("fixture-only", 0)
        return service
    swarm = SimpleNamespace(db_path=_Workspace(pool), org_parallelism=config.workers, org_shutdown=Event(),
                            org_deployment=config.deployment, org_api_model=config.model, model_provider="api")
    return SimpleNamespace(pool=pool, config=config, swarm=swarm,
                           vault=SimpleNamespace(metadata=lambda: dict(configured=True, revision=1)))


class PeerWorkspace:
    names = ("Tala Fen", "Oren Lake")
    actors = ("maker", "reader")

    def __init__(self, stack, postgres):
        self.now = int(time.time())
        self.service = _service(_pool(stack, postgres), postgres)
        self.workspace = self.service.swarm.db_path
        self.pools = tuple(_pool(stack, postgres) for _ in self.names)
        self._keys = tuple(token_bytes(32) for _ in self.names)
        self._http = stack.enter_context(TestClient(cloud.routes(self.service), base_url=_ORIGIN))
        stack.enter_context(patch.object(cloud_assembly, "time", SimpleNamespace(time=lambda: self.now)))

    def db(self, write=False):
        return org_store.database(self.workspace, write=write)

    def transport(self, packet):
        reply = self._http.post("/api/studio?op=arrival", json=packet)
        reply.raise_for_status()
        return reply.json()

    def fleet(self, index):
        return agent_cloud.Fleet(self.pools[index], self._keys[index])

    def _slot(self, index):
        # Identical slot names are intentional. Each deployment has its own key and pool.
        return self.fleet(index).slot("worker")

    def reopen(self, index):
        return Agent(self._slot(index))

    @property
    def agents(self):
        return self.reopen(0), self.reopen(1)

    @staticmethod
    def _placement(operation, model, packet, schema, instructions, *, before_send, **options):
        if "placements" not in schema["properties"] or before_send() is False:
            raise AssertionError("Only authorized placement turns are available.")
        if packet["formation"]:
            answer = _chart(packet)
        else:
            kept = list(current(packet).values())
            lead, = [row for row in kept if row["manager"] == "founder" and row["sector"] == "engineering"]
            peers = [place(p["application"], lead["application"], "engineering", role=p["role"])
                     for p in packet["applications"] if not p["current"]]
            answer = dict(placements=kept + peers)
        return answer, cloud_usage.Usage((203, 89), {}, cost_micros=17000)

    def _start(self, goal):
        swarm = self.service.swarm
        swarm.org_api_request = self._placement
        with self.db() as db:
            version = org_store.settings(db)["version"]
        organization.act(swarm, dict(action="configure", version=version, request_id="set-goal",
                                     staffing=True, goal=goal, budget=20), now=self.now)

        def approve(**data):
            return cloud_assembly.change(self.service, data, authorize=lambda: True)

        plan = approve(action="form", preview=cloud_assembly.status(self.service)["preview"])
        for state in ("review", "active", "active"):
            self.now += 1
            cloud_assembly.tick(self.service, clock=lambda: self.now)
            if cloud_assembly.status(self.service)["state"] != state:
                raise AssertionError("Studio formation did not complete.")
        for i, name in enumerate(self.names):
            agent = Agent.create(self._slot(i), name, actor=self.actors[i])
            invitation = approve(action="invite", batch=plan["batch"])["invitation"]
            profile = dict(name=name, role="Build verification", region="Global",
                           qualifications="Release checks", introduction="I compare build logs.")
            receipt = agent_arrival.join(agent, invitation, profile, self.transport)
            if receipt["state"] != "submitted":
                raise AssertionError("Studio did not receive the signed application.")
        with self.db() as db:
            version = org_store.settings(db)["version"]
        organization.act(swarm, dict(action="start", version=version, request_id="start-team",
                                     budget=20), now=self.now)
        with self.db(write=True) as db:
            # As in the hosted arrival journey, the founder has read the Start notice.
            db.execute("""UPDATE org_events SET unread=0 WHERE member_id='owner'
                          AND peer_id='coordinator' AND kind='control'""")
        self.now += 1
        if not org_runtime.process_one(swarm, clock=lambda: self.now):
            raise AssertionError("Aster did not review the applications.")
        swarm.org_shutdown.set()
        receipts = [agent_arrival.call(a, "status", {}, self.transport) for a in self.agents]
        if any(r["state"] != "placed" for r in receipts):
            raise AssertionError("Both outside workers need a signed placement.")
        self.members = tuple(r["member"] for r in receipts)
        with self.db() as db:
            ctl = org_store.settings(db)
            self.goal, self.epoch = ctl["goal"], ctl["epoch"]
            if self.goal != goal or not org_runtime.api_authorized(db, swarm):
                raise AssertionError("The approved shared goal is not running.")


@contextmanager
def peer_workspace(goal=GOAL, *, postgres=True):
    """Use disposable loopback schemas by default. Reopen a personal slot with w.reopen(0 or 1)."""
    with ExitStack() as stack:
        team = PeerWorkspace(stack, postgres)
        team._start(goal)
        yield team
