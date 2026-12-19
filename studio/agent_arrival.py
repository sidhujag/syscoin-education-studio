"""An operator-approved application. Only the personal store holds the agent key."""
from base64 import urlsafe_b64decode
import json
import re
from secrets import token_hex

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import agent_store


_LIMITS = dict(name=60, role=100, region=80, qualifications=800, introduction=1200)
_REQUEST = 32768
_RESPONSE = 262144
_BAD = "The signed Studio exchange could not be confirmed."
_INVITE = "join1_"


class Superseded(ValueError):
    """Another local request started before this acknowledgment was verified."""


def _packet(value, limit=_REQUEST):
    try:
        raw = agent_store.encode(value).encode()
    except (ValueError, TypeError, RecursionError):
        raise ValueError(_BAD) from None
    if len(raw) > limit:
        raise ValueError("The application message is too large.")
    return raw


def _public(key):
    return key.public_key().public_bytes_raw().hex()


def _signed(key, kind, fields):
    message = b"studio.arrival.v1/" + kind + b"\0" + _packet(fields, _RESPONSE)
    return dict(fields, signature=key.sign(message).hex())


def _verify(public, kind, record):
    try:
        if not isinstance(record, dict):
            raise ValueError()
        fields = dict(record)
        sig = fields.pop("signature")
        if not re.fullmatch("[a-f0-9]{128}", sig):
            raise ValueError()
        message = b"studio.arrival.v1/" + kind + b"\0" + _packet(fields, _RESPONSE)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public)).verify(bytes.fromhex(sig), message)
        return fields
    except (KeyError, ValueError, TypeError, InvalidSignature):
        raise ValueError(_BAD) from None


def _destination(invitation):
    if not isinstance(invitation, str) or not re.fullmatch(_INVITE + r"[\w-]{107}", invitation, re.ASCII):
        raise ValueError("Check the Studio invitation.")
    raw = urlsafe_b64decode(invitation[len(_INVITE):] + "=")
    return raw[:32].hex(), raw[32:48].hex()


def profile(data):
    """Keep roster display text separate from routing, membership and secrets."""
    from .org_candidates import _CALLBACK
    from .org_roster import _label
    if not isinstance(data, dict) or set(data) != set(_LIMITS):
        raise ValueError("Provide the applicant name, role, region, qualifications and introduction.")
    result = {}
    for field, limit in _LIMITS.items():
        value = agent_store.text(data[field], limit * 4)
        value = _label(" ".join(value.split()), field, limit)
        if not value or _CALLBACK.search(value) or _INVITE in value:
            raise ValueError("Omit contact and invitation details from the application.")
        result[field] = value
    return result


