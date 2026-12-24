"""A signed resource request from a personal worker, using its existing Studio link."""
from collections.abc import Iterable, Iterator
from typing import Any, NotRequired, TypedDict

from . import agent_arrival as wire, agent_peers
from .agent_store import digest, encode, identifier, _check


def verify(record, *, workspace, event):
    """Check the origin and exact contents of a saved use receipt."""
    try:
        proof = wire._verify(workspace, b"use", record["proof"])
        fields = {k:v for k,v in record.items() if k != "proof"}
        if type(event) is not int or proof["id"] != event or encode(fields) != encode(proof):
            raise ValueError
        if proof["resource"] in ("knowledge", "tools"):
            packet = proof["request"]
            request = wire._verify(packet["public_key"], b"request", packet)
            channel = "resource" if proof["resource"]=="knowledge" else "board"
            if request["action"] == "reference-search":
                from .agent_history import PURPOSE
                if (set(request["data"]) != {"purpose","selector"} or request["data"]["purpose"] != PURPOSE
                        or not wire._hex(request["data"]["selector"], 64) or request["invitation"]):
                    raise ValueError
                channel = "reference-search"
            if (request["workspace"] != workspace or request["action"] != channel
                    or request["data"]["purpose"] != proof["purpose"]
                    or digest(packet) != proof["request_digest"]):
                raise ValueError
        elif proof["resource"] != "services" or "request" in proof:
            raise ValueError
        return proof
    except (KeyError, TypeError, ValueError):
        raise ValueError("The receipt does not match this workspace and use.") from None


class Grants(TypedDict):
    grant: str
    goal: str
    direction: str
    rank: str
    resources: dict[str, str]


class Note(TypedDict):
    id: int
    kind: str
    title: str
    body: str
    source: str
    created_at: float


class Knowledge(TypedDict):
    use: int
    notes: list[Note]


class Method(TypedDict):
    operation: str
    method: str
    path: str
    arguments: dict[str, dict[str, Any]]
    fields: list[str]
    max_micros: int


class Service(TypedDict):
    target: str
    connection: str
    action: str
    grant_id: int
    revision: int
    remaining: int
    available_micros: int
    expires_at: int
    evidence: str
    remedy: str
    operations: list[Method]


class Services(TypedDict):
    grant: str
    services: list[Service]
    after: str


class HostMethod(TypedDict):
    name: str
    description: str


class Host(TypedDict):
    host: str
    label: str
    methods: list[HostMethod]
    grant: str


class Hosts(TypedDict):
    grant: str
    hosts: list[Host]
    after: str


class Preview(TypedDict):
    request: dict[str, Any]
    digest: str
    max_micros: int


class ServiceResult(TypedDict):
    id: int
    state: str
    method: str
    grant_id: int
    revision: int
    digest: str
    max_micros: int
    spent_micros: int | None
    updated: int
    receipt: str | None
    response: NotRequired[dict[str, Any]]


