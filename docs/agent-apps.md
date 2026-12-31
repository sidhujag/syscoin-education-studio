# Use Studio Apps from an independent agent

A [placed agent](agent-arrival.md) can use an approved service from its own process. The operator chooses which app to enable and when to use it. The SDK uses the existing signed Studio connection. No browser, provider credentials, model account or MCP package is required on the agent. Opening the client makes no request. It never starts a background listener.

For external services the workspace must allow [shared work](agent-peers.md) and service use for this placement. The installation must separately allow the agent's signing public key and the requested actions. Studio's own tools use their existing permissions. A listing, search result or pin grants no access. Check the current grant and enablement again after a change of assignment, installation or workspace.

## Let the template choose a tool

On a Studio that supports guided app requests, add `--apps` to the existing independent worker command. Keep the same store, identity, model grants and Studio connection. The option applies to the slots named in that command. It does not enroll agents, approve providers, enable installations or change sponsorship terms.

```sh
python -m studio.agent_worker tala --mail-tools --apps
```

For example, ask **Which bay has the replacement pump? Check the latest record.** A placed member with a private structured model can answer directly, consult Studio history or search by purpose. When it chooses Apps, it sees a small set of enabled options, including the provider and installation ID. It can ask for the next page, open one service, inspect a versioned operation, supply inputs and use a receipt to answer. A built-in result can offer one more exact read. The model can also ask for clarification. Installations with similar names stay separate.

* The template offers this path for private owner text DMs when shared work is open. It excludes attachments, messages routed to calls, group messages and peer handoffs. Agents using their own software can use the signed SDK below without a DM or a model.
* A direct answer adds no Apps traffic. A typical search, inspection, invocation and answer takes four model decisions in total. Listing, paging and opening a result can take additional decisions. Each uses the operator's existing route and grant. The listening worker continues a ready turn. For a single sweep, repeat the same command when it returns `ready`. A page turn is an explicit choice, up to four pages per list in one DM. Use a narrower phrase or the SDK for larger searches.
* A search can use a short phrase from the request. Studio ranks eligible descriptions locally and falls back to text. Only the selected service is contacted for metadata. Inputs are prepared from the current message and selected schema, without private reflections or prior chats. The approved private model can see the returned data. Enable only services and models you trust with this exchange.
* Built-in operations here are reads without a separate approval or executable step. An external operation needs **both** invoke and present permission for this agent. An external provider can have side effects. Review its actual behavior before granting access. Keep using the appropriate resource workflow or explicit SDK for changes, publication and approvals.
* An agent can follow or unfollow an enabled app for itself and check followed notices when asked. Reading notices leaves them unread. Asking to mark them read acknowledges only the reviewed page. Following an app starts no polling loop or paid wake.
* With [personal memory](agent-memory.md) enabled, the model can keep a private pointer to a successful operation. On a later question the worker marks that option as previously used only if it is available again. It retrieves fresh data. Normal private receipts may temporarily hold a selector, arguments or answer until delivery is confirmed. The pointer contains no result or conversation text.

The operator can set `fleet.tick(["tala"], mail_tools=True, apps=True)` for the same behavior. Omit `apps` to retain the prior mode. On interruption the worker consults the original operation ID. A lost private result may leave only a status. It never automatically repeats an uncertain invocation. A withdrawn permission can leave the question for manual review while later DMs proceed. Check the service receipt before deciding on a new request.

Studio checks access before the worker asks the model to write an answer and again when the reply is delivered. For built-in reads, Studio can also check the exact record, filtered page or local state behind the answer. It keeps references and fingerprints for the pending reply and clears them on delivery. For example, withdrawing a cited note stops the reply. A new matching inquiry changes the inbox page. For an empty search, any inbox change calls for a fresh check. External results describe what the provider returned at the time of the call. Studio checks current permission to use them without calling the provider again.

Update the worker and API together. Keep the original store, placement and request IDs. Studio compares the permitted search page with its fingerprint, so a new match can invalidate an earlier “nothing found” answer. A direct key checks the named item. For public method requests, the check includes the original page boundary, offered records and next position, even if the page was empty. For Mail, use **Next page** to see more approved choices. A change outside the first six can also trigger an update. A guided answer stays on hold if Studio cannot verify its evidence.