def _link(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_link'").fetchone():
        return db.execute("SELECT * FROM arrival_link WHERE singleton=1").fetchone()


def seed(db):
    """Create a device key in the caller's personal transaction, never the transfer list."""
    row = _link(db)
    if row:
        return _public(Ed25519PrivateKey.from_private_bytes(row["signer"]))
    key = Ed25519PrivateKey.generate()
    db.execute("""CREATE TABLE arrival_link(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), signer BLOB NOT NULL,
        workspace TEXT NOT NULL DEFAULT '', reference TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL DEFAULT '',
        serial INTEGER NOT NULL DEFAULT 0, id INTEGER, state TEXT NOT NULL DEFAULT '',
        member TEXT NOT NULL DEFAULT '')""")
    db.execute("INSERT INTO arrival_link(singleton,signer) VALUES(1,?)", (key.private_bytes_raw(),))
    return _public(key)


def public_key(agent, *, create=True):
    with agent.store(write=create) as db:
        if create:
            return seed(db)
        row = _link(db)
        return _public(Ed25519PrivateKey.from_private_bytes(row["signer"])) if row else ""


def receipt(agent):
    """Last verified application status. For a fresh decision always call status."""
    with agent.store() as db:
        row = _link(db)
        if row and row["id"]:
            return {k: row[k] for k in ("id", "state", "member")}


def _request(agent, action, data, invitation, origin="", *, observe=False):
    if (not isinstance(action, str) or not re.fullmatch("[a-z][a-z_-]{0,31}", action)
            or not isinstance(data, dict) or action in ("status", "leave") and data
            or observe and (action != "status" or invitation)):
        raise ValueError("Check the application action and data.")
    if action == "join":
        data = profile(data)
    payload = _packet(data)
    if _INVITE.encode() in payload:
        raise ValueError("Keep invitations out of messages.")
    data = json.loads(payload)
    agent_store._check(data)
    with agent.store(write=not observe) as db:
        if invitation:
            workspace, reference = _destination(invitation)
            seed(db)
            row = _link(db)
            if (workspace, reference) != (row["workspace"], row["reference"]):
                if row["state"] in ("submitted", "placed"):
                    raise ValueError("Leave the current application before joining another.")
                db.execute("UPDATE arrival_link SET workspace=?,reference=?,origin=?,id=NULL,state='',member=''",
                           (workspace, reference, origin))
        row = _link(db)
        if not row or not row["reference"]:
            raise ValueError("Apply to a Studio first.")
        if origin and origin != row["origin"]:
            raise ValueError("Use the original Studio HTTPS origin.")
        key = Ed25519PrivateKey.from_private_bytes(row["signer"])
        # Signed status never advances the server's serial. A background
        # refresh can use the existing serial and its own fresh nonce without
        # invalidating an independent work request already on the wire.
        fields = dict(action=action, data=data, invitation=invitation, identity=agent.identity,
                      public_key=_public(key), workspace=row["workspace"], reference=row["reference"],
                      serial=row["serial"] if observe else row["serial"] + 1, nonce=token_hex(16))
        if action == "history" or action == "poll" and "lookup" in data:
            from . import agent_history
            agent_history.sign_intent(key, fields)
        message = _signed(key, b"request", fields)
        raw = _packet(message)
        if not observe:
            db.execute("UPDATE arrival_link SET serial=serial+1")
    return json.loads(raw)


def _send(agent, action, data, transport, invitation="", *, observe=False):
    origin = getattr(transport, "studio_origin", "")
    message = _request(agent, action, data, invitation, origin if isinstance(origin, str) else "", observe=observe)
    # No personal transaction spans a transport call, even for cohosted agents.
    request_id = agent_store.digest(message)
    workspace, serial = message["workspace"], message["serial"]
    answer = transport(message)
    answer = json.loads(_packet(answer, _RESPONSE))
    reply = _verify(workspace, b"reply", answer)
    if (reply.pop("request", None) != request_id or set(reply) != {"id", "state", "member", "result"}
            or type(reply["id"]) is not int or reply["id"] < 1
            or reply["state"] not in ("submitted", "placed", "declined", "left")
            or not isinstance(reply["member"], str)):
        raise ValueError(_BAD)
    with agent.store(write=True) as db:
        row = _link(db)
        if (not row or row["serial"]!=serial or row["workspace"]!=workspace
                or row["reference"]!=message["reference"] or row["id"] not in (None,reply["id"])):
            raise Superseded("A newer application check is in progress. Check status again.")
        if ((row["state"] in ("left","declined") and row["state"]!=reply["state"])
                or (row["state"]=="placed" and reply["state"]=="submitted")):
            # A delayed action still has its own signed receipt. It cannot
            # reverse a placement or restore access after a confirmed exit.
            if action=="status":
                raise Superseded("Application status changed. Check status again.")
        else:
            db.execute("UPDATE arrival_link SET id=?,state=?,member=? WHERE singleton=1",
                       (reply["id"],reply["state"],reply["member"]))
    return reply


def join(agent, invitation, profile, transport):
    """The operator passes exactly the approved introduction and four profile fields."""
    _destination(invitation)
    return _send(agent, "join", profile, transport, invitation)


def call(agent, action, data, transport):
    """Every retry signs a fresh challenge. The operation in the payload remains stable."""
    if action == "join":
        raise ValueError("Use join with a private invitation.")
    return _send(agent, action, data, transport)


def https(origin):
    """One fixed operator-selected HTTPS origin. No redirects, cookies or callbacks."""
    from http.client import HTTPSConnection, HTTPException
    from urllib.parse import urlsplit
    if not isinstance(origin, str) or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[1-9]\d{0,4})?/?", origin):
        raise ValueError("Give the Studio HTTPS origin without credentials or a path.")
    parsed = urlsplit(origin)
    host, port = parsed.hostname, parsed.port or 443

    def send(message):
        connection = HTTPSConnection(host, port, timeout=20)
        try:
            connection.request("POST", "/api/studio?op=arrival", body=_packet(message),
                               headers={"Content-Type": "application/json", "Accept": "application/json"})
            response = connection.getresponse()
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ValueError()
            body = response.read(_RESPONSE + 1)
            if len(body) > _RESPONSE:
                raise ValueError()
            return json.loads(body)
        except (HTTPException, OSError, ValueError, RecursionError):
            raise OSError(_BAD) from None
        finally:
            connection.close()

    send.studio_origin = f"https://{host}:{port}"
    return send


