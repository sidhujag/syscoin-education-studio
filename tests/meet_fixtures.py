"""Provider-free, synthetic Calendar invitation shared by Meet tests."""
from studio.cloud_calendar import Invitation

ACTOR = "spanish-examples"
PEER = "engineering"

def event(actor, now):
    return Invitation(actor,"room","https://meet.google.com/abc-defg-hij",now-30,now+900,
                      actor+"@example.invalid")


def preload_sdk():
    """After the offline workspace guard, outside timed readiness checks."""
    from importlib import import_module
    import_module("studio.cloud_toolkit")


def signed_workspace(case, *, child=False, worker=False):
    """One actor-owned operator and (optionally) a separately signed child.

    Real invitation, placement, grant and workspace; provider transport alone
    is simulated by callers after the current authenticated Binding.
    """
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    from studio import agent_arrival, cloud_operator_live
    from tests.borrowed_fixture import setup_fixture
    from tests.test_peer_placement import Placement

    team = setup_fixture(case,Placement())
    service = team.service
    service.config.model = ""
    service.swarm.org_index = SimpleNamespace(query=lambda _:None)
    service.vault = SimpleNamespace(metadata=lambda:dict(configured=False,revision=1),
        for_sector=Mock(side_effect=AssertionError("No central provider credential")))
    service.pool = SimpleNamespace(connection=lambda:nullcontext(SimpleNamespace(execute=lambda *a:[])))
    case.addCleanup(service.vault.for_sector.assert_not_called)
    case.enterContext(patch.dict("os.environ",STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="synthetic"))
    case.enterContext(patch.object(cloud_operator_live,"route",return_value="synthetic-paired-operator"))
    case.enterContext(patch.object(cloud_operator_live,"operator",return_value=agent_arrival.public_key(team.agent)))
    case.assertTrue(agent_arrival.voice(team.agent,team.exchange,enabled=True,worker=worker,meet=worker)["enabled"])
    actor="coordinator"
    if child:
        member=team.submit("Meet stage attendee")
        team.call(team.decision())
        actor=agent_arrival.call(member,"status",{},team.exchange)["member"]
        case.assertNotEqual(actor,"coordinator")
        case.assertTrue(agent_arrival.voice(member,team.exchange,enabled=True,worker=worker,meet=worker,approver=team.agent)["enabled"])
    return team,actor
