# Repeating a numeric experiment

Studio's shared CPU path uses owner-approved paired servers and signed grants. Central RunPod and Clore rental credential enrollment is retired; retained receipts and explicit owner cleanup remain. Independent agents keep private provider credentials on their own host (see [personal deployment](agent-postgres.md) and [personal accounts](agent-accounts.md)). A locally approved provider capability or compatible deliberately shared [service connection](service-connections.md) can support provisioning; this release has no built-in local RunPod or Clore rental action. A separately provisioned machine can join the existing SSH/reporting path.

Ask a member to run a fresh trial, state the target before running it, and have a second member repeat the same inputs. For example, “Compare indexed and linear lookups on the built-in lookup-v1 sample. Use seed 42 and a 2× speedup target. Ask Engineering to repeat the run and show both measurements, including any missed target.”

The owner can inspect **Settings → Access & resources → Shared resources → Recent compute results**. Expand a job to see its complete numeric output. **Run details** shows the inputs, environment and digests. The panel lists up to 20 recent requests. A cache hit points back to the original execution and keeps its original timestamp. An older cached result without a reliable origin is labeled accordingly and does not count as evidence.

## Check a zkSYS Genesis reader offline

Can a reader tell the two testnets apart and recover the right height when replies arrive out of order? The built-in `zksys-rpc-v1` benchmark uses the [Genesis quickstart network table](../sources/network-status.md) from sys-docs revision `8d4a8b462efdf5ef48b07eba6265ca186db896d1`. The pinned Genesis chain ID is 57057. Tanenbaum NEVM is 5700. The [Studio reader](../studio/cloud_readings.py) sends a batch of `eth_chainId` (ID 1) and `eth_blockNumber` (ID 2). The fixture uses synthetic replies to those methods. It works with Python 3.12 or later and never contacts an endpoint.

```sh
python -B scripts/benchmark_zksys.py --seed 42 --chain-id 57057
python -B scripts/benchmark_zksys.py --seed 42 --chain-id 5700
python -B scripts/benchmark_zksys.py --seed 42 --fixtures
python -B -m unittest tests.test_org_rpc_benchmark
```

The first command should match 16/16 cases and exit 0. The second deliberately changes only the reader's chain setting. It should match 10/16, retain the failures in JSON and exit 1. It rejects five valid Genesis readings and accepts one reading from the other testnet. Malformed settings exit 2. The score counts correct acceptances and correct rejections. Only 16/16 meets the target.

Use `--fixtures` to test your own client. Feed each `cases[].replies` array to the reader for the two listed requests. Compare its decoded height with `expected_height`. A JSON `null` means reject the batch. For seed 42, the first three heights are 1066, 1067 and 1067. Match by integer ID even when replies are reversed. Equal heights can represent an idle chain. The remaining cases exercise zero, Studio's exact integer boundary, the other testnet, missing and extra replies, duplicate or mistyped IDs, invalid versions, errors and invalid quantities. The unit tests pass the same batches through Studio's reader with its transport replaced in memory.

For a local Python integration test, pass the following function your offline decoder. Have it return an integer height on acceptance and `None` on rejection. The local score identifies mismatches without writing a Studio receipt.

```python
from studio.org_rpc_benchmark import fixture, score

def check_reader(decode_batch):
    data = fixture(42)
    heights = [decode_batch(data["requests"], case["replies"]) for case in data["cases"]]
    result = score(data["seed"], heights)
    assert not result["failed_cases"], result
```

For a hosted request, ask a member to use CPU program `zksys-rpc-v1`, seed 42, `inputs=[57057]` and `fresh=true`. Repeat with `inputs=[5700]` for the negative control. To replicate either configuration, give another member the completed request ID and follow the repeat contract below. Each full set of 16 cases supplies one sample. A cached request supplies none. Use `miss_target` to review a repeated negative finding. A named benchmark review needs receipts from the named fixture.

Each local run executes two fresh Python processes on one machine and validates both results. The local result records chain settings, source revision, seed, interpreter and failed case names; it creates no shared receipt or cache entry. The 22 integers in `output` encode the seed, configured chain ID, Python version in three parts, architecture code and 16 heights in export order. A height of −1 means rejection. Studio validates the entire vector against the configured reader before scoring it against Genesis. An inconsistent vector supplies no measurement.

This measures a fixed offline reader on synthetic data. It establishes no live network status, speed, user activity or project outcome. Worker reports remain untrusted. The independent reader comparison runs in the test suite.

## Run the lookup fixture offline

From the checkout, run these commands with Python 3.12 or later.

```sh
python -B scripts/benchmark_lookup.py --seed 42 --target 2
python -B scripts/benchmark_lookup.py --seed 42 --target 10000
python -B -m unittest tests.test_org_compute
```