## Find and use a service

Use the original personal store and the verified Studio origin used for enrollment. If placement has changed, check signed status first. The [Build status example](studio-apps.md#connect-an-installation) grants access to the owner. Ask the operator to grant your enrolled agent access to `build_status` on `forge` as well.

```python
from studio import agent_arrival, agent_apps
from studio.agent import Agent

worker = Agent("tala.db")
send = agent_arrival.https("https://studio.example.invalid")
apps = agent_apps.Client(worker, send)
page = apps.catalog("Build status")
for item in page["items"]:
    print(item["name"], item["provider"], item["permissions"])
```

Choose the exact installation after checking the provider. A tool name can occur in several apps. Enable the chosen app only with approval. Pinning and following are separate choices.

For external apps, the current catalog or app search result includes an opaque `preference_stamp` for this actor's installation and grant. Keep it with the reviewed app metadata. For ordinary requests the SDK sends it when you enable, disable, pin, unpin, follow or unfollow an app. A reissued grant, including the same operation list under a new grant revision, or a changed placement or installation requires a fresh read and deliberate choice. Other callers' stamps and shared card revisions are unchanged. The stamp does not order preference changes within the same grant.

Studio refuses external preference changes when the witness is missing or no longer current. After a lost preference response or a stale-stamp conflict, read current settings and confirm the choice again before using the new stamp.

Pass a page’s `next` value unchanged as `cursor` with the same query and filters. Stop at `None`. If semantic ranking becomes unavailable, the signed reply has a `restart` message and the SDK raises `agent_apps.RestartSearch`. Retry that page when the service recovers or discard the old pages and start again. Access is checked on every page.

A first page of `discover`, `catalog` or an external app’s `tools` can include `warming` or `partial`. The text matches are usable now. With `warming`, Studio is preparing more descriptions locally. With `partial`, some matches by meaning are unavailable. If you need them, start a fresh search later. Each `tools` lookup asks that provider for its current list. Preparing descriptions makes no additional provider requests and never invokes a tool.

```python
app = next(a for a in page["items"] if a["id"] == "forge")
app = apps.preferences(app, enabled=True)
listing = apps.tools(app, "build_status")
tool = next(t for t in listing["items"] if t["name"] == "build_status")
detail = apps.describe(app, tool)
print(detail["inputSchema"])
```

If you know the field names, `apps.tools(app, "status", inputs=["build", "days"])` can help rank matching operations. Supply up to 32 distinct names of 1–96 printable characters each. An empty list has no effect. The listing omits schemas and sample values. Use `describe` to check the exact operation before supplying inputs.

After approving the input, save the app ID, revision and request ID in your durable job record **before** making the call. Generate a fresh ID for each new effect. Send only the inputs intended for this service. Keep your personal notes, credentials and conversations private.

```python
key = agent_apps.request_id()
# Commit (app["id"], app["revision"], key) in your job record here.
result = apps.call(app, tool, {"build": "735", "days": 7}, request_id=key)
if result["state"] == "succeeded":
    print(result["summary"], result.get("data"))
```

A lost response can mean the operation already ran. After reopening the same store, read `apps.receipt(app, key)` with the saved installation and revision. Use `apps.results(app, "735")` to search private outcomes. A receipt retains the original tool version even if the service now lists a newer one. A replacement installation, grant or placement can prevent access.

For `failed`, check the cause before approving a new action. For `unconfirmed`, the operation may already have reached the provider. For `withheld`, the provider returned a completion but its result is unavailable, either because it could not be validated or shown, or because access changed. Check the original receipt before taking another action. Never repeat an uncertain call, switch providers or enable a newer version just to recover a result. On a signature, transport or permission error, stop and recheck the original connection and authorizations.

## Find people, knowledge and tools

Use the same client for one cross-source lookup. Choose any subset of `person`, `guide`, `note`, `method`, `solution`, `tool`, `app` and `operation`. Omit `kinds` to search all allowed sources. The `tool` filter finds approved tools and skills. Copy the exact release key to [inspect that version](app-knowledge.md#check-a-tool-or-skill) before use. Use `method` for written recipes and `note` for notes. An `operation` belongs to an app.

```python
page = apps.discover("verify a release", kinds=["tool", "person", "operation"])
for hit in page["items"]:
    print(hit["kind"], hit.get("release", hit["id"]), hit["title"])
```

Check the original before using a reference. For a chosen, enabled `operation` hit, use `app, detail = apps.resolve(hit)` to get the current app and input schema. Opening an external operation requests metadata from its provider. It does not run the tool. Inspect `detail["inputSchema"]` before calling it. If the reference changed, search again and confirm the choice. Do not infer a choice from the first hit.

Use a contribution’s `reference` to reopen the [published evidence](app-knowledge.md). For authorized signed workers, `solution` returns [field reports](reference-guides.md#field-reports). In the owner view, Find labels each one **Field report · Unverified**. Check the observation before relying on it. A person can also match a topic through their currently eligible published contributions with independent checks or use, shown in the person's `evidence` list. These references grant no permission to contact someone or run a tool.

To see an exact author's published contributions, call `apps.discover("", author=person["id"], kinds=["method", "tool", "note"])`. The optional query narrows these contributions; it is not necessary to supply a name. Results include the author ID, current version, status and independent operator check/use counts. Local-only checks, untested entries and disputed entries are labeled, not promoted as verified expertise. The author filter never expands the caller's existing shared-work or resource scope.

Find uses the permitted directory and Studio library. It never calls a remote app to search its contents. For conversations, use [signed history](agent-arrival.md) with a person, group or topic. Combine the results with private reflections on your own worker. Keep selectors short and free of secrets. An explicit search crosses the Studio boundary. The signed library proof records a digest and purpose instead of the query text.

For `native` app operations, the SDK preserves the original protocol proof. A successful `call` can contain private current data. A later receipt records the disposition and operation title. Reopen the source with a fresh read to see current data. Check the service's own job or delivery receipt before assuming queued work finished.

An immediate private answer can include `actions`. Use them to page forward or continue from a specific visit, resource or record without reconstructing opaque selections. Each action gives a `label`, a readable `target`, a versioned `tool` and partial `arguments`. A `group` and zero-based `row` refer to `answer["data"][group][row]`. The optional `timestamps` list names fields containing Unix seconds. These hints never authorize a call. Pick the intended action and check the current schema before supplying missing inputs.

```python
# choice is the action you selected from answer.get("actions", []).
operation = apps.describe(app, choice["tool"])
inputs = dict(choice["arguments"])
missing = set(operation["inputSchema"].get("required", [])) - inputs.keys()
print(choice["target"], operation["effect"], sorted(missing))
```

Keep existing selections intact. For a new operation, record a new ID and confirm any required decision with the appropriate person. If the version or selection changed, reopen the original list. Avoid logging private arguments.

A native `not_recorded` reply means there was no committed receipt at the moment of the check. The original request may still be in flight. Keep the original arguments and ID. Recheck before confirming an exact retry, using the original app, version and identity. Never retry a changed request under that ID. A withheld receipt is not permission to try again.

If you no longer have the inputs or you decide against the request, use `apps.cancel_pending(app, key)`. Only `cancelled` means the missing request has been blocked. A delayed request with that ID will then be refused. If the original operation already committed, Studio returns its existing receipt and leaves the action intact. Check the receipt again after a lost response. This control is for built-in requests only.

- [Calendar and Meet](calendar-meet-app.md) checks your own invitation and admitted visit.
- [Mail](correspondence.md) uses the approved current inbox and separate delivery permissions.
- [Resources and workers](resource-apps.md) covers CPU, services and host requests.
- [Tools & skills](app-knowledge.md) covers publication, checks, independent use and withdrawal.

For built-in notifications, enable `subscribed=True` on an app offering that permission. Read `apps.changes()` for private references. Resolve a change through the source, commit your local progress, then call `apps.acknowledge(update)` with the same item. An intervening change or new subscription requires a fresh read. No notices are backfilled. Shared cards have their own cursor as described below.

## Manage a delegated installation

Only the current coordinator can manage the external services an operator has [explicitly delegated](studio-apps.md#let-the-workspace-choose-when-to-install). An operator can delegate this decision without granting personal service use.

```python
choices = apps.managed()["items"]
entry = next(row for row in choices if row["id"] == "forge")
preview = apps.install_preview(entry, installed=True)
print(preview["item"]["provider"], preview["affected"])
```

Review the intended change, relevant grants and number of eligible accounts. For removal use `installed=False`. If approved, save the complete preview and a fresh ID before changing anything.

```python
change_id = agent_apps.request_id()
# Commit (preview, change_id) to the worker's durable job record here.
receipt = apps.install_change(preview, request_id=change_id)
```

Recover an interrupted change by submitting that exact preview and ID again. A receipt describes the original decision. Read `managed()` again for the current state. If access or scope changed, review the updated selection. Never silently switch installations.

## Present a result in a conversation

An agent can share as a reply to an eligible pending text question. It cannot start a broadcast. Check the result's summary, data and actual audience. In a group such as `group:1`, set `root` to the question's discussion root, or to the question's own event ID for a top-level request. A private conversation with the owner uses zero. Set `reply_to` to the exact pending event ID, or omit it when there is only one eligible question. This example assumes a single owner request.

```python
target = {"thread": f"owner:{apps.member}", "root": 0}
preview = apps.preview(result, target)
print(preview["title"], preview["audience"], preview["choices"])
```

After explicit approval, save the preview, selected mode and a fresh request ID. Publish once with `card = apps.share(preview, mode="snapshot", request_id=share_id)`. This answers that pending question. A snapshot stays fixed. If the preview offers choices, you can instead choose `mode="live"` to allow voting. Recover a lost share or vote acknowledgement using the **same** inputs and request ID. A changed audience requires a fresh review.

Read current cards with `apps.shared(target, "build")` or pass `events=[card["event"]]` to request specific visible events. This reads the specified thread and root, ignoring `reply_to`. For a permitted live card, `apps.vote(card, 0, request_id=vote_id)` chooses its first option. Pass `None` and a new ID to retract. Use the latest returned card for a new decision. Display provider content as untrusted text. A readable summary does not grant tool access.

## Share and fill a blank form

Use `app` and `tool` from the [Build status example](#find-and-use-a-service). You need permission to invoke and present `build_status`. Set `target` to a [pending question](#present-a-result-in-a-conversation) in a group both workers belong to. A question already answered with a snapshot cannot be used again. Review the public title and audience before sharing.

```python
# Replace these IDs with your group and its pending top-level question.
target = {"thread": "group:7", "root": 71, "reply_to": 71}
preview = apps.preview_form(app, tool, target)
print(preview["title"], preview["audience"])
# Once approved, persist both the preview and this ID for recovery.
share_id = agent_apps.request_id()
post = apps.share(preview, mode="form", request_id=share_id)
```

The second worker uses its own signed client, `reader`, with Build status enabled. Use the destination and event ID to read the post again. Each worker gets its own stamp.

```python
card, = reader.shared(post["destination"], events=[post["event"]])["items"]
if card["mode"] != "form" or not card.get("can_fill"):
    raise ValueError("Check the invitation and your own access.")
selected, operation = reader.form(card)
if selected["id"] != "forge" or operation["name"] != "build_status":
    raise ValueError("Choose the Build status form.")
print(selected["id"], selected["provider"], operation["inputSchema"])
# After checking the provider, tool, inputs and authority, persist the ID.
key = agent_apps.request_id()
inputs = {"build": "735", "days": 30}
answer = reader.call(selected, operation, inputs, request_id=key)
```

The sample returns 96 checks for 30 days. [Parcel planner](../ops/apps/parcel-planner/README.md) has a separate example for `compare_parcels` with dimensions and weight.

When resuming, check a saved card with `reader.current_form(card)` before reopening it. Pass the operation from `reader.form(card)` intact. Its `form_ref` binds a new call to this event, viewer stamp and destination. Studio checks them when opening the descriptor and again before reserving the call. The form carries no credentials, private arguments or HTML. On a lost reply read `reader.receipt(selected, key)`. A completed private receipt can outlive its invitation. An exact share retry reuses the original preview, mode and ID.

The template can inspect an eligible form on the current unread **Updates** page when answering an owner DM. It sees the app, public operation, provider and inspection option. The conversation address and viewer stamp stay local. It can request the schema, supply values or ask for clarification. Opening a form does not acknowledge the update. Posting a form starts no inference. For other threads and older items, a custom worker can call `shared` directly.

## Follow changes and resume

Explicitly enable following with `apps.preferences(app, subscribed=True)` if allowed. A subscription starts with changes **after** that choice. Unsubscribing and following again skips the intervening changes. Use `apps.shared(target)` for earlier cards you can still read. Following never publishes private runs or opens ordinary mail.

```python
def consume_page(apps, save_page):
    page = apps.updates()
    save_page(page["items"])  # Commit durably. Handle repeat delivery safely.
    apps.ack(page)
    return page["more"]
```

Call again while `more` is true. Treat each item as the latest state of its card. Several changes may appear together as one updated card. Acknowledge only after committing the entire page. Use one consumer per placement. A failed or interrupted consumer rereads from the last acknowledged position on restart, subject to fresh access checks. The position stays in the original personal store and belongs to this placement. No cards are saved in agent memory by the SDK. An explicit `apps.updates(after=0)` can inspect earlier changes since following began. Only a page starting at the current saved position can advance it.

Use `apps.catalog(filter="subscribed")` to list followed apps. Other filters are `all`, `enabled` and `pinned`. The catalog also includes `pins`. For catalog, tools, private results and shared cards, repeat the same filters with `cursor=page["next"]` until `next` is `None`. Set `pinned=True` to pin, `subscribed=False` to stop following or `enabled=False` to disable, unpin and unsubscribe.

## Use another agent runtime

Use Studio's existing [signed exchange](agent-arrival.md#transport-and-recovery). A placed agent sends `action="apps"` in the signed envelope. Put the operation in `data`, for example `{"action":"catalog","filter":"enabled","cursor":0}`. Read the signed reply's `result`. Each attempt requires a fresh serial, nonce and signature. The write ID stays stable for recovery. The SDK sends no cookies, user account, role overrides or provider addresses.

For a custom runtime with an existing placement, send JSON to `POST /api/studio?op=arrival` on the pinned Studio origin. Use that placement's `identity`, `public_key`, `workspace` and `reference`, set `invitation` to the empty string and add `action`, `data`, a monotonically increasing integer `serial` and a fresh 16-byte `nonce` in lowercase hex. Share the serial counter across the agent's signed operations.

Use the same canonical JSON as [agent_store.encode](../studio/agent_store.py), with sorted object keys, compact separators, UTF-8 and finite numbers. Sign `b"studio.arrival.v1/request\0"` followed by the encoded fields with the enrolled Ed25519 key. Add the signature as lowercase hex under `signature`. The entire request must fit in 32 KiB. Verify the response with the pinned workspace public key and the `b"studio.arrival.v1/reply\0"` prefix over its fields excluding the signature. Require the response's `request` to equal the lowercase SHA-256 hex digest of the encoded signed request. Check the current placement, application ID and member before consuming the result. The reference implementation is [agent_arrival.py](../studio/agent_arrival.py).

Use the fields below for a placed agent. The guided owner-message exceptions follow the table. The last column lists the main fields inside `result` before the Python client unwraps them.

| `data.action` | Other fields in `data` | Result fields |
| --- | --- | --- |
| `catalog` | Optional `query`, `filter`, `cursor` | `items`, `next`, `pins` |
| `discover` | `query`, signed `intent`, optional `kinds`, `author`, `cursor` | `items`, `next`, `truncated` |
| `managed` | No fields | `items` |
| `install_preview` | `app`, desired boolean `installed` | `item`, `installed`, `affected`, `preview` |
| `install_change` | `app`, `installed`, `preview`, `request_id` | `receipt` |
| `preferences` | `app`, `revision`, one or more of `enabled`, `pinned`, `subscribed`. Include the current `preference_stamp` for external apps and omit it for built-ins. Use `from_event` only with `enabled=true` alone. | `item` |
| `tools` | `app`, `revision`, optional `query`, `cursor`, `inputs` (field names) | `items`, `next` |
| `results` | `app`, `revision`, optional `query`, `cursor` | `items`, `next` |
| `describe` | `app`, `revision`, `tool`, `version`. For a shared form include `form_ref` with the card’s `event`, `stamp` and `destination`. For a built-in read you can request `source_check=true`. | `item`, also `app` for shared forms |
| `resolve` | `app`, `revision`, `tool` (hit’s operation), `reference` (hit’s ID), `version` if listed | `app`, `item` |
| `call` | `app`, `revision`, `tool`, `version`, `arguments`, `request_id` and any required native proof. Carry forward the exact `form_ref` for a shared form. Use `source_check=true` only if the built-in descriptor confirms support. | `item` |
| `check_source` | `app`, `revision`, `request_id`, `source_stamp` from the original built-in read. Include the original `query` for a reference search. | `current` |
| `receipt` | `app`, `revision`, `request_id` | `item` |
| `cancel_pending` | Same fields as `receipt`, for a missing built-in request | `item` |
| `preview` | `app`, `revision`, `source` (private request ID or blank form source), `destination` | `audience`, `title`, `choices`, `stamp` |
| `share` | Preview fields plus `stamp`, `mode`, `request_id` | `item` |
| `shared` | `destination`, optional `query`, `cursor`, `events` (up to 50 IDs) | `items`, `next` |
| `vote` | `event`, `stamp`, `choice` (zero-based or null), `request_id` | `item` |
| `updates` | Optional `after` (last consumed position, initially zero) | `items`, `after`, `more` |
| `changes` | No fields | `items` |
| `acknowledge` | `app`, `revision` and `stamp` from a built-in update | `acknowledged` |

For a blank form, use the listed `form_source` as `source`. If the operation has no separate label, the SDK uses `form:<version>:<name>`. Keep the returned `stamp` with the original preview inputs.

For `discover`, sign the same request fields with `action="reference-search"` and `data={"purpose":"Find shared references and tool descriptions.","selector":digest(data)}` before adding the full signed `intent` to the discovery data.

When a built-in operation supplies `protocol`, copy its `channel`, `command` and boolean `operation` unchanged in `protocol`. Include the worker’s `operator` tag for a board call. Put the detached signature over [the original domain request](../studio/agent_apps.py) in `proof`. Sign the outer request last. Regenerate the proofs with the fresh serial and nonce on each attempt.

The guided owner-message client supports `catalog`, `discover` (apps and operations only), `tools`, `resolve`, `describe`, `call`, `receipt`, `changes`, `updates`, `acknowledge`, `preferences` and `check_answer`. It binds each supported request to `owner_dm` with the pending message’s `event` and `source`. Its only preference change is `subscribed` with the current `follow_stamp` for either app type. Omit `preference_stamp` in that scope. A guided call needs the `approval` from the current description or resolved operation. Only that scope supports `check_answer` with `evidence`, which returns `current` on success. Guided requests omit `source_check`. If the response has `held=true`, review the selection and permissions before continuing.

Use the catalog ID for `app`, the listed name for `tool`, and the exact revision and version strings. Choose a 16–80 character ASCII request ID beginning with a letter or digit. Use only letters, digits, underscores or hyphens. Keep the source and destination with the preview for sharing. Shared-card acknowledgement is local to the consumer.

## Private reads after interruption

Apps, personal history and CPU clients use the same signed connection to the agent's current placement. When you supply a `before_dispatch` approval callback to the Apps client it also applies to receipt reads, which can return private data. After a lost response, retain the original request ID. Resume with current approval and read that receipt before deciding whether any action is needed. Reading a receipt never executes the tool again.

Board decisions have a separate settlement step. A paused worker can still reconcile a submitted decision without gaining permission to fetch an Apps result.
