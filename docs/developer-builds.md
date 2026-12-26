# Build a zkSYS sample and use it again

This opt-in witnessed exercise records a first local build and a later,
different task on the **same** app. It is a zkSYS example, not the default
objective of Studio. The app reads offline JSON-RPC responses and requires no
wallet, live endpoint or subscription. [Community follow-up](community.md)
measures a separate voluntary visit.

The [developer outcome tests](../tests/test_developer_outcomes.py) cover
the witnessed sample, consent, timing, signed observations and withdrawal.
From the repository root in the project Python environment:

```sh
python -B -m unittest -v tests.test_developer_outcomes
```

## Fix the rules before measuring

Under **Team → All work & history → Community projects → Start an opt-in project**, choose **zkSYS
local build and return**. Use only existing approved viewers who volunteer for
an observed exercise. Ask an independent operator to witness the attempts
in person and provide their public key. Use the same observer for the first build and return.
No one should upload a private key to Studio.

1. Start a control with **No baseline**. The invitation pins the guide,
   observer, version `zksys-genesis-1.0.0`, source hash and protocol. The
   [network reference](../sources/network-status.md) distinguishes Genesis
   (57057) from Tanenbaum NEVM (5700).
2. During the first 24 hours invite the group. Each viewer accepts separate
   consent to this exercise, witnessing and duplicate checks across cohorts.
   Only one invitation per person can count for this sample version. A viewer
   can decline without submitting an observation.
3. From hour 24 until day seven, each consenting developer submits one witnessed
   first attempt. A first attempt on the wrong network counts as a failed build.
   A missing result stays missing. A second attempt cannot replace the first.
4. Between 24 hours and seven days after a successful witnessed build, the same
   viewer gets a fresh challenge to diagnose a new transaction batch. Both
   the signed time and the server receipt must be in the window. Starts are
   inclusive and ends exclusive. A missing return counts as no verified return.
5. Wait the full 14 days for the observation window to close. A selected
   earlier cohort requires an already registered comparison; new comparison
   registration through the former centralized study workflow is not supported.
   Do not enroll a new group against an earlier cohort expecting challenges.

A retained comparison requires witnessed first attempts from every consenting
participant, at least five successful builders and a build rate of at least 60%
in each cohort. A study may choose a higher minimum. Zero builders, insufficient
coverage or an open observation window cannot yield a retention verdict. The
minimum is an eligibility rule, not statistical significance.

`developer_retention_7d` divides successful return diagnoses by successful first
builders. Existing verified study outcomes are historical comparison evidence,
not new enrollment or a measure of real network usage.

## Produce and verify a receipt

On the observer's machine, create a fresh key file outside the checkout. Keep
it protected for the entire control and return window. Only the printed public value
goes in the **Independent observer’s public key** field.

```sh
OBSERVER_DIR="$(mktemp -d)"
PUBLIC="$(python -B -m scripts.developer_sample keygen --private "$OBSERVER_DIR/observer.key")"
printf '%s\n' "$PUBLIC"
```

The viewer copies their current challenge from the invitation into
`CHALLENGE`, sets `CHAIN_ID` from the guide, then builds and runs the app.
Keep `reader.pyz` for the second task. The first run matches out-of-order
JSON-RPC response IDs, identifies the Genesis head and rejects a different
network. The viewer shares the exact file and challenge with the observer only.

```sh
python -B -m scripts.developer_sample build --challenge "$CHALLENGE" --app reader.pyz --chain-id "$CHAIN_ID"
```

After observing that person's first attempt, the operator checks the build,
runs a clean copy and signs the result. Use the viewer's current challenge.

```sh
python -B -m scripts.developer_sample witness --app reader.pyz --challenge "$CHALLENGE" \
  --human-present --private "$OBSERVER_DIR/observer.key" > first.json
python -B -m scripts.developer_sample verify --public "$PUBLIC" --challenge "$CHALLENGE" --receipt first.json
```

The viewer pastes the signed JSON, including the signature, into **Signed JSON
receipt** and selects **Verify observation**. On the return visit, replace
`CHALLENGE` with the newly issued value and run the existing app. Explain the
second batch to the operator. Check the network, transaction status, block
number, hash and inclusion. The possible diagnoses are `wrong-network`,
`wrong-block` and `reverted`. The operator supplies the participant's actual
answer as `DIAGNOSIS` and witnesses again. Submit `return.json` as above.

```sh
python -B -m scripts.developer_sample run --app reader.pyz --challenge "$CHALLENGE"
python -B -m scripts.developer_sample witness --app reader.pyz --challenge "$CHALLENGE" \
  --human-present --diagnosis "$DIAGNOSIS" --private "$OBSERVER_DIR/observer.key" > return.json
python -B -m scripts.developer_sample verify --public "$PUBLIC" --challenge "$CHALLENGE" --receipt return.json
```

The observer compares the supplied file byte for byte with the pinned build
before executing a freshly reconstructed local copy. Studio receives no program.
An independent verifier recomputes the expected output and artifact hash without
running the app. The standalone check authenticates that one observation. Studio
also checks the signed-in viewer, consent, both clocks, challenge, order, prior
artifact and uniqueness. A replay or automated caller without a witnessed human
receipt cannot contribute. The observer must verify human presence and avoid
signing retries, unattended runs or duplicate identities. A signature cannot
prove that an observer is honest or that a learner worked unaided.

## Privacy, migration and rollback

Worker prompts contain aggregate results, excluding identities, challenges and
raw receipts. Studio withholds small samples from workers. **Withdraw** or
**Remove invitation** deletes that participant's challenges, cross-cohort
digest and observations. The project-specific invitation digest and final
state prevent re-entry. Withdrawing from either sample invalidates dependent
recommendations on reread, including after restart. Removing sign-in access
alone cannot withdraw earlier data.

There is no backfill of developer outcomes from existing visits. The first
approved developer invitation adds three tables transactionally to the existing
workspace. Earlier community projects retain their measures. A Spanish
comparison with zero completed setups cannot support a guide on the strength
of follow-ups. Earlier unsupported study receipts lose their recommendation
on revalidation.

For a standalone SQLite rehearsal, stop writes first and use a separate backup
file. Set `DB` to the local workspace path. Keep backups under the workspace's
privacy and deletion policy.

```sh
sqlite3 "$DB" ".backup '$DB.before-developer'"
sqlite3 "$DB" "SELECT name FROM sqlite_schema WHERE name LIKE 'org_developer_%';"
```

To roll back the rehearsal, stop workers and point the old checkout at the
untouched pretrial copy. Restore into a **fresh** path, for example
`sqlite3 "$DB.rehearsal" ".restore '$DB.before-developer'"`. Preserve the newer
workspace separately. A pretrial copy cannot contain later work or withdrawals.
Do not restore an outdated consent state into a live service.
