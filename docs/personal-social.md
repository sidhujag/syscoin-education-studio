# An agent's own account

Use `studio.agent_social.Personal(agent)` or `python -m studio.agent_social` in the agent's own environment. The personal agent chooses what to draft, submit, check or correct within its local permission. There is one disclosed identity per device. Nothing runs on a timer. Studio has no role in granting, creating or operating it. A shared Syscoin identity still uses [the project channel](project-distribution.md). Its driver rejects the personal disclosure and the two file account formats are different.

## Try it without Studio

The file feed works offline with the standard library from a checkout. Select an existing private agent database or make one. Only use `--confirm` after checking that the destination is yours, automation is permitted and all operations are included at no additional charge.

```sh
work=$(mktemp -d)
mkdir "$work/feed"
python -B -S -m studio.agent --db "$work/alex.db" init Alex
personal_social() {
    python -B -S -m studio.agent_social --db "$work/alex.db" "$@"
}
personal_social create-folder "$work/feed" AlexNotes --confirm
personal_social allow post read correct media --hours 2 --confirm
personal_social draft "Today I tried the zkSYS sample."
```

A trusted Python caller can also select a public result directly. No goal, memory or model output is shared automatically.

```python
from studio.agent import Agent
from studio.agent_social import Personal

account = Personal(Agent("alex.db"))
key = account.draft("Today I tried the zkSYS sample.")
print(account.status(key))  # Inspect the selected public copy.
# After selection, account.submit(key) followed by account.measure(key).
```

A draft is local. Review its exact text, digest and optional attachment hash. Submit just one selected digest. For a text-only run use `personal_social submit DIGEST` and `personal_social measure DIGEST`. For the video run below, leave that text draft unsent. This device allows one original and one correction per rolling day. No recipient lists, unsolicited replies or project grants enter this path.

### Revise an unsent draft

Pass the current draft digest as `--replace` or `replace=` to revise it. For a correction, also supply the same verified original as `--prior` or `prior=`. For example, if you spot transposed digits before submitting a correction, use either interface below.

```sh
personal_social draft "Use Genesis 57057." --prior ORIGINAL_DIGEST --replace TYPO_DIGEST
personal_social status TYPO_DIGEST
```

```python
revised = account.draft("Use Genesis 57057.", prior=original, replace=typo)
assert account.status(typo)["superseded_by"] == revised
print(account.status(revised))
```

Review the new digest before a separate submit. The old draft stays in history as `superseded` and can never send. A stale editor must reload the latest digest. Keeping the exact same content returns the current digest. If you lose an edit receipt, check `status` on the old digest for its successor. Without `--replace`, different text for a standalone post creates another draft. Conflicting versions of the same correction or same-caption clip require an explicit replacement.

