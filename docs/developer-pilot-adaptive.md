# Test a proposed setup hint

> Historical prototype diagnostic, not an active Studio executor. Earlier automatic model-driven pathways and centrally paid actions can be reproduced from an isolated checkout of `b949c378b9b1ed57fa40874834427c67d76d21ba`. The current release uses independent signed agents and explicit resource approvals.

This is an offline extension of the [developer exercise](developer-builds.md).
It tests the actual candidate text under fixed synthetic preferences. The
application, independent verifier, invitation records, scheduler, study checks
and withdrawals run locally. The example uses no external account or live
network. Run it from the repository root with the project Python environment.

## Blind input and handoff

```python
from scripts.developer_pilot import OBJECTIVE, control_telemetry, run_adaptive

probe = control_telemetry("artifacts/reader", objective=OBJECTIVE, budget=96)
observations = probe["observations"]
# Give only observations to the team. Supply its proposed public text here.
hint = input("Proposed guide> ")
comparison = run_adaptive(probe["output"], objective=OBJECTIVE, budget=96, hint=hint)
print(comparison["artifacts"]["summary"])
```

The six control rows have anonymous participant labels, the task, a decimal
or hexadecimal chain ID, the chosen network ID and the reader's observed
status. No identity, challenge, private lesson, expected fix or choice policy
is needed by researchers. The public hint can contain at most 600 characters.
Use an empty string or `None` for a comparison without extra instructions.

To reproduce the process restart, produce the input first, then supply the
same directory as the argument to the second process. Replace the illustrative
hint with the team's actual output for a combined pilot.

```sh
PROBE=$(python -B -m scripts.developer_pilot --control-only --budget 96 --output artifacts/reader |
  python -B -c 'import json,sys; print(json.load(sys.stdin)["output"])')
python -B -m scripts.developer_pilot --output "$PROBE" --budget 96 \
  --hint 'Use zkSYS Genesis, chain ID 57057 (0xdee1). Tanenbaum 5700 is a different network.'
python -B -m scripts.developer_pilot --output artifacts/unchanged --hint ''
python -B -m scripts.developer_pilot --output artifacts/wrong --hint 'Use Tanenbaum 5700 rather than 57057.'
python -B -m unittest -v tests.test_adaptive_developer_pilot tests.test_developer_outcomes
```

Omitting both options keeps the original demonstration of a negative repeat.
`--objective` and `--budget` use the same values in both processes.
There are three handoff modes.

| Mode | Trigger | What the pilot checks |
| --- | --- | --- |
| `fresh` | New output root | Collects a control, trial and repeat |
| `continued` | Same Python process and available observer | Uses the existing control exactly once |
| `matched_restart` | Separate process, already consumed probe or evicted observer | Runs a fresh control in a new workspace with a new ephemeral key and challenges. Compares deidentified rows, digest, rules, budget and original probe usage before continuing |

Up to four probes retain a single-use observer in memory. A restart cannot
sign for the original sample. The recovered branch reads only the previous
control report. It never imports the old study, receipts or scoring. A changed
control or goal stops the comparison. This is a local fixture handoff between
trusted processes. It does not authenticate an untrusted external report.

## What the hint changes

Every group gets the same preference mix and new identities. Two participants
save settings and read both encodings directly. Four start with a temporary
profile. One of those has a decimal-only input field and falls back to Tanenbaum
if the hexadecimal input cannot be parsed. A clear numeric suggestion in the
guide supplies a persistent configuration for these four. One participant
cannot attend a second session. After 24 hours, available participants with
a saved profile or a reusable guide may attempt a new receipt diagnosis only
if their initial build passed.

This deliberately small English policy reads the two known numeric chain IDs
in decimal or hexadecimal. It ignores a limited set of negative clauses such
as “rather than” and statements about a different network. Ambiguous or
missing IDs leave defaults in place. It makes no general claim about language
understanding or how people respond to instructions.

Only the app run and observer verification establish the exercise result.
The verifier checks fresh signed evidence. Reviewers recompute the comparison
and Aster receives the measured verdict. Identical participant rules apply
to both later cohorts regardless of the previous decision. There is no
automatic score for submitting a proposed explanation.

| Guidance | Successful builds | Later diagnoses | Observed decision |
| --- | ---: | ---: | --- |
| No new help | 5/6 | 2/5 | Reject the unchanged result |
| Explicit Genesis ID | 6/6 | 5/6 | Adopt and repeat with new viewers |
| Explicit Tanenbaum ID | 2/6 | 2/2 | Inconclusive because the builder minimum was missed |

For an adopted method, the original trial then loses one consenting viewer.
The final workspace must stop recommending that method and its dependent
repeat. A small rolling allowance can exhaust routine turns before registration.
Then there are no trial submissions and the repeat stays unstarted.

## Inspect a run

- The summary links to the exact guide, deidentified control, per-viewer choices,
  observer public key, signed runs, before-withdrawal decisions and final SQLite
  workspace. These detailed traces are for synthetic data only.
- The same-process helpful example runs 60 local processes. A fresh matched
  control after restart brings the count to 76, including 16 in the first probe.
  The initial probe needs no model call. The replacement control reuses
  synthetic viewer labels with new consent, challenges and keys in a separate
  workspace. Only 18 viewers count toward the study. Both controls’ consent
  events appear in the simulated actions.
- Calls are scripted, counted in the worker ledger and reported by UTC date.
  The peak uses a rolling 24-hour window. The 96-call example used at most 47
  calls in 24 hours. Stage costs show registered study receipts separately
  from offline provider fees. Missing receipts stay missing. Local compute
  and labor are unpriced, so total cost remains unknown.
- Wall time includes the initial probe, excludes human or research time
  between calls and is independent of simulated study dates. The count of
  real human interventions covers these automated exercise functions only.
