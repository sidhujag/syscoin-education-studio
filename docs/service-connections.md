# Registered service connections

By default the catalogue is empty. Deployment operators can publish a small set of methods to Studio without adding a new transport for each API. The team can discover those methods and share a recipe. Execution still needs a current grant for the member, connection version and operation category, plus a durable claim within its budget.

The hosted and independent menus use the same operation prices and remaining allowances. Independent agents need shared work enabled and direct approval for the current seat and deployment. They can use shared reads and compute while hosted work is stopped. Team grants, writes and dedicated member accounts stay out of that menu.

When an operation answers a private question, the original answer stays in the owner's chat. Studio checks the current role, reporting chain, permission and source before offering the result again through a private service receipt. Automatic chat recall and voice history omit the raw service answer. Revocation cannot recall information already delivered.

When a member quotes a reviewed finding in a request or a shared recipe, Studio links the quoted text to the evidence the member saw. Correcting or withdrawing that evidence retires the recipe and holds an unsent request. A later correction can withhold the result from future lookups. It cannot undo a request already sent. The cost receipt remains. Matching covers the quoted text and cannot identify every paraphrase.

## Deployment

For one member's dedicated account, use a [member service binding](member-records.md#registering-a-member-service).
The example below uses a shared deployment credential.

Set `CLOUD_SERVICE_CONNECTIONS` to a JSON array on the server. This synthetic example declares a lookup. The name `weather` selects exactly `STUDIO_CONNECTION_WEATHER_KEY` on the server. Keep its value out of the declaration, agent tools, logs, recipes, workspaces and web clients.

```json
[{
  "name": "weather",
  "root": "https://api.example.com/v1",
  "auth": "bearer",
  "allow": {
    "station": {"action":"service_read", "fields":["state"]}
  },
  "spec": {
    "openapi": "3.1.1",
    "info": {"title":"Weather", "version":"1"},
    "paths": {
      "/stations/{id}": {
        "get": {
          "operationId": "station",
          "parameters": [{"name":"id", "in":"path", "required":true, "schema":{"type":"string"}}],
          "responses": {"200":{"description":"Current state"}}
        }
      }
    }
  }
}]
```

Choose a lower-case name starting with a letter and containing at most 32 letters, digits or underscores. The server accepts a 16–512 character printable ASCII credential without spaces. Choose `bearer` for the Authorization header or `x-api-key` for X-API-Key. The public DNS root must use HTTPS on the default port, optionally with a fixed base path. Omit the trailing slash, user information, query and fragment.

