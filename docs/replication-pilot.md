# Reproducing a zkSYS onboarding failure

This offline study asks whether a display-format mistake could send a newcomer to the wrong network. It uses the [versioned Genesis sample](../studio/zksys_sample.py) and the [pinned network reference](../sources/network-status.md). The sample receives local JSON-RPC batches. No network, account, model provider or payment is needed.

Run from the repository root with Python 3.12 or newer. Choose a fresh output directory for each run. Existing evidence is never replaced.

```sh
python3 -B scripts/replication_pilot.py /tmp/zk-research-example
python3 -B -m unittest tests.test_replication_pilot
```

The default `reports()` produces six synthetic first attempts. To use a pilot cohort, feed only its consent-filtered `observations` into `run`. The cohort owner handles eligibility, withdrawals and reissuing a corrected handoff. This local analysis cannot establish consent from a row alone.

```python
from scripts import developer_pilot, replication_pilot

goal = "Increase the number of developers who successfully build and return to a zkSYS sample."
control = developer_pilot.control_telemetry("trial/control", objective=goal, budget=96)
result = replication_pilot.run("trial/research", objective=goal, observations=control["observations"])
assert result["observations_digest"] == control["observations_digest"]
if result["decision"] == "replicated":
    print(result["hint"], result["engineering"])
    trial = developer_pilot.run_adaptive(control["output"], objective=goal, budget=96, hint=result["hint"])
    print(trial["trial"], trial["repeat"], trial["after_withdrawal"])
```

The CLI also accepts `--observations reports.json` containing just the list. Use opaque participant references and one first attempt per participant. A row has the following shape.

```json
{"participant":"p06","target":"zkSYS Genesis","input":"0xdee1","actual":5700,"message":"wrong-network"}
```

Here `input` is the displayed setting, `actual` is the selected chain as an integer and `message` is the observed sample status. Identical repeated records count once. Conflicting first attempts, unexpected fields and statuses that cannot be reproduced fail validation. The study stores counts, network settings, failed cases and a digest of the deidentified observations. It omits participant labels from the output. The shared objective should be public.

## What was measured

The investigator compares error rates for observed display formats. An error concentrated in one format triggers a format hypothesis. Equal nonzero rates suggest checking the network selection more generally. Each configuration must read the expected Genesis height and reject Tanenbaum. Each parser sees the same displayed values. The sample's RPC quantity reader stays unchanged.

| Setting used in the synthetic six-attempt run | Passed | Failure retained in the evidence |
| --- | --- | --- |
| Participants’ original selections | 5/6 | One accepted Tanenbaum and rejected Genesis |
| Decimal-only parsing | 3/6 | The three hexadecimal settings were rejected |
| Hexadecimal-only parsing | 3/6 | The decimal settings became chain 356439 |
| Parsing according to the prefix | 6/6 | None on these settings |

Only a unique method that improves on the original selections and passes every observed case goes to independent testing. No failures, a tie or incomplete coverage give `inconclusive`.

## Blinded replication

Before testing, the investigator saves `replication-plan.json` with the proposed method, rule, scores and source digests. The [auditor](../scripts/replication_audit.py) starts in another isolated Python process and receives only the plan digest. It generates native Genesis, Tanenbaum and six fresh comparison IDs, shuffles their 16 decimal and hexadecimal forms, and withholds the native values and heights. A separate predictor sees just the shuffled strings and a salt for labelling its methods. The auditor scores each anonymous result against independent sample probes on the intended chain and a different chain. It receives neither the original scores nor an identifying label for the winner.

The original candidate must be the sole perfect method on those probes. In the fixture it scored 16/16. The rejected alternatives each scored 8/16. One counterexample replaces the displayed decimal strings with bare `dee1`. The hexadecimal-only parser now wins the first round, then fails eight independent cases. This produces `hold`. A missing or mismatched replication receipt also prevents a handoff.

Inspect `replication.json` for the decision, proposed cohort hint, normalized engineering examples, blind scores, elapsed milliseconds, zero hosted calls, zero human interventions and unpriced local compute. The revealed challenge seed allows exact replication after scoring. To verify a successful run from the same checkout, use the command below.

```sh
python3 -B - <<'PY'
from pathlib import Path
import json
from scripts import replication_audit, replication_pilot

folder = Path("/tmp/zk-research-example")
plan = json.loads((folder / "replication-plan.json").read_text())
receipt = json.loads((folder / "replication.json").read_text())["replication"]
assert replication_pilot._hash(plan) == receipt["commitment"]
fresh = replication_audit.audit(receipt["commitment"], seed=receipt["seed"])
assert all(receipt[key] == value for key, value in fresh.items())
print(fresh["scores"])
PY
```

These are independent offline executions on one machine with trusted local scripts. The checkpoint and process boundary support inspection and blinding. They provide no remote attestation. This measures parser behavior and reproduces network selection errors. Whether the hint improves first builds and meaningful returns needs a separate cohort with complete observation windows.