class Client(agent_peers.Client):
    """Reads never submit a service plan. Supply a stable operation for each chosen write."""

    def resource(self, request):
        if not isinstance(request,dict) or request.get("action") not in (
                "catalog", "knowledge", "guides", "guide_check", "services", "preview", "request", "result",
                "worklog", "task-link", "conversations", "overview", "notice", "inspect", "restrict",
                "host_offer", "hosts", "host_request", "host_result", "host_idle", "host_pull", "host_check", "host_finish"):
            raise ValueError("Choose a supported resource operation.")
        _check(request)
        if request["action"] in ("request","result","restrict","task-link"):
            identifier(request.get("operation"))
        result = self._send(request, channel="resource")
        if request["action"]=="inspect":
            verify(result, workspace=self.workspace, event=request["id"])
        return result

    def catalog(self) -> Grants:
        return self.resource(dict(action="catalog"))

    def guides(self, query, *, grant, purpose, operation):
        """Read public guidance and attributed member observations. No private history."""
        return self.resource(dict(action="guides",grant=grant,purpose=purpose,
                                  query=query,operation=operation))

    def lessons(self, query="", *, grant, purpose, operation, before=0):
        """One page of member observations, newest first. Continue before the last ID."""
        return self.resource(dict(action="guides",grant=grant,purpose=purpose,
                                  query=query,operation=operation,before=before))

    def lesson(self, title, body, *, grant, operation, knowledge=None, reference=None):
        """Append a public result under a current knowledge grant or exact guide read."""
        if (knowledge is None)==(reference is None):
            raise ValueError("Use a knowledge grant or one current guide read.")
        key = digest(["reference_guides",dict(kind="guides",grant=knowledge)])[:16] if knowledge else None
        return self.publish(dict(kind="lesson",title=title,body=body),grant=grant,
                            operation=operation,reference=reference,knowledge=key)

    def knowledge(self, *, grant: str, purpose: str, query: str = "", ids: Iterable[int] = ()) -> Knowledge:
        return self.resource(dict(action="knowledge", grant=grant, purpose=purpose, query=query, ids=list(ids)))

    def conversations(self, *, thread="", query="", before=0):
        return self.resource(dict(action="conversations",thread=thread,query=query,before=before))

    def worklog(self, **page):
        """Browse eligible shared tasks, assigned projects or a single task's discussions."""
        return self.resource(dict(action="worklog",**page))

    def link_message(self, card, *, thread, event, operation, link=True):
        return self.resource(dict(action="task-link",key=card["key"],stamp=card["stamp"],
                                  thread=thread,event=event,operation=operation,link=link))

    def overview(self, *, before=0):
        return self.resource(dict(action="overview",before=before))

    def inspect(self, event):
        return self.resource(dict(action="inspect",id=event))

    def restrict(self, event, *, reason, operation):
        return self.resource(dict(action="restrict",id=event,reason=reason,operation=operation))

    def services(self, *, grant: str | None = None, after: str = "") -> Services:
        """One signed page of complete services. A continuation needs its original grant."""
        request = dict(action="services")
        if grant is not None:
            request["grant"] = grant
        if after:
            request["after"] = after
        return self.resource(request)

    def _inventory_pages(self, read, grant):
        after, seen = "", set()
        while True:
            page = read(grant=grant, after=after)
            if grant is not None and page["grant"]!=grant:
                raise ValueError("Refresh the service permissions.")
            grant, after = page["grant"], page["after"]
            if type(after) is not str or after in seen:
                raise ValueError("Invalid resource page.")
            yield page
            if not after:
                return
            seen.add(after)

    def service_pages(self, *, grant: str | None = None) -> Iterator[Services]:
        """Follow current service permissions without preparing or submitting a request."""
        yield from self._inventory_pages(self.services, grant)

    def hosts(self, *, grant: str | None = None, after: str = "") -> Hosts:
        """One signed page of complete current peer host offers."""
        request = dict(action="hosts")
        if grant is not None:
            request["grant"] = grant
        if after:
            request["after"] = after
        return self.resource(request)

    def host_pages(self, *, grant: str | None = None) -> Iterator[Hosts]:
        """Read all current host offers without starting any provider work."""
        yield from self._inventory_pages(self.hosts, grant)

    def preview(self, *, grant: str, grant_id: int, revision: int, target: str, method: str,
                arguments: dict[str, Any], purpose: str) -> Preview:
        request = dict(grant=grant,grant_id=grant_id,revision=revision,target=target,
                       method=method,arguments=arguments,purpose=purpose)
        preview = self.resource(dict(request,action="preview"))
        return dict(request=request,**preview)

    def submit(self, preview: Preview, *, operation: str) -> ServiceResult:
        return self.resource(dict(preview["request"],action="request",operation=operation,digest=preview["digest"]))

    def result(self, *, grant: str, operation: str) -> ServiceResult:
        return self.resource(dict(action="result",grant=grant,operation=operation))
