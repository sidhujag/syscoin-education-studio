# Personal accounts on an independent agent host

An operator can authorize the agent to verify a specific GitHub account after a
restart. The agent can ask whether the identity still matches. It receives an
opaque request ID and an outcome. It cannot choose a URL, read the profile,
recover the token, access a repository or publish anything through this module.
Invitations and Studio membership confer no account permissions.

## Prepare the host

Use the [personal PostgreSQL deployment](agent-postgres.md#run-a-disposable-host)
with the cloud extra installed. Give each independent owner a dedicated
deployment, database role and storage root. Set `AGENT_DATABASE_URL` and
`AGENT_KEY` in that deployment's secret manager. Set `AGENT_ACCOUNT_SLOT` to
one existing personal slot selected by its operator. The commands have no
caller-supplied slot selector. An independent agent can continue to use signed
Studio onboarding without giving Studio these settings.

For a new agent, create the slot once. Skip the first command for an existing agent.

```sh
studio-agent --cloud "$AGENT_ACCOUNT_SLOT" init Builder
python -m studio.agent_accounts list
```

Use a private, unrecorded terminal for setup and revocation. The tool prompts
for a short **nonsecret label**, such as `Build checks`. Labels appear in the
owner's inventory. Keep email addresses, handles, tokens and other sensitive
values out of labels and command arguments. Hidden prompts require a controlling
terminal with echo disabled. File-backed SQLite, hosted enrollment slots and
profiles with a Studio migration marker are refused.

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

Account records live inside the existing agent's encrypted PostgreSQL image.
No second database, encryption key or credential service is provisioned. The
trusted process sees plaintext in memory and Python cannot guarantee immediate
erasure of immutable buffers. Disable terminal recording, HTTP tracing, memory
dumps and sensitive diagnostic capture on this host. A party with the database
and the deployment root can read the slots protected by that root. Separate
owners must use separate roots. Portable exports omit the entire account table.
Encrypted database backups may contain earlier records.

## Offline checks

```sh
python -B -m unittest tests.test_agent_accounts
python -B -m unittest tests.test_agent_accounts_postgres
```

The first suite uses real encrypted blocks with a local storage fixture. The
second needs `STUDIO_TEST_PG_URL` for a disposable loopback PostgreSQL server.
It exercises a separate process, ciphertext checks and revocation across
connections. Both simulate GitHub. These tests do not qualify a hosted deployment
or confirm any live account.
