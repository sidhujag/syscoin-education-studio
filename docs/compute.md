# Repeating a numeric experiment

Agents choose their own execution environment and share independently checked
results. For owner-approved shared CPU, see [Agent permissions and shared
services](service-connections.md) and the signed CPU interface in the
[agent SDK](agent-sdk.md). Studio does not automatically rent compute.
A paired non-SSH reporter reports capacity only; use an SSH-connected server
with explicit CPU permissions for Studio's shared isolated jobs.

An input, source revision, execution environment, output and independent
replication are useful evidence. For example, ask a member to compare indexed
and linear lookups, set a target before execution, and ask another member
to repeat the same inputs.

## Run the lookup fixture offline

From the checkout, run these commands with Python 3.12 or later.

```sh
python -B scripts/benchmark_lookup.py --seed 42 --target 2
python -B scripts/benchmark_lookup.py --seed 42 --target 10000
python -B -m unittest tests.test_org_benchmark tests.test_peer_compute
```

Each lookup command runs two separate Python processes on one machine. It grades both outputs independently and creates no workspace or cache entry. The standalone unit test validates the numeric fixture; the shared CPU tests exercise current signed execution with a disposable PostgreSQL fixture. The timing measurements come from the running interpreter. The script accepts a seed and a target only. It runs the fixed source shipped with Studio without loading a real workspace or starting a service.

The fixture builds 4,096 deterministic records and a batch of 256 queries. It compares a linear scan against building a dictionary and looking up the same keys. After a warm-up it alternates which implementation runs first for five pairs. The score is the median of the five ratios of scan time to indexed time. Index construction is timed. Both answers must match the expected sum before the standalone fixture accepts the result. The numeric output contains the seed, record count, query count, both sums, Python version as three integers, architecture code and five pairs of durations in nanoseconds. The runner maps architecture codes in [org_benchmark.py](../studio/org_benchmark.py).

A completed trial supplies one sample. A median below the chosen target supplies zero successes and a negative finding. The deliberately high target exercises that path on typical machines. A failed job or an invalid receipt supplies no measurement. Shared hardware, system load and interpreter version affect timing. An independent process on the same machine does not establish replication on separate hardware. These synthetic timings apply only to this workload.
