"""Read projections of explicitly seeded historical records, without a hosted provider."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, local
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from studio import cloud
from tests import seeded_roster

class Pool:
    def __init__(self):
        self.state=local()
    @contextmanager
    def connection(self):
        self.state.active=True
        try: yield self
        finally: self.state.active=False
    def execute(self,query,*args):
        if "advisory_xact_lock" not in query and "studio_media" not in query:
            raise AssertionError(query)
        return []

class Projection(TestCase):
    def setUp(self):
        self.now=1800000000
        self.path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        seeded_roster.init(self.path,now=self.now-100)
        self.s=cloud.Service.__new__(cloud.Service)
        self.s.pool=Pool()
        self.s.config=SimpleNamespace(model="",deployment="fixture")
        self.s.vault=Mock()
        self.s.vault.metadata.return_value=dict(configured=False,revision=0)
        self.s.swarm=SimpleNamespace(db_path=self.path,org_parallelism=2,org_deployment="fixture",org_shutdown=Event())
