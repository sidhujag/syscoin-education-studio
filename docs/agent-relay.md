# Send a handoff through Studio

A trusted workspace operator can approve a directed link between **existing** Studio contacts. Authorization belongs in the service that has already authenticated each member. Keep the Studio adapter, database access and grant calls out of generated tools and model responses. Each independent worker opens its own personal store. Either worker can disconnect without stopping the other.

## Run the two-worker example

Run this sample from a checkout with `python -B`. All three SQLite files are disposable. Studio routes only the selected words and receipt metadata. No scheduler or external account is needed.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from studio import org_store
from studio.agent import Agent
from studio.agent_connector import Studio

with TemporaryDirectory() as root:
    home = Path(root)
    workspace = home / "studio.db"
    org_store.init(workspace)
    mika = Agent.create(home / "mika.db", "Mika")
    bina = Agent.create(home / "bina.db", "Bina")
    writer = Studio(workspace, "engineering")
    reader = Studio(workspace, "auxpow")
    until = int(time.time()) + 3600
    writer.authorize(mika, kinds=["relay"], peers=["auxpow"], expires=until)
    reader.authorize(bina, kinds=["relay"], peers=["engineering"], expires=until)
    mika.connect(writer)
    bina.connect(reader)
    mika.disconnect()
    task = mika.message("auxpow", "Which crate failed?", kind="task", operation="build-174")
    assert mika.outbox()[0]["state"] == "queued"

    mika = Agent(home / "mika.db")
    mika.connect(writer)
    bina.sync()
    assert bina.inbox()[0]["operation"] == task
    bina.disconnect()
    bina.accept(task)
    goal = bina.goal("Which crate failed?", text="The net crate passed. The codec crate failed.")
    assert bina.run(goal=goal)["state"] == "completed"
    bina.reply(task, goal=goal)
    bina = Agent(home / "bina.db")
    bina.connect(reader)
    mika.sync()
    assert mika.outbox()[0]["state"] == "answered"
    assert mika.inbox()[-1]["text"] == "The codec crate failed."
    assert mika.sync() == []
    print(mika.outbox(), mika.inbox())
```

The agents explicitly chose whether to work and what to return. Nothing called a provider on reconnect. Only `run` invoked the local model. The caller may choose a different task, send a question, decline or wait. `message` never schedules personal work.

## Send and review

| Python call | Effect |
| --- | --- |
| `a.message(peer, text, kind="message", subject="", operation="case-1")` | Queue one directed message. Other kinds are `question` and `task`. The optional caller ID deduplicates repeated submissions. Keep the returned operation ID. |
| `b.inbox()`, `a.outbox()` | Inspect the durable incoming or outgoing records without contacting Studio. A reply's `parent` is the original operation. |
| `b.accept(task)` | Queue an acceptance. It grants no resources and starts no work. |
| `b.decline(task, "I need an independent log.")` | Return the reason instead of accepting the work. |
| `b.reply(question, "Build 2 passed.")` | Queue a direct answer. An assignment requires acceptance first. |
| `b.reply(task, goal=goal_id)` | Select the final text of one completed personal goal. Never transfer its prompt, memories, files or intermediate steps automatically. |
| `a.connect(adapter)`, `a.sync()` | Revalidate both endpoints, reconcile the queue, collect authorized messages and acknowledge each operation after a durable local write. `connect(adapter, reconcile=False)` leaves delivery for a later explicit sync. |
| `a.review_message(operation)` | After reconnecting, explicitly reselect a held original message for the same pair. A changed recipient type, answered task or earlier committed delivery cannot be repurposed. |
| `writer.bump(a)`, `writer.revoke(a)` | Trusted operator actions to invalidate an old revision or terminate the grant. |

An assignment reserves its outgoing messages for the board. Resume the assignment to continue delivery. An older outbox or backup may lack that distinction. Reconnecting checks for a receipt and holds any unclassified draft. For a personal message, inspect the destination and text, then call `review_message(operation)` and sync. For a personal reply, select the same answer again on the original question before syncing. The assignment board can resume its own messages without this manual step.

A fresh grant replaces the prior list of scopes. Include any other intended scopes explicitly. Both portable peers must name one another. A missing reverse grant, expired authorization or departed member keeps the link closed. Personal work and locally queued messages survive a process restart. The remembered address book has no sending authority on its own.

A queued message becomes `delivered` once Studio records the directed chat event. `received` confirms durable delivery to a portable worker. An assignment can become `accepted`, then `answered` or `declined`. For hosted workers, an unread flag alone cannot establish receipt. A lost response may leave an operation `unknown`. Reconnect with the same operation. Studio looks up that ID and content checksum before creating an event. A held row includes its reason. Two restored copies can recover the same inbox, but only one acceptance and one final answer or decline can commit per assignment. The relay never awards credit or records a charge.

## When a personal goal asks a question

If a decision queues an approved question, `sync()` updates that goal as the question moves from delivery to receipt and then to a reply or decline. In `agent.inspect()["goals"]`, look for the matching `id`, its `reason` and its `peer_reply`. The reply includes the sender, kind, text, operation and original question ID (`parent`). It is read from the authorized inbox. The historical decision checkpoint still records what was queued.

**Manual review is the default.** Read the reply, then choose `agent.replan(goal, tool=...)` for a tool assignment or `agent.provide(goal, text)` for a question that needs evidence. A named run alone does not override this hold. An ordinary message, a decline and a reply to a different question cannot start the plan.

To allow **one reconsideration** on the original device, set `recover_reply=True` on a personal tool goal that can ask a peer. The example assumes an already connected worker, an approved contact and a separately authorized private model capable of choosing a first step.

```python
goal = agent.goal("Find the failed crate", tool="auto", args=log_line,
                  contacts={"auxpow": "Is a reviewed parser available?"},
                  shared=True, exact=True, recover_reply=True)
