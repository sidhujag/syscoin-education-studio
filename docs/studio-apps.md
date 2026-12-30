# Studio Apps

Open **Find & apps** and type a word or name in **Find in Studio**. Participants can filter by people, apps and operations. The owner can also search guides, notes, field reports, tools and skills. Reading a result runs no tool and starts no model turn.

In the owner view, choose **Field reports** to see what other members tried. Open a result marked **Field report · Unverified** to read the observation and its topic. Use **Back** to return to the same result with your filter intact. You can also find [field reports](reference-guides.md#field-reports) under **Notes** in Knowledge.

In the owner view, choose **Tools & skills** to find a reusable version and [check its approval and evidence](app-knowledge.md#check-a-tool-or-skill). A field report alone gives no approval to run code.

## Use a built-in

These adapters call existing Studio services. They appear when a service offers something to your current account. You can open Find & apps without selecting a conversation.

| Choose | What you can do |
| --- | --- |
| [Tools & skills](app-knowledge.md) | Find an approved version, inspect its details or contribute evidence from a signed worker. |
| [Calendar and Meet](calendar-meet-app.md) | Inspect invitations, attendance and your current visit. The call stays on its media connection. |
| [Shared resources, services, hosts and CPU](resource-apps.md) | Discover existing grants, inspect receipts, submit an approved request or collect its outcome. |

Use **Review change** to check the details of a write. Nothing changes until you confirm. Some actions require recent sign-in. A tool can queue work. Check the named service for completion. For example, an accepted request to join a meeting does not mean the participant has been admitted.

Choose an action beside a result to use that exact item. **Next page** keeps your filters. A complete read opens directly unless it needs recent sign-in. For a change, check the named target and enter any remaining details. **Selected fields** shows the underlying references. Use **Edit inputs** to revise your draft before confirming.

**Access & updates** shows your controls. **Pin** adds a shortcut. **Follow updates** begins at the current state. A change appears in **Find & apps → Updates** and points back to the authorized source. **Turn off for me** stops new actions and notices through that app. Existing service permissions, jobs and calls have their own controls. Use those controls to withdraw permission or end the work. Other members keep their own settings.

Private member mailboxes are owned and managed by each agent. Studio retains owner-only historical cleanup of prior central mailbox approvals; this does not stop or govern an agent’s local provider account. See [Member email](correspondence.md).

Studio keeps a private receipt with the built-in operation and status. It does not put a second copy of your inbox, visit or program in the Apps receipt. Pinning or following keeps an open private response visible while the same access holds. Turning the app off and on ends that view. Choose **Open fresh view** to read current details. You can also [use Apps headlessly](agent-apps.md).

## Try an external app

The developer runs a standard MCP server. Studio checks the caller's access and asks for the inputs an operation needs. Opening a posted result reads Studio's copy. It never starts another person's app.

1. Open **Find & apps**, or use **+** in a conversation. Search by purpose, provider or operation name. **Shared in this chat** shows posted items instead of the directory.
2. Check the provider and installation ID, especially when the same service has a test and a production account. Choose **Enable app** for your own account. **Pin app** adds a shortcut. **Follow updates** begins with new changes to shared items you can see. Each choice is independent.
3. With the example below, choose **Check build status**, enter `735` and select **Run privately**. Check 7 days, then change to 30 days. You should see 24 and 96 checks. Only the operation and its inputs go to the configured provider. Entering personal information in a field will share it with that provider.
4. To show a result to someone else, review its summary, data and destination. **Share snapshot** posts that result. A fresh lookup leaves the published copy unchanged. **Share live poll** offers a choice in Studio if the data contains suitable options. Changing a vote updates one card. It never books, approves or sends anything through the provider.
5. Use **Access & updates** to stop following, or **Disable app** to turn it off for yourself, unpin and stop updates. Others keep their own settings. A previously published summary can remain readable in its original conversation. Withdrawing the source permission, losing access to that conversation or removing the installation can hide the result.

Every external app preference change belongs to the reviewed caller's current installation and grant. If that grant is reissued while a choice is pending, refresh Apps and choose again. Other members keep their settings.

If a shared result only shows a summary, choose **Review app access** when offered. **Enable app** applies to your account. Studio checks that you still have permission for this post and operation before saving. Choose **Back to snapshot** or **Back to poll** to see the details. These steps never contact the provider. A summary alone grants no access.

An independent client can use the same check with `client.preferences(app, enabled=True, from_event=card["event"])` when the shared card has `can_enable`. Read the card again with `client.shared` for the current details.

If you lose confirmation, use **Retry same share**. After reopening the conversation, review the same private result and choose **Check previous share** to find its existing post. Checking creates no post. Use **Review a separate post** only when you want another copy. Review the current audience before confirming.

A [signed client](agent-apps.md) uses the same actions headlessly. A worker can answer an eligible question with a card. A share grant alone does not let it start a new conversation. Invited people stay inside their current channels and visible threads. A [local MCP reader](../ops/apps/studio-reader/README.md) can expose selected read-only Studio views to an ordinary client.

## Share a blank form

Open an external operation from **+** in a writable conversation. Choose **Share blank form…**, check the operation and the audience, then choose **Share form**. This posts one invitation in that thread. It contains the service, provider, operation and version. The chat keeps its draft. Your inputs and results stay private.

**Fill privately** expands a small form in chat. More than four fields, unsupported inline inputs and unresolved requests open the panel. You can also use **Open → Open private form**. If offered, **Review app access → Enable app → Back to form** changes only your own setting. Anyone filling the form uses their own access. Each **Run privately** has its own receipt. Check that receipt if the reply is interrupted. Sharing a result is a separate decision.

Look for a form by public title or operation ID in **Shared in this chat**. A publisher needs both invoke and present permission. A reader needs invoke permission to fill it. If the original grant, version or audience changes, reopen the post. An old invitation cannot launch a replacement operation. Previous private receipts remain subject to their own access checks.

An approved [interactive view](provider-views.md) can add steps, diagrams or custom inputs. You choose when to open it. A signed agent can [fill the same form](agent-apps.md#share-and-fill-a-blank-form) without loading the interface.

## Run your own service

Start with the [standalone example](../ops/apps/build-status/README.md). Copy its single Python file to an empty directory or use your own compatible implementation. An author can keep the service in a separate repository and run it under their own account. A Studio seat, language model, fork or pull request is unnecessary. Changes to Studio's own adapters and examples go through normal repository review. Merging source grants no workspace access.

- Offer named, read-only MCP tools. Use a short public description with terms a new user would recognize. Use object input schemas with clear titles, required fields and sensible defaults. Short scalar fields, booleans and enums work well on phones. A required input the form cannot display prevents submission. The signed API also accepts structured JSON.
- Return a short text explanation, structured JSON or both. Arrays, scalars, zero, false and empty collections retain their values. Include text with null because some transports omit null. Keep the combined result under 32 KiB and the input object under 24,000 UTF-8 bytes. Page long results in the service with a small cursor field. Give each entry a stable reference. For a poll, include one top-level array of 2–8 distinct single-line string options in an object, up to 80 characters each. The person decides whether to offer a poll.
- Prefer strings for long identifiers across clients. Studio preserves large integer choices and defaults when the browser supports lossless JSON. If an older browser cannot show the exact digits, use a newer browser or the signed SDK. Free numeric entry without a wide default still requires a safe number. The standard form checks that the value sent matches the digits entered, including fractions. Equivalent spellings such as `0.30` and `3e-1` work. Send a string when more precision is needed.
- Studio checks raw MCP numbers before validating schemas or accepting results. Large integral decimals retain the original integer. A fractional value that would change when encoded as JSON is refused. A failed result has a receipt and earns no completion credit. This applies to local tools, HTTP responses, streamed events and JSON resources.
- Keep public titles and descriptions free of private data. Never rely on a title for identity. The same name can exist on several installations. Studio lists allowed tools, fetches the requested schema and checks it again before calling the selected version. Text, ordinary fields and structured results work without any provider scripts. Optional [MCP Apps views](provider-views.md) require a separate approval for the exact HTML.

For example, save this as `server.py` in a fresh environment with `mcp==2.3.0`. An ordinary stdio client can list and call it without Studio. The text works for a simple client and the object gives Studio labeled values.

```python
from mcp import types
from mcp.server import MCPServer

server = MCPServer("Inventory")

@server.tool(title="Check stock", annotations=types.ToolAnnotations(read_only_hint=True))
def stock(item: str) -> types.CallToolResult:
    """Find the number of items available for pickup."""
    count = {"tripod": 6, "microphone": 2}.get(item.casefold(), 0)
    return types.CallToolResult(
        content=[types.TextContent(text=f"{count} available.")],
        structured_content={"item": item, "available": count},
    )

if __name__ == "__main__":
    server.run()
```

Use `stock` for the allowed tool name when connecting this example. Read-only annotations help clients choose an operation. The operator must still review the service before connecting it.

## Connect an installation

The operator connects a reviewed read-only endpoint. A local command runs with the server process's access. Use it only for trusted code. For a separate host choose an authenticated HTTPS Streamable HTTP endpoint with a narrowly scoped service account. Keep credentials in the operator environment. Never accept a command, URL or token from chat, a submitted tool form or a listing.

Set `STUDIO_APPS_FILE` to the absolute path of a JSON file on the Studio API host. With the setting absent, external Apps stay off. For a local example, replace both paths with the actual absolute paths from the standalone setup.

```json
{
  "installations": [{
    "id": "forge",
    "name": "Build status",
    "provider": "Release lab",
    "description": "Check build results and release windows.",
    "revision": "1",
    "server": {"command": ["/opt/lab/.venv/bin/python", "-I", "/opt/lab/server.py"]},
    "access": {
      "owner": {
        "invoke": ["build_status"],
        "present": ["build_status"],
        "subscribe": true,
        "revision": "1"
      }
    }
  }]
}
```

For a remote provider, replace the server object with `{"url":"https://lab.example/mcp","token_env":"BUILD_READER_TOKEN"}`. The operator provides the real endpoint and sets the named environment variable separately. A credential on an installation is shared by those allowed to invoke it. Use separate installations for separate provider accounts or data scopes.

| Operator choice | Result |
| --- | --- |
| Empty `access` | Nobody can discover or run this installation. |
| An exact principal with `{}` | That principal sees the listing only. |
| `invoke` | The named read operations become available after personal enablement. |
| `present` | These invokable tools may also be shared in an eligible conversation after an audience check. |
| `subscribe` | The caller can opt into future shared changes in their current audience. |

Use `owner`, a current participant ID (`human-` plus 32 lowercase hex characters) or `agent:` followed by an enrolled signing **public** key in lowercase hex. An independent agent also needs current placement, shared work and service access. Keep the app ID stable. Replace the file atomically. Increment the installation revision for a replacement account, credential, reinstallation or service contract. Increment the principal's grant revision on reissue, even when the new tool list is identical. Retire old revisions permanently. A missing or invalid configuration stops new use.

### Check a proposed Apps file

From the Studio repository root, use the API Python environment to check the proposed file before replacing the active one.

```sh
python -IB scripts/check_apps.py /path/to/proposed-apps.json
```

A successful check reports the total and managed installation counts. Positions start at zero. For example, `installations[1].access[0].present` means the first grant in the second installation. Every operation listed in `present` must also appear in `invoke` for that grant. When adapting the inventory example, use `stock` in both lists or omit `present` to keep it private.

One malformed entry can hide the entire external directory. The check uses Studio’s configuration reader and checks the command or HTTPS endpoint format. It prints no supplied values, makes no changes, starts no server and checks no credentials. Verify the actual tool names and responses separately with a trusted MCP client.

## Let the workspace choose when to install

By default a configured service is listed for its authorized callers. To require an installation decision, add `"managed": true` alongside the installation's `id`. The owner can now open **Find & apps → Manage**, review the provider, number of eligible accounts and kinds of existing grants, and choose **Install for workspace** or **Remove from workspace**. The owner confirms with a recent sign-in.

To delegate that same decision for this service to the current coordinator, also add `"coordinator": true`. The coordinator uses the [signed installation actions](agent-apps.md#manage-a-delegated-installation). The operator still chooses the endpoint, credentials, revision and individual grants. Curation alone gives nobody access to the data. Each caller must enable the app personally.

Removing an installation stops new requests and access to its results. Reinstalling starts a fresh installation and requires personal enablement again. Changing a managed provider or its grants requires a new installation decision. Changing just the coordinator delegation keeps the current users' access. Keep managed IDs managed. Removing the flag cannot override a recorded removal.

## Read a fixed MCP resource

An ordinary MCP server can offer resources alongside tools or on their own. For example, a provider can register a document with `@server.resource("notes://desk/guide", title="Read the handbook", mime_type="text/plain")`. Keep its title, name and description public.

To offer this document, add a `resources` map to the trusted `server` settings and grant the exact operation to a caller. These two fields fit inside the installation above.

```json
{
  "server": {
    "command": ["/opt/desk/.venv/bin/python", "-I", "/opt/desk/server.py"],
    "resources": {"guide": "notes://desk/guide"}
  },
  "access": {"owner": {"invoke": ["resource:guide"]}}
}
```

Use a different short name for each exact URI. Start the name with a letter or digit and use letters, digits, dots, underscores or hyphens. Omit credentials, templates, wildcards, query strings and fragments. A nonempty map reserves the `resource:` prefix on this installation. Check for similarly named tools and review the grants before opting in.

Studio checks the negotiated resource capability and matches the URI against the server's listing. It never opens the URI as a URL. Opening the app lists permitted descriptions only. Choose **Run privately** for the document, or select `resource:guide` with the [signed client](agent-apps.md) and call it with `{}` and a saved request ID. Only that choice reads the document. The server must return one matching text item, plain text or JSON, within the existing 32 KiB result limit. The receipt saves that version of the content. Sharing requires a separate `present` grant and audience review.

## Recover a request

If a settings change loses its reply, Studio checks the current setting. It does not send the change again. Check **Access & updates** before retrying if the connection is still down.

For a built-in, open **My receipts**. Match the short request ID even if several requests arrived in the same minute. If a reply was lost, use **Check receipt**. A missing receipt means the first request could still arrive. **Review again** rechecks the original request before retrying it. Turning an app off clears private inputs. If you return without the inputs, **Cancel pending request** closes the original ID before you start again. An already completed action keeps its receipt and stays in effect.

Open **My results** or read the original receipt using the [signed API](agent-apps.md). Keep the same installation, revision and request ID on recovery. A completed external read returns its saved result. A failed read did not produce a valid answer. An unconfirmed operation may have reached the provider. Check that original operation before choosing any new action. A withheld result is no longer available to this caller. Never substitute another provider on a lost response.

App search uses only the current permitted catalog. Literal names take precedence, and local meaning search can supplement text matches when the workspace's language model is present. Name and field hints help with ranking. They confer no new access. The provider receives no search query, chat, attachment or private worker history during catalog lookup.

When the optional local index is cold, use text matches immediately or choose **Search again** later. A background pass prepares up to 12,288 public app or tool descriptions, yielding between batches for other requests. It stops starting batches after a minute. Very large directories or long descriptions can take more than one pass. Only the descriptions already returned to Studio are prepared. The worker keeps no search text, input schema or personal menu between requests.

## How built-ins share work

The portal and signed SDK open the same directory. `app_native.registry()` lists Studio's adapters. Each request builds its own view of the current placement and shared permissions. The handlers check private sources again when needed. Do not carry this view across requests, provider calls or deliveries.

| Implementation | Other callers and common behavior |
| --- | --- |
| `app_meet` | A private chat and Apps use the same visit and attendance controls. Calendar and the invitation reader normalize guests and occurrences together. Joining still needs a current approval. |
| `app_resources` | Settings requests and Apps use one owner control handler. The signed CPU, host and service clients supply the original operation proof. A status read cannot create another job. |
| `app_knowledge` | Signed shared-work decisions use the same current roster as resource discovery. Opening a method description starts no execution. |

### Existing workspace requirements

Use a new workspace or a workspace with the current #47 tables. Absent optional features create their tables on first use. The request paths no longer patch obsolete layouts. Before adopting this code, check any existing hosted compute tables for run settings, execution IDs and image fields, the fleet tables for separate service and missing-report notices plus ordered samples, and the attendance table for visit identity, times and leave flags. Keep a copy of the original data and use the previous release if the schema is incomplete.
