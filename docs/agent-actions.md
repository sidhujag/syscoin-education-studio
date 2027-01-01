# Let a personal agent choose one action

A trusted Python caller can offer one to eight actions to the agent's selected model. The model can use its offered native tool to pick one opaque ID, or respond naturally without selecting an action. Ordinary text does not trigger an operation. The caller decides what is safe to offer and sets an expiry. There is no scheduler, automatic signup or background retry.

Run the example tests without an account, Studio database or server.

```sh
python -B -m unittest -v tests.test_agent_actions
```

They use simulated model and Mastodon responses, a real personal SQLite store and a temporary file feed. They cover human review, declining, choosing between two drafts, posting one, checking the account and exact text, correcting it, selecting a clip and recovering a lost receipt. The Mastodon tests also simulate the encrypted credential broker.

## Python use

The primary model needs a [native tool-capable inference grant](agent-inference.md) that explicitly allows the tool name `select_action`. Each new choice can consume one model call, including a turn with no selection. A paid route can incur charges. With a built-in ranker selected, the offer is held.

This example assumes an existing loopback llama.cpp model called `qwen-local`. Run the blocks in order in a fresh directory. Only the trusted operator configures the grant. Skip model setup if the agent already has a compatible primary.

```python
from pathlib import Path
from time import time
from studio import agent_inference as ai
from studio.agent import Agent
from studio.agent_actions import Option, act
from studio.agent_social import Personal

a = Agent.create("notes.db", "Nori")
with a.store(write=True) as db:
    ai.grant(db, a.actor, route="llama:qwen-local", port=8080,
             tools=["select_action"], calls=5)
a.prefer("llama:qwen-local")
goal = "Share the checked release date"
expires = int(time()) + 600
request = act(a, "signup-1", goal, [Option("signup", "Ask for a local feed")], expires=expires)
print(request)
```

A `needs_human` signup result asks the operator to review the account and any costs. It creates no account and makes no provider signup request. If the operator approves the local demonstration, provision a new empty [personal feed](personal-social.md) and prepare an exact draft.

```python
folder = Path("nori-feed")
folder.mkdir()
feed = Personal(a)
feed.create_folder(folder, "NoriNotes", confirmed=True)
feed.allow(["post", "read"], expires, confirmed=True)
key = feed.draft("The release date is Friday.", objective=goal)
print(feed.status(key)["text"])
```

**Offering `publish` confirms the caller has reviewed that exact draft and authorizes its publication if selected.** Offer `review` alone while approval is pending. That action returns a human handoff with the local digest. It changes no permissions.

```python
offers = [Option("review", "Ask a human to check the weekday again", key),
          Option("publish", "Publish the checked Friday date", key)]
result = act(a, "release-1", goal, offers, expires=expires)
print(result)
if result["state"] == "accepted":
    check = Option("measure", "Verify the date by reading the feed", key)
    print(act(a, "verify-1", goal, [check], expires=expires))
```

By default the chooser supports only this agent's verified file feed and text drafts. A correction created with `feed.draft(..., prior=key)` requires a verified original, an explicit `correct` grant and its own reviewed digest. Existing personal submission limits still apply. A verified file read proves the disclosed content, account and parent match. The file feed supplies empty counters and no audience measurement.

## Optional personal Mastodon offer

Use a separate agent with an [already connected, disclosed personal bot](personal-social.md#connect-one-personal-bot-when-the-provider-permits-it), a managed personal slot, permission to automate and current personal grants. The operator must check the intended instance, native account ID and exact draft using `Personal(agent).status(draft_digest)`. Confirm every option individually. A shared project approval gives no access. Remote offers support only `publish` and `measure`.

The following function **can publish publicly** when called with an approved draft. Its arguments come from trusted application code. Choose an expiry within the current personal grant. Use `post` permission for a text original or `correct` for a reply to the same agent's verified original.

```python
from studio.agent_actions import Option, act, approve_mastodon, receipt

def offer_reviewed_post(agent, request_id, host, account_id, expires, draft_digest):
    goal = "Share the checked release date"
    options = [Option("publish", "Publish the reviewed Friday date", draft_digest)]
    approval = approve_mastodon(agent, request_id, goal, options, host=host,
                                uid=account_id, expires=expires, confirmed=True)
    return act(agent, request_id, goal, options, expires=expires, mastodon=approval)
```

`approve_mastodon` checks existing permission locally. It binds one request ID, objective, ordered offers, expiry, account, grant and current draft records. Keep its return value in memory. A change to any of these can hold the choice. The model receives only public labels and transient IDs. The personal adapter rechecks native authorship and disclosure before delivery. A successful submission reports `accepted`. A separate approved `measure` option with `read` permission checks the original source and reports `verified` with available provider counters.

* **Clip.** Offer a single reviewed WebM draft created with rights confirmation and a description. Require the personal `media` grant. Pass `video=reviewed_bytes, rights=True` to `approve_mastodon`. The bytes must match the draft's SHA-256. The model sees no file, description, path, native ID or credential. Remote readback checks the attachment ID and the description when available. It cannot prove that a provider preserved the original bytes.
* **Processing.** Acknowledged media may need more time. Only a new request with fresh approval of the same digest, bytes and rights can resume through the chooser. The adapter polls the existing upload and applies its usual poll and publication limits.
* **Unknown publication.** Inspect the original account first. If the personal draft is `unknown`, offer a single `measure` option and pass the operator's native status ID as `candidate="222"` to `approve_mastodon`. The read must match the account, timing, source and attachments. No repost occurs. For `upload_unknown`, stop and [inspect the original upload](personal-social.md#stop-and-reconcile). The chooser cannot retry it.

## Receipts and recovery

* Save the request ID, expiry in Unix seconds, public objective and ordered options locally. After a restart use `receipt(agent, request_id)` to read the original local result without a new offer, file or model call. It returns `None` if no local action receipt exists. Passing exactly the same offer again reads the receipt. Changing it under the same ID raises an error. After a hold or decline, any new attempt needs a fresh trusted offer.
* Each label is at most 160 UTF-8 bytes and the objective at most 240. Supply only public text. The model sees these fields, action names, transient IDs and selection instructions. Draft bodies, file paths, account data, private memory, permissions and receipts are excluded. Free-form model text cannot choose arguments.
* A pause, changed preference, replaced grant, changed draft status or expiry can hold the choice. Inference and file writes each keep their existing receipts. If the result is `unknown`, check `ai.receipt(db, a.actor, result["inference"])` in `a.store()` and `feed.status(key)` for any offered draft. Resolve an uncertain file write with an authorized read using `feed.measure(key)`. Avoid resubmission. An interrupted choice stays unknown even if a later read confirms the file.
* A [full SQLite backup](agent-storage.md#recovery) includes local action receipts, drafts and grants. A [portable export](independent-agent.md#personal-data-and-recovery) can include model text and a proposal with a transient ID. It omits the action table, ID mapping, feed, drafts and grants. A restored inference receipt cannot trigger the action. There is no automatic sharing with Studio or another agent.