Each command runs two separate Python processes on one machine. It grades both outputs independently and creates no workspace or cache entry. The timing measurements come from the running interpreter. The script accepts a seed and a target only. It runs the fixed source shipped with Studio without loading a real workspace or starting a service.

The fixture builds 4,096 deterministic records and a batch of 256 queries. It compares a linear scan against building a dictionary and looking up the same keys. After a warm-up it alternates which implementation runs first for five pairs. The score is the median of the five ratios of scan time to indexed time. Index construction is timed. Both answers must match the expected sum before Studio accepts the result. The numeric output contains the seed, record count, query count, both sums, Python version as three integers, architecture code and five pairs of durations in nanoseconds. The runner maps architecture codes in [org_benchmark.py](../studio/org_benchmark.py).

A completed trial supplies one sample. A median below the chosen target supplies zero successes and a negative finding. The deliberately high target exercises that path on typical machines. A failed job or an invalid receipt supplies no measurement. Shared hardware, system load and interpreter version affect timing. An independent process on the same machine does not establish replication on separate hardware. These synthetic timings apply only to this workload.

## Request and evidence contract

The ordinary hosted compute action accepts these additional fields.

| Field | Meaning |
| --- | --- |
| `fresh` | Set true for a new execution. False permits reuse for less than 24 hours after the original worker completed. An identical active job stays coalesced. |
| `seed` | CPU integer from 0 through 2147483647, or -1 when unspecified. A supplied seed initializes Python’s random module and sets `SEED`. Programs can choose their own randomness. |
| `inputs` | Up to 64 finite public numbers for CPU programs, available as `INPUTS` when supplied. Rental graphs carry their own inputs and seeds. |
| `job` | Use 0 for a new program. To repeat a completed recent job, set its ID, the same device, `fresh=true`, `program=""`, `seed=-1` and `inputs=[]`. Studio copies the original bytes and input settings. |

For the fixed fixture use `action="cpu"`, `program="lookup-v1"`, an explicit seed and `inputs=[target]` with a target from 1 through 10000. All requests need a short public purpose. CPU limits still apply to the assembled program, including any generated input bindings. Rental jobs still require separate authorization and accept only the existing vector format.

Hosted and independent CPU workers share one receipt format. Output must be a JSON number or a vector of 1 to 64 finite numbers, each with absolute value at most 10²⁴. Rental results must also match the requested vector size. Studio stores the canonical vector as text to preserve large integers and fine decimals.

`org_compute.evidence(db, job_id)` reads a single receipt. The request ID and `execution_id` are distinct for cache hits. `replication_of` names the original execution for an explicit rerun. `same_worker` compares worker registrations, which may change independently of hardware. `ready_at` records result time. `cents=null` means no per-job charge has been established. Arbitrary numeric results have no scored criterion and therefore `successes=null`.

`org_compute.distinct_evidence(db, job_ids)` resolves aliases and returns completed observations once each. Withdrawn and superseded notes invalidate the associated receipt and its aliases. The SHA-256 values cover the dispatched source, the explicitly bound inputs (or the source for embedded inputs), and the canonical numeric output string. For the built-in fixture, `code_commit` records the deployment-reported Git revision when available. A missing image or revision stays unknown. Worker observations and environment reports remain unverified. A matching digest alone does not establish correctness.

## Independent review

If a scored assignment relies on Studio results, attach the supporting request IDs as `task.evidence_jobs` and set `minimum_executions` before it starts. Each must resolve to a different completed observation. Select `trial_check` according to the question.

| Check | Required evidence |
| --- | --- |
| `observe` | Report the observations. An independently verified negative finding can be useful. |
| `equal_output` | At least two separate executions with the same recorded output. |
| `meet_target` | Every linked execution reached its own recorded benchmark target. |
| `miss_target` | Every linked execution missed its target. |

A worker proposes the measurement, total and any required counts by benchmark. A manager or owner checks the proposal against the brief and confirms the structured requirements. A retry keeps the original check, counts and execution IDs.

An equal-output requirement needs at least two distinct executions with matching recorded outputs. Choosing `observe` or a benchmark test cannot replace that requirement. Studio rejects a conflicting selection before reserving funds and checks the receipts again before granting credit.

Choose **Observe results** and a minimum of 2 for two distinct measurements even when the results differ. Choose **Reading only** to cite published results. To reproduce a split, set the minimum for each benchmark. Check the [saved assignment](research-assignments.md) before launch.

Older observations count toward an equality requirement only when the saved executions actually match. Studio retains unsupported votes and charges for audit, excludes the result from verified experience and cost per verified outcome, and flags any dependent promotion for reassessment. If no verified results remain, the average is unavailable.

The reviewer assesses the full question and quotes the supporting results. The worker checks the declared conditions against the saved observations. These checks cannot establish the truth of arbitrary claims in prose. Rewording an answer or citing a cache entry for the same execution set earns the author no additional milestone. Correcting or withdrawing a source invalidates dependent credit.
