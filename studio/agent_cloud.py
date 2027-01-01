"""Personal connections. Trusted host code selects the agent slot.

Models and their tools have no access to the store, keys or secret reader.
"""
import base64
from contextlib import contextmanager
from functools import partial
from hmac import compare_digest
import os
import re
import sqlite3

from .agent_core import POLL_STEPS
from .agent_store import Slot, StoreError, identifier


# Bound completed mail turns, not elapsed time or attempts at an unfinished reply.
_MAIL_BURST = 3
# Retain the actual count past the threshold until a concurrent work turn consumes it.
_MAX_MAIL_COUNT = 2**31 - 1
_WORK = ("peer", "placement", "initiative")


def _cursor_snapshot(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_poll'").fetchone():
        row = db.execute("SELECT * FROM agent_poll").fetchone()
        if row:
            return row["replies"], row["first"], row["peer_due"], row["generation"]
    return 0, 0, False, 0


def _cursor(db):
    return _cursor_snapshot(db)[:3]


def _install_cursor(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_poll(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), replies INTEGER, first INTEGER,
        peer_due INTEGER NOT NULL CHECK(peer_due IN (0,1)), generation INTEGER NOT NULL DEFAULT 0)""")


def _count_mail(db):
    """Count one newly confirmed automatic reply in its receipt transaction."""
    _install_cursor(db)
    db.execute("""INSERT INTO agent_poll(singleton,replies,first,peer_due) VALUES(1,1,0,0)
        ON CONFLICT(singleton) DO UPDATE SET replies=min(replies+1,?)""", (_MAX_MAIL_COUNT,))


def _same_work(live, cursor):
    return live[1] == cursor[1] and (not cursor[2] or live[2])


def _reset_mail(db, cursor, replies, generation):
    live = _cursor_snapshot(db)
    if live[3] != generation or not _same_work(live,cursor) or live[0] < replies:
        return None
    if replies:
        _install_cursor(db)
        db.execute("UPDATE agent_poll SET replies=replies-?,generation=generation+1 WHERE singleton=1",(replies,))
        return generation+1
    return generation


def _observe_mail(agent, transport, *, expected=None):
    # This read-only catch-up is independent of a model turn. A failed
    # connection or unavailable older server cannot starve ordinary mail.
    from . import agent_messages
    try:
        return agent_messages.catch_up(agent,transport,expected=expected)
    except Exception:
        return "waiting"


def _reconcile_receipts(agent, transport=None, *, tables=None):
    """Recover one due terminal receipt per adapter, never open new work."""
    if tables is None:
        with agent.store() as db:
            tables = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE name IN ('agent_sandboxes','agent_live_calls')")}
    if "agent_sandboxes" in tables:
        # Terminal receipts remain due even after a pause or disconnection.
        from . import agent_managed
        agent_managed.reconcile(agent)
    if "agent_live_calls" in tables:
        from . import agent_live
        try:
            agent_live.reconcile(agent, transport)
        except (OSError, ValueError):
            # A delayed signed receipt must not starve personal work.
            pass


def _between_turns(agent, transport=None, *, mail=False):
    """One private input catch-up and committed reply, independent of local lanes."""
    from . import agent_mailbox, agent_observation_turn, agent_memory
    try:
        agent_mailbox.Tools(agent).poll()
    except Exception:
        pass  # Delayed private mail never starves unrelated work.
    # Complete local work first, even if Studio is offline.
    with agent.store() as db:
        observe=agent_observation_turn.enabled(db,shared=True) or bool(agent_memory.settings(db))
        paused=db.execute("SELECT paused FROM person").fetchone()[0]
        replies=db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mail_replies'").fetchone()
    if mail or observe:
        _observe_mail(agent,transport)
    if replies and not paused:
        # Independent of whether another goal is queued, settle at most one
        # previously chosen, committed reply. Its original source/approval
        # and durable dispatch claim still govern the effect; no inference.
        try:
            return agent_mailbox.Tools(agent).dispatch_reply()
        except (OSError,ValueError):
            pass
    return "idle"


def _studio_turn(agent, cursor, transport, mail, *, area="poll", advance_attention=False, attention_steps=None, **participation):
    """Choose the order of existing checks. Only an unused turn can pass to another lane."""
    from . import agent_peer_work, agent_placement, agent_initiative, agent_observation_turn, agent_mail_outbox
    with agent.store() as db:
        snapshot = _cursor_snapshot(db)
        cursor = snapshot[:3] if cursor is None else cursor
        generation = snapshot[3]
        observe=agent_observation_turn.enabled(db)
    replies, first, peer_due = cursor
    lanes=(*_WORK,"attention") if observe else _WORK
    first%=len(lanes)
    work = lanes[first:] + lanes[:first] if area != "chat" else ()
    due = bool(work and replies >= _MAIL_BURST)
    inbox = ("mail",) if mail else ()
    order = work + inbox if due else inbox + work
    reset, work_reset, cap, count_completed, worked = due, False, False, False, False
    # A work hint can give away a work-capable turn before the private peer
    # study gets a chance. Repay that missed check on the next scheduled
    # poll available for Studio work. Hints never run personal studies.
    repay_peer = area == "poll" and peer_due
    if repay_peer:
        order = ("peer",) + tuple(lane for lane in order if lane != "peer")
    standby = "idle"
    lane=None
    try:
        for lane in order:
            if lane != "mail" and reset:
                # The due work turn (or an otherwise unused mail turn) now
                # has its first chance. Later mail acknowledgements belong
                # to the new burst, including ones committed during this work.
                with agent.store(write=True) as db:
                    current = _reset_mail(db,cursor,replies,generation)
                reset, work_reset, replies = False, True, 0
                if current is not None:
                    generation = current
                elif due:
                    # A newer worker already used this due turn. Do not
                    # consume its new burst or follow the stale work order.
                    first, peer_due = cursor[1:]
                    return "busy"
            if lane == "mail":
                # Count finished answers, including multi-step ones. A chat-only
                # hint cannot spend the next work-capable turn. Preserve the
                # due turn across a definite next step, but keep uncertain
                # replies in front until their receipt is reconciled.
                cap = replies >= _MAIL_BURST
                with agent_mail_outbox.scheduled(agent) as turn:
                    state = mail()
                if state in ("answered", "completed"):
                    # Real signed deliveries and reads count once at their
                    # exact acknowledgement, not again on a replayed status.
                    count_completed = not turn["direct"]
                    cap = False
                elif state == "ready":
                    cap = False
                elif state in ("idle", "inactive", "confirmed_wait"):
                    replies += turn["confirmed"]
                    reset, cap = bool(work and replies) and not work_reset, False
                    if state != "idle":
                        standby = "held" if state == "inactive" else "waiting"
                    continue
            elif lane == "peer":
                if area != "poll":
                    peer_due = True
                    continue
                peer_due = False
                state = agent_peer_work.advance(agent, transport=transport, distinguish_wait=True)
                if state == "waiting":  # Receipt check. A fresh wait decision returns "waited".
                    if standby == "idle":
                        standby = state
                    continue
            elif lane == "placement":
                from . import agent_anam_provision
                state=agent_anam_provision.coordinator(agent,transport,distinguish_wait=True)
                if state=="confirmed_wait":
                    # A pending receipt is not a new paid operation. Keep
                    # waiting visible without reserving this work lane.
                    if standby=="idle":
                        standby="waiting"
                    state="idle"
                if state=="idle":
                    state = agent_placement.idle(agent, transport=transport, distinguish_wait=True)
                if state == "confirmed_wait":
                    if standby == "idle":
                        standby = "waiting"
                    continue
            elif lane == "attention":
                state=agent_observation_turn.wake(agent,advance=True,steps=attention_steps) if advance_attention else agent_observation_turn.wake(agent)
            else:
                state = agent_initiative.idle(agent, transport=transport, distinguish_wait=True, **participation)
                if state == "confirmed_wait":  # No new board decision was reserved.
                    if standby == "idle":
                        standby = "waiting"
                    continue
            if state != "idle":
                if lane != "mail":
                    worked = True
                    reset = bool(replies) and not work_reset
                    # An owed check is not a new round-robin selection.
                    if not (lane == "peer" and repay_peer and first != 0):
                        first = (lanes.index(lane) + 1) % len(lanes)
                return "waiting" if state == "waited" else state
        # A separately approved new-event wake can allocate private local
        # attention even when the shared board and ordinary inbox are quiet.
        # It does not send, infer or count as a board decision on this turn.
        if observe and area=="chat" and standby!="held":
            state=agent_observation_turn.wake(agent,advance=True,steps=attention_steps) if advance_attention else agent_observation_turn.wake(agent)
            if state!="idle":
                return state
        return standby
    except Exception:
        # A failed work check may have sent a request. Never pass that turn
        # elsewhere, but rotate the next work turn so a persistent error in
        # one lane cannot prevent the other lanes from being checked.
        if lane in work:
            worked = True
            reset = bool(replies) and not work_reset
            if not (lane == "peer" and repay_peer and first != 0):
                first = (lanes.index(lane) + 1) % len(lanes)
        raise
    finally:
        if reset or cap or count_completed or worked or (first, peer_due) != cursor[1:]:
            with agent.store(write=True) as db:
                live = _cursor_snapshot(db)
                live_replies, live_first, live_peer, latest = live
                # A non-due work turn or uncertain reply consumes only
                # its preceding quota, not a replacement burst that happens
                # to have the same counts and work cursor after another poll.
                advance = False
                if latest == generation:
                    if (reset or cap) and _same_work(live,cursor) and live_replies >= replies:
                        consumed = replies if reset else max(0, replies - (_MAIL_BURST - 1))
                        live_replies -= consumed
                        advance = bool(consumed)
                    # Never replace an independently advanced scheduling key.
                    live_first = first if live_first == cursor[1] else live_first
                    live_peer = peer_due if live_peer == cursor[2] else live_peer
                    advance = advance or worked or (live_first, live_peer) != live[1:3]
                if count_completed:
                    live_replies = min(_MAX_MAIL_COUNT, live_replies + 1)
                saved = (live_replies, live_first, live_peer, latest+int(advance))
                if saved != live:
                    _install_cursor(db)
                    db.execute("""INSERT OR REPLACE INTO agent_poll(singleton,replies,first,peer_due,generation)
                        VALUES(1,?,?,?,?)""", saved)


class Fleet:
    """Run independent agents on one operator’s persistent disk."""

    def __init__(self, directory, key):
        self.directory, self._key = directory, key

    def slot(self, name):
        return Slot(self.directory, name, self._key)

    def tick(self, slots, *, steps=None, decide=False, studios=None, peers=None, mail=False, mail_tools=False,
             participate=0, allow_paid_participation=False, oversee_participation=False,
             resources=False, owner_resources=False, apps=False, mail_policy=None, _sponsored=None):
        """Advance personal work, then take one eligible Studio turn when idle."""
        from .agent import Agent
        from . import agent_activity
        from .client_connector import Unavailable
        names = list(dict.fromkeys(slots))
        if not names or len(names) > 100 or not all(identifier(name) for name in names):
            raise ValueError("Choose one to 100 agent slots.")
        if steps is not None and (type(steps) is not int or not 1 <= steps <= POLL_STEPS):
            raise ValueError(f"Choose one to {POLL_STEPS} steps per agent.")
        if type(decide) is not bool:
            raise ValueError("Choose whether to use personal decisions.")
        if type(resources) is not bool or type(owner_resources) is not bool:
            raise ValueError("Choose whether to offer authorized resources on this agent's turns.")
        if (type(mail) is not bool or type(mail_tools) is not bool or type(apps) is not bool
                or apps and not mail_tools):
            raise ValueError("Choose whether to answer Studio mail.")
        if (participate is not None and (type(participate) is not int or not 0 <= participate <= 5000)
                or type(allow_paid_participation) is not bool or type(oversee_participation) is not bool
                or (allow_paid_participation or oversee_participation) and participate == 0):
            raise ValueError("Choose a decision count or ongoing participation before approving additional options.")
        if studios is not None and (not isinstance(studios, dict) or not set(studios) <= set(names)):
            raise ValueError("Supply adapters only for the requested slots.")
        if peers is not None and (not isinstance(peers,dict) or not set(peers)<=set(names)):
            raise ValueError("Supply personal peer transports only for the requested slots.")
        result = {}
        for name in names:
            activity = None
            local_help_only = False
            try:
                agent = Agent(self.slot(name))
                with agent.store() as db:
                    if _sponsored is not None:
                        # This slot handle belongs only to this iteration, including
                        # detached dispatches made before the signed mail poll.
                        if not _sponsored(db):
                            raise ValueError("Check the original worker placement.")
                        agent.path._sponsored = _sponsored
                    tables = {r[0] for r in db.execute(
                        "SELECT name FROM sqlite_master WHERE name IN ('agent_sandboxes','agent_live_calls')")}
                activity = agent_activity.begin(agent, (peers or {}).get(name))
                _reconcile_receipts(agent, (peers or {}).get(name), tables=tables)
                if studios and name in studios:
                    try:
                        agent.connect(studios[name], reconcile=False)
                    except (Unavailable, OSError, sqlite3.OperationalError):
                        # A pinned shared step must still pass its version and
                        # permission checks. Unrelated local work can continue.
                        agent.disconnect()
                transport = (peers or {}).get(name)
                result[name] = agent.run(steps=steps, decide=decide).get("state", "idle")
                reply=_between_turns(agent, transport, mail=mail or mail_tools)
                local_help_only = result[name] == "help" and reply in ("idle", "accepted")
                if result[name] != "idle":
                    continue
                if reply!="idle":
                    # Only a positive mail receipt completes this idle turn.
                    result[name]=("completed" if reply=="accepted" else
                                  "waiting" if reply in ("unknown","reserved") else "held")
                    continue
                answer = None
                if mail or mail_tools:
                    from . import agent_arrival_mail
                    options = {"mail_policy": mail_policy} if mail_policy is not None else {}
                    if decide:
                        options["decide"] = True
                    if apps:
                        options["apps"] = True
                    if resources or owner_resources:
                        options["resources"] = True
                    answer = partial(agent_arrival_mail.idle, agent, transport=transport,
                                     mail_tools=mail_tools, distinguish_wait=True, **options)
                result[name] = _studio_turn(agent, None, transport, answer, participate=participate,
                    allow_paid_participation=allow_paid_participation, oversee_participation=oversee_participation,
                    **({"resources": True} if resources else {}))
            except (OSError, ValueError, StoreError, sqlite3.OperationalError):
                result[name] = "check slot"
            except Exception as error:
                # Injected HTTP clients can raise their own status exception.
                # Like the built-in HTTPS transport, never accept an unsigned
                # denial as a receipt or let it stop the rest of the fleet.
                status = getattr(getattr(error, "response", None), "status_code", None)
                if not (peers or {}).get(name) or type(status) is not int or not 400 <= status <= 599:
                    raise
                result[name] = "check slot"
            finally:
                if activity:
                    state = result.get(name, "check slot")
                    # Personal help may be an explicit terminal decline.
                    # Let the existing idle report check the actual unresolved
                    # local backlog. Separate receipt work or Studio help
                    # still accounts for its own waiting state.
                    activity.finish("idle" if local_help_only and state == "help" else state)
        return result


@contextmanager
def deployment():
    """Read only the personal host settings. Never fall back to Studio."""
    from pathlib import Path
    directory = os.environ.get("AGENT_DATA_DIR")
    try:
        key = base64.b64decode(os.environ.get("AGENT_KEY", ""), altchars=b"-_", validate=True)
    except ValueError:
        key = b""
    if not directory or not Path(directory).is_absolute() or len(key) != 32:
        raise ValueError("Set AGENT_DATA_DIR to a private absolute path and AGENT_KEY to a base64-encoded 32-byte operator key.")
    root = Path(directory).resolve()
    if not root.is_dir() or root.stat().st_mode & 0o077:
        raise ValueError("Use a private agent directory accessible only to its owner.")
    yield Fleet(root, key)


def _sealed(agent):
    if not isinstance(agent.path, Slot):
        raise ValueError("Saving credentials requires an operator-managed agent slot.")


def _check(label, provider):
    identifier(label)
    if not isinstance(provider, str) or not re.fullmatch(r"[a-z][a-z0-9._:-]{0,255}", provider):
        raise ValueError("Use a stable provider identifier.")


def _read(db, label, provider):
    from . import agent_store
    _check(label, provider)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_connections'").fetchone():
        return ""
    row = db.execute("SELECT value FROM personal_connections WHERE label=? AND provider=?",
                     (label, provider)).fetchone()
    if not row:
        return ""
    purpose = agent_store.encode(["connection", label, provider, connection_generation(db, label, provider)])
    return agent_store.unseal(db, purpose, row[0]).decode("ascii")


def connection_generation(db,label,provider,*,renew=False,ensure=False):
    """Private connection lifecycle, independent of the exact secret value.

    Consumers pin a generation so forgetting and reinstalling the same key
    cannot resurrect an old authorized operation. Existing slots are not
    required to rewrite their credential table.
    """
    _check(label,provider)
    if renew or ensure:
        db.execute("""CREATE TABLE IF NOT EXISTS personal_connection_generations(
            label TEXT NOT NULL,provider TEXT NOT NULL,generation TEXT NOT NULL,
            PRIMARY KEY(label,provider))""")
    elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_connection_generations'").fetchone():
        return None
    if renew or ensure:
        from secrets import token_hex
        if renew:
            db.execute("INSERT OR REPLACE INTO personal_connection_generations VALUES(?,?,?)",(label,provider,token_hex(32)))
        else:
            db.execute("INSERT OR IGNORE INTO personal_connection_generations VALUES(?,?,?)",(label,provider,token_hex(32)))
    row=db.execute("SELECT generation FROM personal_connection_generations WHERE label=? AND provider=?",(label,provider)).fetchone()
    return row[0] if row else None


def _put(db, label, provider, value, replace, *, renewing=("", "")):
    from . import agent_store
    _check(label, provider)
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,8192}", value) or type(replace) is not bool:
        raise ValueError("Supply a valid provider credential.")
    db.execute("""CREATE TABLE IF NOT EXISTS personal_connections(
        label TEXT PRIMARY KEY, provider TEXT NOT NULL, value BLOB NOT NULL)""")
    saved = db.execute("SELECT provider FROM personal_connections WHERE label=?", (label,)).fetchone()
    if saved:
        if saved[0] != provider:
            raise ValueError("That label belongs to another provider.")
        if compare_digest(_read(db, label, provider), value):
            return label
        if not replace:
            raise ValueError("That label is in use. Explicitly authorize a replacement.")
        # A changed connection retires every grant bound to its old key.
        # Reinstalling those bytes later must not revive an obsolete route.
        # Keep the selected row only until its atomic replacement reads the
        # peer limits. A failed replacement rolls back the whole rotation.
        db.execute("DELETE FROM agent_model_grants WHERE key_env=? AND (actor,route) != (?,?)",
                   ("@" + label, *renewing))
    generation = connection_generation(db,label,provider,renew=True)
    purpose = agent_store.encode(["connection", label, provider, generation])
    sealed = agent_store.seal(db, purpose, value.encode("ascii"))
    db.execute("""INSERT INTO personal_connections VALUES(?,?,?)
        ON CONFLICT(label) DO UPDATE SET value=excluded.value""", (label, provider, sealed))
    return label


def put_secret(agent, label, provider, value, *, replace=False, authorize=None):
    """Trusted host API. Check optional consent in the same sealed write."""
    _sealed(agent)
    with agent.store(write=True) as db:
        if authorize is not None and not authorize(db):
            raise ValueError("The original credential authorization changed.")
        return _put(db, label, provider, value, replace)


def use_secret(agent, label, provider, fn):
    """Call a trusted provider adapter after releasing the database lock."""
    _sealed(agent)
    with agent.store() as db:
        value = _read(db, label, provider)
    if not value:
        raise ValueError("The requested connection is unavailable.")
    return fn(value)


def secret_current(agent, db, label, provider, expected, generation):
    """Check a pinned credential within the caller's sealed local consent snapshot.

    The caller owns the personal transaction. No lock spans provider I/O and
    no secret is returned or copied into a receipt.
    """
    _sealed(agent)
    value = _read(db, label, provider)
    return bool(value and isinstance(expected,str) and expected.isascii()
                and value.isascii() and compare_digest(value,expected)
                and connection_generation(db,label,provider)==generation)


def forget_secret(agent, label, provider):
    _sealed(agent)
    with agent.store(write=True) as db:
        if not _read(db, label, provider):
            return False
        db.execute("DELETE FROM personal_connections WHERE label=? AND provider=?", (label, provider))
        connection_generation(db,label,provider,renew=True)
        db.execute("DELETE FROM agent_model_grants WHERE key_env=?", ("@" + label,))
    return True


def grant_model(agent, label, route, *, value=None, replace=False, **limits):
    """Bind a sealed connection to a model and independent price and usage limits."""
    from . import agent_inference
    _sealed(agent)
    provider = route.partition(":")[0]
    if provider not in ("openai", "anthropic"):
        raise ValueError("Choose a supported external inference provider.")
    _check(label, provider)
    with agent.store(write=True) as db:
        if value is not None:
            _put(db, label, provider, value, replace, renewing=(agent.actor, route))
        peer = agent_inference.grant(db, agent.actor, route=route, key_env="@" + label, **limits)
    return {"label": label, "route": route, **peer}


def grant_pool(agent, label, route, **limits):
    """Opt just this managed agent and route into an operator-defined account pool."""
    from . import agent_inference, agent_model_pool
    _sealed(agent)
    with agent.store(write=True) as db:
        peer = agent_inference.grant(db, agent.actor, route=route, key_env=agent_model_pool.reference(label), **limits)
    return {"route": route, "pooled": True, **peer}


def forget_pool(agent, label):
    """Unlink every route on this slot that still uses this pool, even after host removal."""
    from .agent_model_pool import reference
    _sealed(agent)
    with agent.store(write=True) as db:
        return bool(db.execute("DELETE FROM agent_model_grants WHERE actor=? AND key_env=?",
                               (agent.actor, reference(label))).rowcount)
