"""Provider-free, synthetic Calendar invitation shared by Meet tests."""
from studio.cloud_calendar import Invitation

ACTOR = "spanish-examples"
PEER = "engineering"

def event(actor, now):
    return Invitation(actor,"room","https://meet.google.com/abc-defg-hij",now-30,now+900,
                      actor+"@example.invalid")


def verified_guest(db, service, actor, address, *, expect=True):
    """Install only synthetic completed email-proof evidence for a real signed seat.

    Unlike the old central-account fixture, the actual Calendar reader verifies
    the same placed applicant, identity, key, proof checksum, deadlines and
    workspace tag used by enrollment. Full signed two-message onboarding is
    exercised separately in test_calendar_guests.
    """
    from base64 import urlsafe_b64encode
    from hmac import digest
    from secrets import token_hex
    from studio import cloud_calendar, cloud_email_invites, cloud_identity, cloud_vault, org_email_invites

    config=service.config
    if not getattr(config,"encryption",None):
        config.encryption=urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    batch=cloud_email_invites._active(db)
    assert batch, "A current signed workspace is required"
    row=db.execute("""SELECT * FROM org_arrivals WHERE batch=%s AND member=%s
        AND state='placed' AND sponsor=''""",(batch,actor)).fetchall()
    assert len(row)==1, (actor,batch)
    row=row[0]
    assert row["submitted"] and row["submitted"]<=row["placed"] and row["submitted"]<row["expires"]
    normalized=cloud_identity._email(address)
    assert normalized
    _,lookup=org_email_invites._keys(db,cloud_vault._material(config.encryption))
    tag=digest(lookup,normalized.encode(),"sha256")
    prior=db.execute("SELECT ref FROM org_email_invites WHERE reference=%s",(row["reference"],)).fetchone()
    if prior:
        db.execute("UPDATE org_email_invites SET tag=%s,state='claimed' WHERE ref=%s",(tag,prior[0]))
        db.execute("UPDATE org_email_deliveries SET state='sent' WHERE ref=%s AND stage='proof'",(prior[0],))
    else:
        ref=token_hex(16)
        db.execute("""INSERT INTO org_email_invites(ref,batch,revision,reference,tag,address,masked,state,created,expires)
            VALUES(%s,%s,1,%s,%s,''::bytea,'fixture','claimed',%s,%s)""",
            (ref,batch,row["reference"],tag,row["submitted"]-1,row["expires"]))
        db.execute("""INSERT INTO org_email_deliveries(id,ref,reference,stage,identity,public_key,serial,
            checksum,sealed,created,expires,state,started)
            VALUES(%s,%s,%s,'proof',%s,%s,%s,%s,''::bytea,%s,%s,'sent',%s)""",
            (token_hex(16),ref,row["reference"],row["identity"],row["public_key"],row["serial"],
             row["invite_hash"],row["submitted"]-1,row["expires"],row["submitted"]))
    token=cloud_calendar.contacts(db,config=config).get(actor)
    if expect:
        assert token and token.startswith("guest:"), (actor,batch)
    else:
        assert token is None, (actor,batch)
    return token


def verified_invitation(db, service, invite):
    from dataclasses import replace
    return replace(invite,address=verified_guest(db,service,invite.actor,invite.address))


def withdraw_guest(db, actor):
    db.execute("""UPDATE org_email_invites SET state='revoked'
        WHERE reference IN (SELECT reference FROM org_arrivals WHERE member=%s AND state='placed')""",(actor,))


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
        read=Mock(side_effect=AssertionError("No central provider credential")))
    service.pool = SimpleNamespace(connection=lambda:nullcontext(SimpleNamespace(execute=lambda *a:[])))
    case.addCleanup(service.vault.read.assert_not_called)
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


def choose_join(service, invite):
    """Explicit actor decision for synthetic transport fixtures, not a poll.

    The signed app path is tested separately. Register only this fixture's
    verified synthetic invitation (do not cancel other actors' offers via a
    singleton sync), then exercise the same exact domain decision.
    """
    import time
    from studio import org_attendance, org_store as store
    now = int(time.time())
    with store.database(service.swarm.db_path, write=True) as db:
        org_attendance._register(db, invite, now, service.config.deployment)
        current = org_attendance.view(db, invite.actor, now)
        row = org_attendance._row(db, invite.ticket)
        assert row is not None and current is not None
        assert current["reference"] == org_attendance._reference(row)
        if current["state"] == "ready":
            return
        assert "join" in current["actions"], current
        result = org_attendance.request(db, invite.actor, now, current["reference"], "join")
        assert result["accepted"], result