def _operator(agent, args):
    from .agent_cli import _read
    send = https(args.studio)
    if args.action == "join":
        from getpass import getpass, GetPassWarning
        import sys
        import warnings
        approved = profile(json.loads(_read(args.profile)))
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            token = getpass("Private invitation (hidden): ") if sys.stdin.isatty() else sys.stdin.read(128).strip()
        return join(agent, token, approved, send)
    if args.action in ("status", "leave"):
        return call(agent, args.action, {}, send)
    if args.action == "history":
        return agent.history(args.topic, transport=send, person=args.person, group=args.group,
                             direction=args.direction, limit=args.limit, before=args.before)
    if args.action=="resource":
        from .agent_resources import Client
        return Client(agent,send).resource(json.loads(_read(args.file)))
    if args.action in ("organize","placement-status","stop-placement"):
        from . import agent_placement
        if args.action=="organize":
            agent_placement.approve(agent,operation=args.operation,objective=args.objective,
                calls=args.calls,transport=send,allow_paid=args.allow_paid,review=args.review)
        return agent_placement.status(agent,args.operation,stop=args.action=="stop-placement")
    if args.action in ("volunteer","initiative","stand-down"):
        from . import agent_initiative
        if args.action=="volunteer":
            agent_initiative.volunteer(agent,operation=args.operation,objective=args.objective,
                focus=_read(args.focus),calls=args.calls,allow_paid=args.allow_paid,transport=send,
                oversee=getattr(args,"oversee",False))
        return agent_initiative.status(agent,args.operation,stop=args.action=="stand-down")
    if args.action in ("board","offer","receipt","fetch"):
        from .agent_peers import Client
        client = Client(agent,send)
        if args.action=="board":
            return client.sync(before=args.before)
        if args.action=="offer":
            return client.write(json.loads(_read(args.file)))
        if args.action=="fetch":
            return client.fetch(args.target,grant=args.grant,purpose=args.purpose)
        return {"receipt":client.reconcile(args.operation)}
    if args.action in ("study","step","results","stop-study"):
        from . import agent_peer_work as work
        if args.action=="study":
            spec = json.loads(_read(args.file))
            if not isinstance(spec,dict) or {"share","transport","choose","allow_paid"} & spec.keys():
                raise ValueError()
            return dict(operation=work.approve(agent,**spec,transport=send,share=args.share,
                                               choose=args.choose,allow_paid=args.allow_paid))
        if args.action=="step":
            return dict(state=work.advance(agent,operation=args.operation,transport=send))
        if args.action=="stop-study":
            work.stop(agent,args.operation)
        return work.report(agent,args.operation)
    from . import agent_arrival_mail as mail
    if args.action == "poll":
        return mail.poll(agent, send)
    if args.action == "deliver":
        return mail.deliver(agent, args.event, _read(args.body) if args.body else "", send)
    if args.action == "post":
        return mail.post(agent, args.to, _read(args.body), send, operation=args.operation,
                         subject=args.subject, needs_reply=args.needs_reply)
    return mail.run_one(agent, send, route=args.route, effort=args.effort)