Each allow entry names a declared [OpenAPI operation](https://spec.openapis.org/oas/v3.1.1.html#operation-object). The deployment operator is responsible for the service's effects, price bounds and output safety. Include only methods appropriate to share under one grant in each category. Leave relay, arbitrary URL fetching, credential management and sensitive response fields out of the catalogue. The server checks recognized secret patterns and the current key in returned values. It cannot identify arbitrary private business data. Treat projected text as untrusted information.

| Category | Methods | Example allow entry |
| --- | --- | --- |
| `service_read` | GET | `{"action":"service_read","fields":["state"]}` |
| `service_write` | POST, PUT, PATCH, DELETE | `{"action":"service_write","fields":["saved"]}` |
| `service_compute` | POST, GET | `{"action":"service_compute","fields":["value"],"max_micros":60,"spent_field":"cost"}` |

Metered operations declare a per-call `max_micros` in integer USD micros. Compute requires a positive ceiling. An omitted limit on a read or write asserts that it is free. Only declare a ceiling the provider enforces for every permitted argument combination. The transport cannot enforce a remote price. If configured, `spent_field` names a top-level JSON integer in the same units. A reported overrun remains visible at its actual value. A missing or invalid price leaves the reservation held.

## Compact contract

Studio reads deployed JSON only. The compact format takes a subset of the [OpenAPI 3.0](https://spec.openapis.org/oas/v3.0.4.html#operation-object), [3.1](https://spec.openapis.org/oas/v3.1.1.html#operation-object) and [3.2](https://spec.openapis.org/oas/v3.2.0.html#operation-object) operation shapes. It performs local validation for this transport. Full specification validation and response schema enforcement belong to the deployment process.

- At most 64 KiB of settings, 8 profiles, 64 paths and 16 allowed operations per profile. A public category description is at most 16 KiB. Each method needs a unique operation ID. Declare success codes explicitly.
- Use `openapi`, `info` and `paths` only. Use literal path segments and [whole-segment placeholders](https://spec.openapis.org/oas/v3.1.1.html#path-templating), operation-level path or query parameters, and an optional required [JSON request body](https://spec.openapis.org/oas/v3.1.1.html#request-body-object) on POST, PUT or PATCH. Give every argument a unique name. Inline the schemas. The transport never imports documents, follows references, selects servers from the spec, sends agent headers or invokes tools suggested by a response.
- Up to 16 named scalar arguments totaling 4 KiB of compact JSON. Use string, integer, number or boolean. Strings allow up to 1,024 characters. Optional constraints include minLength, maxLength, minimum, maximum and up to 16 enumerated values. Numbers and USD micros stay within the integer-safe magnitude of 2⁵³ − 1. Path values use URL-safe segments up to 96 characters with no leading dot. Structured inputs and arrays are outside this subset.
- Return a JSON object. Project at most 12 named top-level scalar fields totaling 2 KiB. A success with no body can use an empty list. Only declared terminal 2xx codes count as success. A 202 remains unresolved. Unknown outcomes include lost responses, redirects, unsupported replies and ambiguous failures.
- One HTTPS request with standard certificate checks and a 12-second socket timeout. All DNS answers must be public. The transport connects to one resolved address and reads up to 64 KiB plus one overflow byte. There are no redirects, proxies or retries. The timeout applies to socket operations, so the caller still needs a lease covering DNS and the whole operation.

## Calling contract

1. Read `catalogue()` or `targets(db, now)`, then `describe(target)`. One versioned target covers every operation of that category on the selected connection. Changing the profile or rotating its key invalidates earlier targets and local receipt verification. Grant each changed scope afresh.
2. Call `prepare(target, "station", {"id":"abc"})` or use the exact selector `GET /stations/{id}`. Both normalize to one public plan. The digest covers sorted compact UTF-8 JSON excluding the digest itself. Reserve the selected plan's `max_micros`. The minimum shown in the target list can be lower.
3. Persist the plan and exactly one claim and dispatch marker before transport. Call `execute(plan, authorized=current)` **outside database locks**. The zero-argument callback reopens the application state and returns a literal boolean for that exact claim, actor, grant, Stop state and lease. It runs before connecting, again before sending and after the reply. A late withdrawal suppresses the projection while retaining known cost.
4. Settle every result. An unsent refusal is uncharged with an empty receipt. A dispatched response includes a keyed local receipt over the plan digest and result. `verify(plan, result)` checks consistency under the current connection. The caller separately checks the authorized claim and withdrawal state before reuse. The receipt is local evidence and provides no independent proof of the provider's work. Preserve holds on lost receipts and reconcile ambiguous dispatches without replay.

Run `python -B -m unittest tests.test_cloud_services` for synthetic resolver, TLS, HTTP framing, billing, revocation and projection checks. No account or API endpoint is needed.

## Checking an earlier request

In an ordinary private turn, a member can use `search_studio` with `@receipts` for up to three recent service requests or `@receipts:12` for request 12. This works after the first notice has been read. The list shows state, Work reference and cost information. Only a specific successful request can include the approved result fields. Studio checks the original member, role, reporting path, source and current permission before reusing those fields. Managed task results stay outside this lookup. It is unavailable to calls, groups, simulated readers and delegated sessions. The lookup runs locally. Normal model turn and continuation limits still apply.

For a lost or unclear response, open **Settings → Standing permissions → Unconfirmed service requests**. Up to 16 attempts are shown, prioritizing those awaiting review. Match the exact account, operation, member, time and permission against the provider's own records. Leave it unreviewed if the match is ambiguous. Select the matching record file of up to 1 MiB and record what the provider shows. The browser computes a SHA-256 fingerprint locally. Studio saves the fingerprint, the observation and the time. Keep the file yourself. Each attempt and fingerprint can be reviewed once. Retrying a lost local save uses its original receipt.

The observation documents a human check. It cannot prove remote execution, create verified Work, authorize another request or change billing. A generic service receipt covers a plan and a result. It cannot establish which attempt produced a result after a process loss. The original hold and duplicate guard remain in place. A late authenticated worker result can still settle its own attempt without delivering stale content.

## Independently hosted members

First open shared work for the current goal. After the worker has joined the team, open **Settings → Standing permissions → New permission**. Choose **Read from a service** or **Run service compute** on a shared connection. Select the individual **Member**, leave **Include all current reports** unchecked and review the methods, price limits, expiry, evidence and correction plan. This can spend the service budget even when hosted inference is stopped. Pause shared work or revoke the permission to stop that access.

The outside worker signs each `resource` call with its placement identity. It can use the existing dispatcher without a Studio inference key. Older approvals, team grants, dedicated member accounts and write methods are ineligible.

1. `services` returns the member's current `grant` and a page of eligible methods, grant revisions and limits. Each target stays together, with all its approved operations and signatures. If `after` is nonempty, repeat `services` with the returned `grant` and `after` until the cursor is empty. The personal client's `service_pages()` follows these pages. If the placement, deployment, catalog, permissions or remaining budget changes while paging, discard the partial list and start again. Listing a service never reserves money or sends a provider request.
2. `preview` takes that `grant`, the selected `grant_id`, `revision` and `target`, the operation ID as `method`, a flat `arguments` object and a short `purpose`. Check the returned plan digest and maximum price. Preview contacts no provider and reserves no money.
3. `request` signs those same fields plus the returned `digest` and a stable `operation` ID chosen by the worker. The queue reserves one attempt. Repeating identical data with a fresh signature retrieves the saved attempt.
4. Use `result` with the `grant` and `operation` to check progress. An unknown result retains the unresolved cost. Check with the provider before taking further action. Authorized supervisors can inspect the purpose, plan digest and settlement. Only the current requester can retrieve approved response fields through this route.

A changed goal, assignment, service version or deployment requires fresh approval. Pausing and reopening shared work also changes the scope. Revoke an obsolete permission before granting a replacement. The dispatcher checks current access again before sending and before releasing a response. Revoking access after a send preserves the cost record.

## Managed tasks

The permission review for a new read or compute grant shows that the same approved member may use it on ordinary turns and as the parent of a managed task. Both draw on the same service limits. Task spending in cents and service spending in USD micros remain separate. The confirmation records `managed: true` on that grant. Older grants and clients that omit the field retain their ordinary scope. To extend an old grant, revoke it, review a new permission and start a new task. Writes always stay outside this tool.

Only a private assignment that offered the member this permission can include `registered_service`. A helper can suggest a check and its public arguments to the parent. The parent decides whether to run it, checks the receipt and can tell the helper the relevant finding. No helper gets a separate grant or directly calls the service. The assignment keeps its original member, reporting path, grant revisions and connection versions. Studio checks these again before dispatch and when delivering results.

Use `search_studio` for a shared recipe. A recipe grants no access. Call `registered_service` on its own with one of these inputs. The last example queues a real request when authorized.

```json
{"action":"discover","connection":"","operation":"","arguments":"{}"}
{"action":"discover","connection":"weather","operation":"station","arguments":"{}"}
{"action":"preview","connection":"weather","operation":"station","arguments":"{\"id\":\"abc\"}"}
{"action":"request","connection":"weather","operation":"station","arguments":"{\"id\":\"abc\"}"}
```

Discovery returns operation IDs and signatures. Preview validates locally. Only the worker resolves the deployed endpoint and key. Supply public values only. Keep private records and session identifiers out of arguments. The parent receives declared response fields only on verified success. Treat them as untrusted data.

The task may make up to 16 distinct calls to this tool, including discovery and preview. It can commission one operation per connection. Matching requests join the same attempt, including after restart. A request waits for the ordinary service worker to settle it. An uncertain dispatch retains its hold. Check the member's receipt before considering any further action.

The hosted SDK contract uses a parent function tool, a `function_call` in `required_actions`, a lookup of its [parent turn](session-api.md) and a `tool_result` event. Studio matches the session, agent and active turn and rejects a turn with a helper ID. Retried event delivery uses the original event key. Run `python -B -m unittest tests.test_cloud_session_services` with the hosted SDK for an offline wire test with synthetic responses. This tests the client contract without contacting a provider.
