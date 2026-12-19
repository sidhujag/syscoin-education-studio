"""Signed, opt-in exchange. A board read is data, never a job or a tool call."""
import json

from . import agent_arrival as arrival, agent_arrival_mail, agent_store
from .agent_store import digest, encode, identifier


def _outbox(db):
    db.execute("""CREATE TABLE IF NOT EXISTS peer_outbox(
        workspace TEXT, reference TEXT, operation TEXT, epoch INTEGER NOT NULL,
        checksum TEXT NOT NULL, payload TEXT NOT NULL, result TEXT,
        PRIMARY KEY(workspace,reference,operation))""")


class Client:
    """One connection to an existing signed placement, independent of hosted turns.

    Do not open a personal write transaction around a call. The local intent,
    remote transaction and local acknowledgement are independent commits.
    """
    def __init__(self, agent, transport, *, before_dispatch=None, before_retry=None):
        self.agent = agent
        self.before_dispatch = before_dispatch
        self.before_retry = before_retry
        with agent.store() as db:
            link = arrival._link(db)
            if not link or not link["reference"]:
                raise ValueError("Apply to a Studio first.")
            self.workspace, self.reference = link["workspace"],link["reference"]
            self.epoch = db.execute("SELECT epoch FROM person").fetchone()[0]
            self.origin = link["origin"]
        self.transport = transport
        self._tag = (agent.path.peer_operator(self.workspace)
                     if hasattr(agent.path,"peer_operator") else "0"*64)

    def _guard(self, db, *, settle=False):
        seat = arrival._link(db)
        epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
        if (not seat or (seat["workspace"],seat["reference"])!=(self.workspace,self.reference)
                or not settle and (paused or self.epoch!=epoch)):
            raise ValueError("Check this personal worker and its placement.")

    def _send(self, request, *, channel="board"):
        settle = request.get("action")=="receipt"
        def dispatch(message):
            with self.agent.store() as db:
                self._guard(db,settle=settle)
                # Recheck the owner of the intent after the serial, including
                # a lost receipt lookup immediately before a resumed write.
                if not settle and self.before_dispatch and not self.before_dispatch(db):
                    raise ValueError("This personal approval is no longer active.")
            return self.transport(message)
        # Binding must precede the transport, even if enrollment changes just
        # before the local serial is acquired. Preserve HTTPS origin checks.
        bound = agent_arrival_mail._bound(dispatch,dict(workspace=self.workspace,reference=self.reference))
        bound.studio_origin = getattr(self.transport,"studio_origin","")
        payload = dict(request,operator=self._tag) if channel=="board" else request
        answer = arrival.call(self.agent,channel,payload,bound)
        with self.agent.store() as db:
            self._guard(db,settle=settle)
        if ((not settle and answer["state"]!="placed") or not isinstance(answer["result"],dict)):
            raise ValueError("Recheck the signed placement.")
        return answer["result"]

    def sync(self, *, before=0):
        """One page, newest first. A grant belongs to the returned goal and assignment."""
        return self._send(dict(action="sync",before=before))

    def pages(self, *, grant=None):
        """Read beyond the first page. Do not combine grants across a role change."""
        before = 0
        while True:
            page = self.sync(before=before)
            if grant is not None and page["grant"]!=grant:
                raise ValueError("The shared goal or current placement changed.")
            grant = page["grant"]
            yield page
            after = page["before"]
            if not after:
                return
            if type(after) is not int or after<1 or before and after>=before:
                raise ValueError("Invalid board page.")
            before = after

    def fetch(self, target, *, grant, purpose="Check this contribution against my task."):
        """A fresh, current-version check. Never execute on receipt."""
        return self._send(dict(action="fetch",grant=grant,target=target,purpose=purpose))

    def task_history(self, target, *, grant, before=0):
        return self._send(dict(action="task_history",target=target,grant=grant,before=before))

    def _key(self, operation):
        return self.workspace,self.reference,identifier(operation)

    def _saved(self, db, operation):
        return db.execute("""SELECT * FROM peer_outbox WHERE workspace=? AND reference=?
                            AND operation=?""", self._key(operation)).fetchone()

    def _finish(self, operation, result):
        with self.agent.store(write=True) as db:
            self._guard(db,settle=True)
            db.execute("""UPDATE peer_outbox SET result=coalesce(result,?)
                           WHERE workspace=? AND reference=? AND operation=?""",
                       (encode(result),*self._key(operation)))
        return result

    def reconcile(self, operation):
        """Read an old local/remote acknowledgement. Never attempt a new action."""
        with self.agent.store(write=True) as db:
            self._guard(db,settle=True)
            _outbox(db)
            row = self._saved(db,operation)
        if not row:
            raise ValueError("There is no such local decision.")
        if row["result"]:
            return json.loads(row["result"])
        check = self._send(dict(action="receipt",operation=operation,checksum=row["checksum"]))
        if check["committed"]:
            return self._finish(operation,check["result"])

    def resume(self, operation):
        """Resume only an explicitly selected, locally recorded board action."""
        result = self.reconcile(operation)
        if result is not None:
            return result
        if self.before_retry:
            self.before_retry()
        with self.agent.store() as db:
            self._guard(db)
            row = self._saved(db,operation)
            if not row or row["epoch"]!=self.epoch:
                raise ValueError("Choose fresh work after a personal pause.")
        return self._finish(operation,self._send(json.loads(row["payload"])))

    def write(self, request):
        if not isinstance(request,dict) or request.get("action") not in (
                "publish","withdraw","claim","release","close","task") or "operator" in request:
            raise ValueError("Use a supported peer write.")
        operation = identifier(request.get("operation"))
        payload = arrival._packet(request)
        request = json.loads(payload)
        agent_store._check(request)
        checksum = digest(request)
        with self.agent.store(write=True) as db:
            self._guard(db)
            _outbox(db)
            saved = self._saved(db,operation)
            if saved:
                if saved["checksum"]!=checksum:
                    raise ValueError("An existing peer operation has different contents.")
            else:
                db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,NULL)",
                           (*self._key(operation),self.epoch,checksum,payload.decode()))
        if saved:
            return self.resume(operation)
        return self._finish(operation,self._send(request))

    def publish(self, item, *, grant, operation, reference=None, knowledge=None):
        return self.write(dict(action="publish",grant=grant,operation=operation,item=item,
                               **({"knowledge":knowledge} if knowledge is not None else {}),
                               **({"reference":reference} if reference is not None else {})))

    def task(self, target, step, *, grant, operation, stamp, body, member="", reference=None):
        """Accept only a choice from this opportunity's current task summary."""
        return self.write(dict(action="task",target=target,step=step,grant=grant,operation=operation,
                               stamp=stamp,body=body,member=member,
                               **({"reference":reference} if reference is not None else {})))

    def claim(self, target, *, grant, operation, seconds=900):
        return self.write(dict(action="claim",target=target,grant=grant,operation=operation,seconds=seconds))

    def release(self, target, *, grant, operation, lease):
        return self.write(dict(action="release",target=target,lease=lease,grant=grant,operation=operation))

    def withdraw(self, target, *, grant, operation, reason=""):
        return self.write(dict(action="withdraw",target=target,grant=grant,operation=operation,reason=reason))

    def close(self, target, *, grant, operation, reason=""):
        return self.write(dict(action="close",target=target,grant=grant,operation=operation,reason=reason))
