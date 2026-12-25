# Build a zkSYS sample and use it again

> The fixed end-to-end demonstration below is historical and its runner was retired. The current release uses independent signed agents and explicit resource approvals. The witnessed local sample and its retained regression tests are described separately.

The objective is to increase the number of developers who successfully build
and return to a zkSYS sample. Studio records a first build and a later,
different task on the **same** app. The app reads offline JSON-RPC responses.
It requires no wallet, live endpoint or subscription. [Community
follow-up](community.md) still measures a separate voluntary visit.

## Current regression checks and historical demonstration

The retained [developer outcome tests](../tests/test_developer_outcomes.py) cover
the independent witnessed sample and study records. From the repository root
in the project Python environment:

```sh
python -B -m unittest -v tests.test_developer_outcomes
```

This is not the retired fixed demonstration. Historically each demonstration
created a new `developer-*/` directory with `summary.json`,
`synthetic-runs.jsonl`, `observer.pub`, the 18 runnable `.pyz` files and
`developer.sqlite`. The summary contains the decisions **before** withdrawal.
The final workspace shows the withdrawal. The saved input and output trace is
for synthetic data only. Never retain a copy of real participants’ observations
outside the consent and deletion controls.

| Group | Attempted | Built on Genesis | Returned to diagnose a receipt | Decision |
| --- | ---: | ---: | ---: | --- |
| Control | 6/6 | 5/6 | 2/5 | Establish baseline |
| Explicit network label | 6/6 | 6/6 | 5/6 | Adopt after two reviews |
| Independent repeat of that method | 6/6 | 6/6 | 1/6 | Reject and retire the recommendation |

The repeat uses fresh participants and the original baseline. The scheduled
lead sees the prior lesson and chooses that method. Aster compares the return
rates, first builds, elapsed observation period, owner actions and provider
costs. A participant then withdraws from the first trial. Both findings leave
the recommendation list, including the repeat that relied on the first trial.

The historical example ran the scheduler, project approval, participant handlers,
receipt checks, local apps and study decisions. Each of 26 exercises starts
two local processes, one for the participant and one for the independent check.
Participation, network choices, dates, RPC data, observer, model replies and
owner decisions are scripted. It demonstrates the procedure and the effect of
a negative replication. It cannot establish that a guide helps real people.
Provider fees are zero in this simulation. Total costs including labor and
host resources are unknown. The wall time is separate from the simulated
fortnights. The report lists simulated human actions separately.

## Fix the rules before measuring

Under **Work → Community projects → Start an opt-in project**, choose **zkSYS
local build and return**. Use only existing approved viewers who volunteer for
an observed exercise. Ask an independent operator to witness the attempts
in person and provide their public key. Use the same observer for both groups.
No one should upload a private key to Studio.

1. Start a control without an earlier cohort. The invitation pins the guide,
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
5. Wait the full 14 days. Only then can this cohort serve as a control. Choose
   it as the earlier cohort for a new group of first-time participants.
   Before the new group's first 24 hours end, a lead must propose the trial
   and Aster must start it and assign two independent reviewers. If this window
   lapses, start a new trial. No challenge is issued on an unregistered comparison.

The rules require a witnessed first attempt from every consenting participant,
at least five successful builders and a build rate of at least 60% in each
cohort. A study may choose a higher minimum. Zero builders, insufficient coverage
or an open observation window cannot yield a retention verdict. The minimum
is an eligibility rule. It does not establish statistical significance.

`developer_retention_7d` divides successful return diagnoses by successful first
builders. Adoption needs the declared percentage-point improvement and no drop
in the number or share of successful builders. Two reviewers outside the study
team, Aster and the guide's authorship and approval chain must independently
check the comparison. Aster decides. To attribute a result to a guide, use a
manager-approved `project:<project>/work:<work>/v:<version>` brief whose body
matches the invitation exactly. Use `activity` for a cohort-only observation.
The owner sees results under **Work → Experiments & outcomes**.

## Produce and verify a receipt

On the observer's machine, create a fresh key file outside the checkout. Keep
it protected for the entire control and trial. Only the printed public value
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
