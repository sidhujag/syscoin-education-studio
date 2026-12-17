"""A single-process substitute for hosted dispatch, with no credentials."""
from types import SimpleNamespace
from studio.catalog import _load_catalog


def hosted(path, sources):
    return SimpleNamespace(db_path=path, catalog=_load_catalog(sources), model_provider="api")


def authorize(swarm, now, provider):
    """Bind a fake provider to the current test epoch without generating owner mail."""
    from unittest.mock import Mock
    from studio import org_capacity, org_store
    swarm.model_provider = "api"
    swarm.org_api_request = provider if isinstance(provider,Mock) else Mock(side_effect=provider)
    swarm.org_api_model = "test-hosted"
    with org_store.database(swarm.db_path,write=True) as db:
        ceiling=getattr(swarm,"org_parallelism",1)
        org_capacity.start(db,ceiling,now,deployment="",ceiling=ceiling)
        db.execute("UPDATE org_control SET budget=96 WHERE budget=0")
        db.execute("CREATE TABLE IF NOT EXISTS org_api_start(id INTEGER PRIMARY KEY,epoch,model,budget)")
        db.execute("INSERT OR REPLACE INTO org_api_start SELECT 1,epoch,?,budget FROM org_control",
                   (swarm.org_api_model,))
    return swarm.org_api_request