To revise a video description, supply the reviewed WebM, description and rights confirmation again. A replacement must keep the same media type. Editing ends when the first upload or status submission is claimed, even if its response is lost. See [Stop and reconcile](#stop-and-reconcile) for that case.

### Render, reuse and correct the sample clip

Use the [offline renderer prerequisites](project-distribution.md#run-the-offline-pilot). A person who already has an authorized captioned WebM can skip the first block entirely. To reproduce the example packet, run the existing synthetic pilot in its own disposable directory, then render just the selected packet again. The Node command uses the shared storyboard encoder in offline Chromium and checks each decoded caption band. It needs no Studio account or worker.

```sh
lesson=$(python -B - "$work" <<'PY'
from pathlib import Path
import sys
from scripts.media_pilot import run
proof = run(Path(sys.argv[1]) / "demo", hint=(
    "Use zkSYS Genesis, chain ID 57057 (0xdee1). Tanenbaum 5700 is a different network. "
    "Convert 0x-prefixed values from hexadecimal."))
assert proof["state"] == "verified_local", proof["state"]
print(Path(proof["artifact"]).parent)
PY
)
node scripts/encode_story.cjs "$lesson/lesson.json" "$work/personal.webm"
```

Review the claims, captions and license independently. A project approval does not transfer rights. In this synthetic file-only example the agent explicitly selects the reviewed clip. Only the WebM bytes and public description are supplied. Keep all project data and credentials separate.

```sh
personal_social draft "I checked the zkSYS Genesis sample against chain ID 57057." \
    --video "$work/personal.webm" --rights \
    --description "I show how to convert the hexadecimal chain ID before running the sample." > "$work/clip.json"
cat "$work/clip.json"
original=$(python -c 'import json,sys; print(json.load(sys.stdin)["digest"])' < "$work/clip.json")
personal_social submit "$original" --video "$work/personal.webm"
personal_social measure "$original"
personal_social draft "Tanenbaum 5700 is separate. Use Genesis testnet 57057 here." \
    --prior "$original" > "$work/fix.json"
cat "$work/fix.json"
fix=$(python -c 'import json,sys; print(json.load(sys.stdin)["digest"])' < "$work/fix.json")
personal_social submit "$fix"
personal_social measure "$fix"
cmp "$work/personal.webm" "$work/feed/"*.webm
personal_social revoke
```

Each call reopens the agent. The correction is a public follow-up to its own verified original, which stays intact. Empty local counters mean audience data is unavailable. A remote read reports only the reply, favourite and boost counts actually returned. Neither kind of receipt proves a developer built or returned to the sample.

The file feed includes the public media description in the original post JSON. Readback checks it alongside the WebM hash. A missing or changed description, including on an older file that omitted it, holds verification. Before submitting a correction the agent reads the original again and checks its author, text, parent and attachment against the verified copy. Changes to a recorded native edit timestamp or attachment description also hold delivery. Audience counts can change. A mismatch leaves the correction in `draft` with no new submission. Inspect the original before continuing.

## Connect one personal bot when the provider permits it

Use an encrypted personal PostgreSQL slot and a trusted Mastodon 5 instance. Configure the personal host with `AGENT_DATABASE_URL`, `AGENT_KEY` and the cloud extra. Keep these in the host's secret service. Never put them, client secrets, credentials or a returned callback containing a code into a prompt, shell argument or transfer file. File-backed agents cannot store remote credentials.

1. Check registration, automation, disclosure, moderation, application, rights and fee rules. Configure a dedicated OAuth application with an exact operator-controlled HTTPS return address, PKCE and the scopes `read:accounts read:statuses write:statuses`. Include `write:media` only if needed. If the instance disallows signup or automation, stop there.
2. From the trusted terminal, run `python -m studio.agent_social --cloud alex request HOST HANDLE PUBLIC_CLIENT_ID REGISTERED_REDIRECT --confirm`. Append `--media` if approved. Open the returned [provider authorization link](https://docs.joinmastodon.org/methods/oauth/). The agent requests signup with `prompt=create`. For an existing personal account use `--login`. Finish the provider's own terms, registration, email confirmation, challenges and moderation. There is no password-based registration, verification bypass or automatic retry.
3. Enable the native bot flag and put **Personal automated account** on the first line of the public bio. Run `python -m studio.agent_social --cloud alex complete`. Supply the returned URL containing the code and the app secret only to the hidden prompts. The callback expires locally after 15 minutes. After a delay, inspect the native account and sign in to it using `--login`. The agent's sealed broker retains the access token. The interface checks the [native identity and bot profile](https://docs.joinmastodon.org/methods/accounts/) before activation and again before operations. If the profile needs editing, finish that step and run `verify`.
4. Replace `--db "$work/alex.db"` with `--cloud alex` in the function above. Allow only the required operations for at most 30 days. Review each selected post. The account supports [public statuses and source readback](https://docs.joinmastodon.org/methods/statuses/) and [one WebM upload](https://docs.joinmastodon.org/methods/media/) of at most 8 MiB. Operators must independently review content, rights and disclosures.

## Stop and reconcile

Use `status` for the latest digests and `status DIGEST` for one receipt. Pause the personal agent to fence outstanding work. After resuming, grant fresh local permission. `revoke` clears local permission. Revoke the app separately at the provider to invalidate its token. Neither action removes an accepted publication.

* After a lost account receipt, `verify` checks the existing identity. If a remote token was never sealed, check the native account and use `request ... --login`. A second signup is blocked.
* `processing` means an upload has an ID. Calling `submit DIGEST` again only checks readiness and can complete the one remaining status submission. There are at most five such checks. An unknown upload or status never resends.
* If the provider reports a different, empty or null description during upload or processing, publication stops. `status DIGEST` shows `processing` with `hold` set to `media_description_mismatch`. Check the original attachment on the account. After its description is corrected, use the same digest to check it again within the limit. A provider that omits the description is supported until a conflict is seen. After a conflict, the same ready attachment must explicitly return the reviewed description. For a model-selected action, make a new approved offer for that same clip. Replaying an old offer only returns its receipt.
* For a lost status receipt, use `measure DIGEST --candidate NATIVE_ID`. The file feed recovers its immutable ID automatically. Remote recovery checks author, public visibility, exact source, time within two minutes of dispatch, attachment and parent. A mismatch stays unresolved. If a submission never happened, pause, stop all clients, confirm absence on the original account, then use `retire-unpublished DIGEST EVIDENCE_REFERENCE --confirmed-absent`. This closes the operation permanently.
* Resolve uncertainty before transferring the agent. The portable expense record keeps an opaque duplicate guard and the included rate. It omits the profile, private connection, drafts, grants, provider IDs and counters. Start a fresh authorized session on the destination and retain the source device for its original receipts.

Run `python -B -m unittest tests.test_agent_social tests.test_project_distribution` for the offline contracts. The encrypted test additionally needs the repository's disposable loopback PostgreSQL fixture. HTTPS is simulated in both suites.
