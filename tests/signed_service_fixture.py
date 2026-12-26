"""Independent signed seats for synthetic transport-only service lifecycle tests."""
from threading import Event
from unittest.mock import Mock,patch

from studio import org_store as store
from tests.meet_fixtures import signed_workspace
from tests.historical_workspace_fixture import History
from tests.native_pg_fixture import reopen_workspace


class SignedServiceHistory(History):
    """Saved workspace helpers, with real signed placement rather than model turns."""
    def __init__(self,case,*,worker=False):
        team,child=signed_workspace(case,child=True,worker=worker)
        self.team=team
        self.case=case
        self.actor=child
        self.peer="coordinator"
        self.path=team.path
        self.swarm=team.service.swarm
        self.service=team.service
        self.swarm.org_deployment=self.service.config.deployment
        self.swarm.org_shutdown=Event()
        self.service.presence=lambda:(self.now,True)
        self.service.config.origin="https://studio.example.org"
        self.service.config.alias=""
        self.service.config.model=""
        self.service.config.owner="owner@example.org"
        self.request=Mock(side_effect=AssertionError("No central provider"))
        case.addCleanup(self.request.assert_not_called)
        case.enterContext(patch("time.time",side_effect=lambda:self.now))

    @property
    def now(self):
        return self.team.now

    @now.setter
    def now(self,value):
        self.team.now=value

    def restart(self):
        # Reopen committed DB rather than create another actor/fresh workspace.
        self.path=self.team.path=self.swarm.db_path=reopen_workspace(self.case,self.path)
        if hasattr(self.service,"pool"):
            self.service.pool=self.path.pool
        with store.database(self.path) as db:
            assert store.member(db,self.actor)["active"]