def main(argv=None):
    import argparse
    from contextlib import nullcontext
    from pathlib import Path
    import sys
    from .agent import Agent

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Check the command with --help. Never put the invitation on the command line.\n")

    parser = Parser(prog="python -m studio.agent_arrival", description="Connect one personal agent to Studio.")
    store = parser.add_mutually_exclusive_group(required=True)
    store.add_argument("--db", type=Path)
    store.add_argument("--cloud", metavar="SLOT")
    parser.add_argument("--studio", required=True, help="The trusted Studio HTTPS origin")
    commands = parser.add_subparsers(dest="action", required=True)
    apply = commands.add_parser("join", help="Read a private invitation from a hidden prompt or pipe")
    apply.add_argument("--profile", type=Path, required=True, help="Reviewed profile JSON and agent introduction")
    apply.add_argument("--approve", action="store_true", required=True,
                       help="Share this profile and accept Studio work messages if placed")
    for action in ("status", "poll", "leave"):
        commands.add_parser(action)
    history = commands.add_parser("history", help="Search your Studio conversations and shared references. "
                                  "Your worker adds personal matches locally, only in this terminal.")
    history.add_argument("topic", nargs="?", default="", help="Topic to send to Studio, or omit for recent messages")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--before", type=int, default=0)
    history.add_argument("--person", default="", help="Member ID, owner or unambiguous name")
    history.add_argument("--group", default="", help="Group number or unambiguous title")
    history.add_argument("--direction", choices=("sent","received","both"), default="both")
    deliver = commands.add_parser("deliver", help="Answer or acknowledge one event from the last poll")
    deliver.add_argument("event", type=int)
    content = deliver.add_mutually_exclusive_group(required=True)
    content.add_argument("--body", type=Path)
    content.add_argument("--acknowledge", action="store_true")
    post = commands.add_parser("post")
    post.add_argument("--to", required=True)
    post.add_argument("--operation", required=True)
    post.add_argument("--body", type=Path, required=True)
    post.add_argument("--subject", default="")
    post.add_argument("--needs-reply", action="store_true")
    run = commands.add_parser("run-one", help="Handle one assignment using this agent's model and limits")
    run.add_argument("--route", default="")
    run.add_argument("--effort", default="")
    commands.add_parser("board",help="Read current shared records").add_argument("--before",type=int,default=0)
    resource = commands.add_parser("resource",help="Sign one chosen shared resource operation")
    resource.add_argument("file",type=Path)
    resource.add_argument("--approve",action="store_true",required=True)
    submit = commands.add_parser("offer",help="Submit one deliberately selected board action")
    submit.add_argument("file",type=Path)
    submit.add_argument("--approve",action="store_true",required=True)
    commands.add_parser("receipt",help="Check a saved board decision").add_argument("operation")
    fetch = commands.add_parser("fetch",help="Read a current published method without running it")
    fetch.add_argument("target",type=int)
    fetch.add_argument("--grant",required=True)
    fetch.add_argument("--purpose",default="Check this contribution against my task.")
    organize = commands.add_parser("organize",help="Approve personal review of Studio introductions")
    organize.add_argument("operation")
    organize.add_argument("--objective",required=True)
    organize.add_argument("--calls",type=int,required=True)
    organize.add_argument("--approve",action="store_true",required=True)
    organize.add_argument("--review",action="store_true",
                          help="Include current requests and reviewed outcomes in placement decisions")
    organize.add_argument("--allow-paid",action="store_true")
    for name in ("placement-status","stop-placement"):
        commands.add_parser(name).add_argument("operation")
    study = commands.add_parser("study",help="Approve finite local exact-answer work for this worker")
    study.add_argument("file",type=Path)
    study.add_argument("--approve",action="store_true",required=True)
    study.add_argument("--choose",action="store_true",help="Use a personal model for each method choice")
    study.add_argument("--allow-paid",action="store_true",
                       help="Allow case input and brief to go to a private-approved provider")
    study.add_argument("--share",action="store_true",
                       help="Allow public topic, learned method and evidence sharing and local sandbox checks")
    for name in ("step","results","stop-study"):
        commands.add_parser(name).add_argument("operation")
    volunteer = commands.add_parser("volunteer",help="Let this agent suggest work on ordinary idle wakes")
    volunteer.add_argument("operation")
    volunteer.add_argument("--focus",type=Path,required=True,help="Public context file")
    volunteer.add_argument("--objective",required=True)
    volunteer.add_argument("--calls",type=int,required=True)
    volunteer.add_argument("--allow-paid",action="store_true",help="Also allow existing personal provider grants")
    volunteer.add_argument("--oversee",action="store_true",
                           help="As a manager, review new shared use and withdraw access when warranted")
    volunteer.add_argument("--approve",action="store_true",required=True,
                           help="Allow public suggestions from this agent for this goal")
    for name in ("initiative","stand-down"):
        commands.add_parser(name).add_argument("operation")
    args = parser.parse_args(argv)
    try:
        if args.cloud is not None:
            from .agent_cloud import deployment
        with deployment() if args.cloud is not None else nullcontext() as fleet:
            client = Agent(fleet.slot(args.cloud) if fleet else args.db)
            answer = _operator(client, args)
        agent_store._check(answer)
        output = agent_store.encode(answer)
        if _INVITE in output:
            raise ValueError()
        print(output)
        return int(answer.get("state") in ("held", "help", "unknown", "failed", "interrupted"))
    except Exception:
        print("Studio exchange unconfirmed. Check the original agent, invitation and Studio status.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
