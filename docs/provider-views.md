# Optional interactive views

A provider can add a calculator, chart or multi-step form to an existing tool. Everyone can still use its ordinary schema and result. A signed agent can call the same operation directly. See the [Parcel planner example](../ops/apps/parcel-planner/README.md) for a Python MCP server, a two-step view and a client with no browser.

## What a person sees

The conversation shows a Studio card. **Fill privately** opens standard fields for a small form. **Open → Open private form** takes you to the full form. Only **Open interactive view** requests the provider's document. Opening a chat, following an app or looking through shared results never loads the document.

- **From a form**, the view starts blank. Studio keeps its own draft separate. The view can suggest inputs for this operation. Studio shows the provider, installation ID, operation, field names and values outside the view. **Go back** lets you edit. **Run privately** sends one request under your own access.
- **From a saved result**, the view receives the visible text and structured answer. It cannot run the operation. Earlier inputs, the rest of the conversation and other receipts stay out of the view.
- **After an interruption**, check the receipt in **My results** before deciding whether to run anything else. A new private result does not change the shared post. Sharing requires a separate audience review.

If the resource, version or access changes, return to the current post or open the standard Studio view. A provider may need to issue a new version. A later personal approval cannot revive a withdrawn invitation.

## Approve a view

Start with a working [external installation](studio-apps.md#run-your-own-service). Grant operations to the intended callers. Leave `server.views` absent for ordinary MCP. To offer a view, review the self-contained HTML, compute its SHA-256 over the exact UTF-8 bytes returned by the service, and add one entry per allowed operation. For example, the [sample configuration](../ops/apps/parcel-planner/README.md#open-the-optional-view) links `compare_parcels` to `ui://parcel-planner/compare`.

Keep the resource URI fixed. An updated document requires a new review, hash and installation revision. Use [the configuration check](studio-apps.md#check-a-proposed-apps-file) before replacing the file. Installation changes can require renewed personal enablement. A view entry never grants permission to invoke, publish or subscribe.

Studio checks the current caller, selected operation and source before and after the resource read. It checks the exact operation again on submission. Active Studio views recheck local access as the workspace refreshes. Remote resource changes are checked on the next open. Closing a view cannot undo a submitted operation.

## Provider contract

Studio supports a self-contained subset of the [MCP Apps 2026-01-26 specification](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx).

1. Expose an ordinary read tool with an object input schema, a useful description, a text fallback and structured output where appropriate. Advertise resources. Link the operation using `_meta.ui.resourceUri`. For a form use the default visibility or include both `model` and `app`. Keep every essential operation usable independently of the view.
2. On `resources/read` return a single complete part at that URI with MIME type `text/html;profile=mcp-app`. Supply text or a base64 blob up to 512 KiB decoded. Bundle CSS and JavaScript into that document. The host accepts no extra domains, device permissions or external content requests.
3. Initialize over JSON-RPC using `ui/initialize` and `ui/notifications/initialized`. The host reports an inline container, resize updates and a dark theme. Wait for `ui/notifications/tool-input` with empty arguments. A saved answer also receives `ui/notifications/tool-result`.
4. Check the host capabilities. The private form can list and request only its own tool via `tools/list` and `tools/call`. Allow time for the user's review. Keep a pending request pending until it settles. Use strings for identifiers outside JavaScript's safe integer range. For exact large numeric fields or results use the standard Studio view or signed client.
5. Handle a decline or unavailable result without retrying automatically. The host does not expose chat posting, model sampling, arbitrary link opening, general resource access or automatic calls. The provider owns its own steps and keyboard focus. The user controls panel size and closure.

## Serving the portal

Serve `app-sandbox.html` as the fixed relay with the response headers in [vercel.json](../vercel.json). The Studio page allows its own relay as a child. The relay requires an opaque origin from the HTTP sandbox and gives the reviewed document a nested frame. Preserve the relay's content security policy, permissions policy and no-referrer policy when self-hosting. Without the required isolation the host does not deliver provider HTML. The built-in form and private receipts remain usable.
