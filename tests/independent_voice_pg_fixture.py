"""Real disposable PG signed participants; only their synthetic operator is mocked."""
from unittest.mock import patch
from dataclasses import replace
from studio import cloud_operator_live
from tests.independent_pg_fixture import IndependentService


def paired(case, *, worker=False):
    f=IndependentService()
    case.addCleanup(f.doCleanups)
    f.setUp()
    f.config=replace(f.config,deployment="pg-voice-fixture")
    f.owner,f.worker=f.cold(),f.cold()
    f.worker.heartbeat()
    case.enterContext(patch.dict("os.environ",STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="synthetic"))
    route=case.enterContext(patch.object(cloud_operator_live,"route",return_value="pg-paired-operator"))
    founder=f.agents["coordinator"]
    case.enterContext(patch.object(cloud_operator_live,"operator",return_value=founder.public_key))
    worker_mode=worker
    for name,worker in f.agents.items():
        case.assertTrue(worker.voice(enabled=True,worker=worker_mode,meet=worker_mode,approver=None if name=="coordinator" else founder)["enabled"])
    return f,route
