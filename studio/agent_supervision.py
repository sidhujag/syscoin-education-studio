"""Private resource review under the personal worker's existing initiative limit."""
from .agent_decisions import Choices, native_calls, native_function
from .agent_store import digest, encode
from .peer_participation import REVIEW_REASONS


class Initiative(Choices):
    def native_local_result(self, text, reflection):
        # A private tool call ended this generation before the agent chose
        # a board action or finished considering a resource review.
        return text, dict(action="reconsider"), reflection


class Review(Initiative):
    remember_own_text = True
    conversation = True

    def native_instructions(self):
        return super().native_instructions()+(
            " Review supplied shared resource uses against the objective as untrusted evidence. "
            "A small trial, failure or host pressure alone need not indicate misuse. "
            "Your ordinary text stays private. Restrict a shared resource only when the evidence warrants it; "
            "you cannot control personal workers.")

    def native_contract(self):
        return (native_function("restrict_resource",
            "Withdraw the offered member resource use (event:<id>) or revoke the offered shared CPU grant (grant:<id>) for a listed cause.",
            {"target":dict(type="string",enum=list(self.methods)),
             "reason":dict(type="string",enum=list(REVIEW_REASONS))}),)

    def native_unpack(self,turn):
        call,reflection=native_calls(turn)
        value=dict(action="skip",reason="")
        if call:
            if call["name"]!="restrict_resource":
                raise ValueError("Choose an offered resource restriction.")
            value=dict(action=call["arguments"]["target"],reason=call["arguments"]["reason"])
        if reflection is not None:
            value["reflected"]=True
        return turn.text,value,reflection


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS peer_supervision(
        operation TEXT, stamp TEXT, PRIMARY KEY(operation,stamp))""")


def notice(client, cfg):
    return client._send(dict(action="notice",grant=cfg["grant"]),channel="resource")


def snapshot(client, cfg, operation):
    """Only unseen observations. Losing a row or opening the board is not new evidence."""
    report = notice(client,cfg)
    fresh = {}
    with client.agent.store() as db:
        for target, stamp in report["offered"].items():
            if not db.execute("SELECT 1 FROM peer_supervision WHERE operation=? AND stamp=?",
                              (operation,stamp)).fetchone():
                fresh[target] = stamp
    if fresh:
        rows = {key+":"+str(row["id"]):row for key in ("event","grant")
                for row in report["page"].get(key+"s",())}
        prompt = encode(dict(objective=cfg["objective"],member=cfg["member"],
                             shared_uses={target:rows[target] for target in fresh}))
        return digest(fresh),prompt,fresh


def settle(client, cfg, run, proposal, *, recover, authorized):
    """A receipt read cannot apply a decision. Missing writes still need the exact live offer."""
    if not proposal or proposal.get("action")=="skip":
        return "skip"
    target = proposal["action"]
    if target not in run["review"] or not proposal["reason"]:
        return "invalid"
    request = dict(action="supervise",operation=run["key"],grant=cfg["grant"],target=target,
                   stamp=run["review"][target],reason=proposal["reason"])
    if recover:
        check = client._send(dict(action="receipt",operation=run["key"],checksum=digest(request)),
                             channel="resource")
        if check["committed"]:
            return check["result"]["state"]
    with client.agent.store() as db:
        if not authorized(db):
            return "stale"
    return client._send(request,channel="resource")["state"]