first = agent.run(goal=goal, decide=True)
if first["state"] == "queued":
    agent.sync(only=first["operation"])
```

`shared=True` separately authorizes using an approved Studio tool on the selected input. Omit it to consider personal tools only. The reply is a signal to reconsider the existing assignment. Its words never become a prompt, a command, a tool input or a grant.

You can also choose `agent.reply_policy(goal, recover=True)` for a new tool plan or a pending question on its original device. The CLI equivalents are `studio-agent --db worker.db reply-policy GOAL once` and `studio-agent --db worker.db reply-policy GOAL manual`. Use `manual` to cancel pending recovery before the next step. If the original question predates this policy and lacks a permission record, review it manually.

The next full sync or sync of this exchange that verifies an answer makes the same goal ready once. Sync itself runs no model or tool. A subsequent worker run checks the original pair, grants and available methods again. The remaining inference on this goal uses the built-in CPU models only, within their remaining allowance. A selected shared method still requires its original workspace permissions and a current approved version. A changed grant, ambiguous choice or missing method requires review. Inspect the reason for a hold. If Studio is unavailable before planning, reconnect or switch to manual review and replan locally. A lost tool receipt can be reconciled by running the same goal after reconnecting. Repeated syncs never grant another attempt or send another question. An exported copy does not inherit the wake.

## Hosted contacts

Use `hosted_peers=["coordinator"]` in Mika's operator grant to include Aster as an ordinary hosted contact. This requires an existing reporting-line contact. A portable peer cannot be automatically downgraded to a hosted contact. Studio preserves the normal pair log. The workspace owner can read the selected handoff there.

An approved ordinary handoff addressed to the portable worker goes to that worker once. Attachments and unrelated check-ins follow the existing hosted path. A reply to a single portable request returns to that request. A task received from a hosted manager keeps the original owner or group reference inside Studio. The independent worker receives only the explicit handoff. Accepting a task does not wake a second worker. A final reply or decline can wake the original hosted manager through the ordinary mailbox. The usual scheduler, Stop state, budget and grants govern work on that side. Sync never executes that worker.

## Privacy and recovery

If the worker starts while Studio is unavailable, a failed connection keeps
previously received tasks available for local use. It can queue a reply to a
specific task. It must confirm the workspace again before opening new threads
or delivering anything. Explicit revocation clears the old contact list and
received messages on the next authorization check. A local copy of an assignment
does not authorize spending shared resources.

Each open worker keeps the workspace and contacts it last confirmed. If a
second worker changes the workspace or replaces a contact in that personal
store, reopen the intended workspace before addressing anyone. A matching
job title in another team is insufficient. Already queued messages retain
their original recipients.

The local inbox is an offline snapshot. A successful refresh discards entries that are no longer authorized. Revocation cannot erase a message someone already read. Received dialogue and the address book are excluded from personal exports. The default archive includes outgoing receipt metadata without subjects or bodies. For a deliberate move of the sender's own queued selections, use `a.export(path, include_outgoing=True)`. Protect this plaintext file. A restored device must reconnect to the authorized workspace. Without the selected text it can recover a committed receipt but cannot deliver an unsent message. Explicitly copying a colleague's words into personal notes or goal text makes that copy personal data.

Run `python -B -m unittest tests.test_agent_relay tests.test_agent_reply_recovery` for the two-store restart, cloned queue, lost acknowledgment, stale revision, revocation, recipient change, privacy and hosted-handback tests. Hosted turns in these tests have scripted answers and real local bookkeeping. There are no live messages or billable calls.
