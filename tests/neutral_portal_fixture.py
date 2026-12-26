"""Read projections of explicitly seeded historical records, without a hosted provider."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio import cloud
from tests import seeded_roster

class Projection(TestCase):
    def setUp(self):
        self.now=1800000000
        self.path=seeded_roster.init(self,now=self.now-100)
        self.s=cloud.Service.__new__(cloud.Service)
        self.s.pool=self.path.pool
        self.s.config=SimpleNamespace(model="",deployment="fixture")
        self.s.vault=Mock()
        self.s.vault.metadata.return_value=dict(configured=False,revision=0)
        self.s.swarm=SimpleNamespace(db_path=self.path,org_parallelism=2,org_deployment="fixture",org_shutdown=Event())
