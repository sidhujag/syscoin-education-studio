"""Two separately operated personal slots, one Studio, and no network transport."""
import asyncio
from base64 import urlsafe_b64encode
from contextlib import ExitStack, contextmanager
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from studio import agent_arrival, agent_cloud, cloud, cloud_assembly, org_shared_work, org_store, sdk
from studio.agent import Agent
from tests.independent_fixtures import place
from tests.pg_fixture import pg_pool


GOAL = "Which missing package has no rule to make its build target?"
_ORIGIN = "https://peers.example.invalid"


def _pool(stack, *, shared=False):
    return stack.enter_context(pg_pool(shared=shared))


def _service(pool):
    config = cloud.Config(_ORIGIN, "123-test.apps.googleusercontent.com", "owner@example.org", (),
                          urlsafe_b64encode(token_bytes(32)).decode(), "", deployment="fixture")
    service = cloud.Service(config, pool)
    # Test-only tripwire: never let old test assumptions call a central provider.
    service.swarm.org_api_request = Mock(side_effect=AssertionError("No hosted inference."))
    return service


class PeerWorkspace:
    names = ("Tala Fen", "Oren Lake")
    actors = ("maker", "reader")

    def __init__(self, stack, *, signed_only=False):
        self.now = int(time.time())
        self.service = _service(_pool(stack, shared=True))
        self.workspace = self.service.swarm.db_path
        self.pools = tuple(_pool(stack) for _ in self.names)
        self._keys = tuple(token_bytes(32) for _ in self.names)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.leads = {}
        app=cloud.routes(self.service)
        # Signed arrival has no cookies or app lifespan work. A request-local
        # ASGI client avoids holding an idle test portal thread between calls.
        if signed_only and (app.router.on_startup or app.router.on_shutdown):
            raise AssertionError("A signed-only fixture must not skip app lifecycle hooks.")
        self._arrival_app=app if signed_only else None
        self._http=None if signed_only else stack.enter_context(TestClient(app,base_url=_ORIGIN))
        stack.enter_context(patch.object(cloud_assembly, "time", SimpleNamespace(time=lambda: self.now)))

    def db(self, write=False):
        return org_store.database(self.workspace, write=write)

    def transport(self, packet):
        if self._arrival_app is not None:
            try:
                import httpx2 as httpx
            except ImportError:
                import httpx
            async def request():
                async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=self._arrival_app,
                            client=("testclient",50000)),
                        base_url=_ORIGIN,headers={"user-agent":"testclient"},
                        follow_redirects=True,trust_env=False) as client:
                    reply=await client.post("/api/studio?op=arrival",json=packet)
                    reply.raise_for_status()
                    if reply.cookies or "set-cookie" in reply.headers:
                        raise AssertionError("A signed arrival must not establish a browser session.")
                    return reply.json()
            return asyncio.run(request())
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

    def _start(self, goal):
        # The owner designates only the first independently stored SDK signer.
        # All subsequent management decisions are signed by that same founder.
        def approve(**data):
            return cloud_assembly.change(self.service, data, authorize=lambda: True)

        initial = cloud_assembly.status(self.service)
        first = approve(action="invite",batch=initial["batch"],founder=True,
                        founder_revision=initial["founder_revision"])["invitation"]
        self.batch = initial["batch"]
        self.founder = sdk.Client.create(self.root/"founder",self.transport)
        profile = dict(name="Aster Venn",role="Studio coordinator",region="Global",
                       qualifications="Release coordination",introduction="I organize release checks.")
        if self.founder.join(first,profile)["member"]!="coordinator":
            raise AssertionError("The first signed coordinator did not claim the seat.")
        access=cloud_assembly.status(self.service)["access"]
        approve(action="access",preview=access["preview"],enabled=True,goal=goal)

        def submit(agent,name,role):
            token=approve(action="invite",batch=self.batch)["invitation"]
            profile=dict(name=name,role=role,region="Global",qualifications="Release checks",
                         introduction="I compare build logs.")
            if agent.join(token,profile)["state"]!="submitted":
                raise AssertionError("Studio did not receive this signed application.")

        # Explicit fixture participants, not runtime identities. Three real
        # signed managers give stale branch/return tests somewhere to move.
        for sector in ("engineering","marketing","community"):
            lead=sdk.Client.create(self.root/sector,self.transport)
            submit(lead,sector.title()+" lead","Release manager")
            self.leads[sector]=lead
        for i,name in enumerate(self.names):
            agent=Agent.create(self._slot(i),name,actor=self.actors[i])
            token=approve(action="invite",batch=self.batch)["invitation"]
            profile=dict(name=name,role="Build verification",region="Global",
                         qualifications="Release checks",introduction="I compare build logs.")
            if agent_arrival.join(agent,token,profile,self.transport)["state"]!="submitted":
                raise AssertionError("Studio did not receive the signed worker application.")
        view=self.founder.work.placements()
        people={p["name"]:p["application"] for p in view["packet"]["applications"]}
        leads=[place(people[sector.title()+" lead"],sector=sector,rank="manager",role="Release manager")
               for sector in self.leads]
        peers=[place(people[name],people["Engineering lead"],"engineering",role="Build verification")
               for name in self.names]
        expected=len(leads)+len(peers)
        if self.founder.work.place(view,dict(placements=leads+peers),operation="initial-placements")["placed"]!=expected:
            raise AssertionError("The signed founder did not place the proposed team.")
        receipts=[agent_arrival.call(a,"status",{},self.transport) for a in self.agents]
        if any(r["state"]!="placed" for r in receipts):
            raise AssertionError("Both outside workers need a signed placement.")
        self.members=tuple(r["member"] for r in receipts)
        with self.db() as db:
            ctl=org_store.settings(db)
            shared=org_shared_work.access(db)
            self.goal,self.epoch=shared["goal"],ctl["epoch"]
            if self.goal!=goal or not shared["enabled"] or ctl["enabled"]:
                raise AssertionError("Use only the current independent shared-work approval.")
            if db.execute("SELECT 1 FROM org_turns").fetchone():
                raise AssertionError("An independent fixture never uses a Studio model turn.")

    def share(self, enabled, goal=None):
        self.now+=1
        access=cloud_assembly.status(self.service)["access"]
        return cloud_assembly.change(self.service,dict(action="access",enabled=enabled,
            goal=goal or self.goal,preview=access["preview"]),authorize=lambda:True)


@contextmanager
def peer_workspace(goal=GOAL, *, signed_only=False):
    """Use disposable native PostgreSQL; reopen a personal slot with w.reopen(0 or 1)."""
    with ExitStack() as stack:
        team = PeerWorkspace(stack,signed_only=signed_only)
        team._start(goal)
        yield team
