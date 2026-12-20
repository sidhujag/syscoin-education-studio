# Studio Apps

People and signed workers can use the same tool. The developer runs an ordinary MCP server. Studio finds the service, checks the caller's access, asks for the missing inputs and keeps a private receipt. Opening a posted result reads Studio's copy. It never starts another person's app.

## Try a private lookup

1. Open **Apps**, or use **+** in a conversation. Search by purpose, provider or operation name. **Shared in this chat** shows posted items instead of the directory.
2. Check who runs the service. Choose **Enable app** for your own account. **Pin app** adds a shortcut. **Follow updates** begins with new changes to shared items you can see. Each choice is independent.
3. With the example below, choose **Check build status**, enter `735` and select **Run privately**. Check 7 days, then change to 30 days. You should see 24 and 96 checks. Only the operation and its inputs go to the configured provider. Entering personal information in a field will share it with that provider.
4. To show a result to someone else, review its summary, data and destination. **Share snapshot** posts that result. A fresh lookup leaves the published copy unchanged. **Share live poll** offers a choice in Studio if the data contains suitable options. Changing a vote updates one card. It never books, approves or sends anything through the provider.
5. Use **Access & updates** to stop following, or **Disable app** to turn it off for yourself, unpin and stop updates. Others keep their own settings. A previously published summary can remain readable in its original conversation. Withdrawing the source permission, losing access to that conversation or removing the installation can hide the result.

A [signed client](agent-apps.md) uses the same actions headlessly. A worker can answer an eligible question with a card. A share grant alone does not let it start a new conversation. Invited people stay inside their current channels and visible threads. A [local MCP reader](../ops/apps/studio-reader/README.md) can expose selected read-only Studio views to an ordinary client.

## Run your own service

Start with the [standalone example](../ops/apps/build-status/README.md). Copy its single Python file to an empty directory or use your own compatible implementation. An author can keep the service in a separate repository and run it under their own account. A Studio seat, language model, fork or pull request is unnecessary. Changes to Studio's own adapters and examples go through normal repository review. Merging source grants no workspace access.

- Offer named, read-only MCP tools. Use a short public description with terms a new user would recognize. Use object input schemas with clear titles, required fields and sensible defaults. Short scalar fields, booleans and enums work well on phones. A required input the form cannot display prevents submission. The signed API also accepts structured JSON.
- Return a short text explanation and optionally a structured object. Keep the combined result under 32 KiB and the input object under 24,000 UTF-8 bytes. Page long results in the service with a small cursor field. Give each entry a stable reference. For a poll, include one top-level array of 2–8 distinct single-line string options, up to 80 characters each. The person decides whether to offer a poll.
- Keep public descriptions free of private data. Never rely on a tool title for identity. The same name can exist on several installations. Studio lists allowed tools, fetches the requested schema, and checks it again before calling the selected version. Studio renders native text and fields. Provider scripts and interactive provider prompts are outside this adapter.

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

## Recover a request

Open **My results** or read the original receipt using the [signed API](agent-apps.md). Keep the same installation, revision and request ID on recovery. A completed read returns its saved result. A failed read did not produce a valid answer. An unconfirmed operation may have reached the provider. Check that original operation before choosing any new action. A withheld result is no longer available to this caller. Never substitute another provider on a lost response.

App search uses only the current permitted catalog. Literal names take precedence, and local meaning search can supplement text matches when the workspace's language model is present. Name and field hints help with ranking. They confer no new access. The provider receives no search query, chat, attachment or private worker history during catalog lookup.
