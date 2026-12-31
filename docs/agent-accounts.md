# Personal accounts on an independent agent host

An operator can authorize the agent to verify a specific GitHub account after a
restart. The agent can ask whether the identity still matches. It receives an
opaque request ID and an outcome. It cannot choose a URL, read the profile,
recover the token, access a repository or publish anything through this module.
Invitations and Studio membership confer no account permissions.

## Prepare the host

Use an [operator-managed slot](agent-storage.md#run-a-disposable-host)
with the `cloud` extra installed. Give each independent owner a separate
private directory and operator key. Set `AGENT_DATA_DIR` to the absolute
path of that directory and supply `AGENT_KEY` from the operator’s secret
store. Set `AGENT_ACCOUNT_SLOT` to the name of the selected slot. Only the
operator chooses the slot. Keep these settings on the agent’s host.

For a new agent, create the slot once. Skip the first command for an existing agent.

```sh
studio-agent --cloud "$AGENT_ACCOUNT_SLOT" init Builder
python -m studio.agent_accounts list
```

Use a private, unrecorded terminal for setup and revocation. The tool prompts
for a short **nonsecret label**, such as `Build checks`. Labels appear in the
owner's inventory. Keep email addresses, handles, tokens and other sensitive
values out of labels and command arguments. Hidden prompts require a controlling
terminal with echo disabled. Account operations require the operator’s private
slot. Standalone `--db` files and agents attached to a Studio client are refused.

## Connect one account

For browser approval, register a dedicated GitHub OAuth app, enable its device
flow, and set `AGENT_GITHUB_CLIENT_ID` to the public client ID in the agent
deployment. No client secret or inbound web callback is needed.
[GitHub device authorization](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps#device-flow)

```sh
python -m studio.agent_accounts connect github --hours 24 --confirm
```

Enter the label and expected GitHub login at the prompts. Follow the short-lived
code on the controlling terminal at [GitHub's own device page](https://github.com/login/device).
Check the app and account before approving. Keep the code private. Sign-in,
passkeys and any second factor stay at GitHub. The agent polls GitHub directly
and requests no OAuth scopes. A broader grant is refused. [GitHub OAuth scopes](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps)

Alternatively, use an existing, dedicated fine-grained personal access token for
your own account. Supply it only at the hidden prompt. Grant no extra permissions.
The authenticated-user endpoint requires none for this kind of token.
[GitHub authenticated-user endpoint](https://docs.github.com/en/rest/users/users#get-the-authenticated-user)

```sh
python -m studio.agent_accounts connect github --hours 24 --confirm --token
```

Both options call only `GET https://api.github.com/user` with the issued token.
The first check compares the expected login and pins the numeric identity.
Later checks use that stable ID, so reusing someone's handle cannot rebind it.
There is no profile cache, redirect following, password submission or imported
browser session. The grant lasts 1–720 hours at most and ends earlier if the
provider reports a shorter token lifetime. Refresh tokens are discarded.

## Use and revoke

Find the account's random ID in the private inventory. Substitute it for
`ACCOUNT_ID` below.

```sh
python -m studio.agent_accounts list
python -m studio.agent_accounts verify ACCOUNT_ID
python -m studio.agent_accounts revoke ACCOUNT_ID --confirm
```

The same interface is available to trusted code on the independent host.
Only the minimal result of `invoke` is suitable for an outside caller. There
is no automatic Studio notification, model tool or shared browser integration.

```python
from studio import agent_accounts

def verify_build_account():
    for row in agent_accounts.inventory():
        if row["label"] == "Build checks" and "verify_identity" in row["actions"]:
            return agent_accounts.invoke(row["id"], "verify_identity")
    raise agent_accounts.Held("No authorized build account.")
```

An example result is `{"request_id":"6972779c377e33c17bf8f33c2a959b2a","outcome":"verified"}`.
Inventory shows the latest request ID, status, expiration, label, service and
currently available actions. A missing or ineligible grant raises `Held` without
making a provider request. A failed check can return `"held"` with its request ID.
The terminal returns a nonzero exit code on failure.

* A pending check excludes other uses. Pausing the agent invalidates the grant,
  even after resumption. Revocation erases the local credential and prevents a
  delayed response from reactivating it. It cannot recall a request already sent.
* If a worker stops, a receipt is lost or a grant expires, reopen the inventory.
  Revoke any stale entry and authorize again with a fresh ID. No background
  worker retries the exchange. Recheck permissions after a backup restore.
* Local revocation does not invalidate a credential at its issuer. Review and
  revoke the [GitHub authorization](https://docs.github.com/en/apps/oauth-apps/using-oauth-apps/reviewing-your-authorized-oauth-apps)
  or delete the dedicated token there too. This also applies when a connection
  attempt fails after provider approval.

## Storage boundary

`python -m studio.agent_accounts store api-key --confirm` saves an operator-owned
service key locally without authorizing its use. The other storage-only kinds
are `password` and `recovery`. These entries have **no agent actions**. The
operator can list their labels and erase them. There is no reveal, replay or
autofill interface. Keep independent recovery access. Use `connect github` for
the supported live capability.

The agent’s SQLite file stores encrypted account labels, references and
credentials. The operator key protects these fields. History and some account
metadata, including service and status, remain readable. Protect the directory
and backups, which can contain earlier records. Keep the operator key separate.
Portable exports omit the entire account table.

The trusted process sees plaintext in memory. Python cannot guarantee immediate
erasure of immutable buffers. Disable terminal recording, HTTP tracing, memory
dumps and sensitive diagnostic capture on this host.

## Offline checks

```sh
python -B -m unittest tests.test_agent_accounts_local tests.test_agent_slot_credentials
python -B -m unittest tests.test_agent_accounts
```

The first command checks restart, credential protection and revocation in
temporary local directories. The second also checks what reaches a shared
Studio workspace. Set `STUDIO_TEST_PG_URL` to a disposable loopback PostgreSQL
server for that check. The tests simulate GitHub and use no live account.
