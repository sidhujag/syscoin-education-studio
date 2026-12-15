# Check the Genesis operator feed

A responding public RPC shows that the endpoint answered. A gap between blocks can be normal on Genesis because blocks are produced on demand. Neither observation tells Studio whether the sequencer is waiting for transactions, the bridge delivered a transfer, or the validators and private servers are up.

Full Studio can read a small, local report from an authorized observer. The helper checks local files only. It does not contact nodes, read credentials, start monitoring, or control a service.

## Check the connection

Run these commands from the Studio checkout. The first checks the report in the active Studio data directory. The second validates a candidate export without saving it.

```sh
python3 -m studio.operator_feed
python3 -m studio.operator_feed --source /path/to/genesis-export.json
```

To import one fresh snapshot, explicitly add `--import`.

```sh
python3 -m studio.operator_feed --source /path/to/genesis-export.json --import
```

The default directory follows Studio's login service marker or falls back to the checkout's `.studio/`. Use `--data /path/to/data` to select an existing full Studio data directory. Standalone Organization has a separate store and no sampler. Keep the report out of that store.

A successful check means the file is fresh and valid. Read the individual statuses even if the command exits with zero. A report can contain a warning or say `unknown`. Missing, invalid and expired files return a nonzero exit code. The helper cannot establish that a running Studio instance is sampling the file.

## Export a summary

An observer may write the existing `operator-health.json` format directly, using an atomic replacement in the data directory. The file must be a regular file of at most 4 KiB. The sample time below is illustrative. Supply the original observation time in Unix seconds.

```json
{
  "chain_id": 57057,
  "observed_at": 1797300000,
  "sequencer": "idle",
  "bridge": "paused",
  "validators": "unknown"
}
```

- Supply only the services actually observed at that time. The supported fields are `sequencer`, `bridge`, `validators` and `servers`. Omit any unmeasured service.
- Use `healthy`, `degraded`, `paused`, `down` or `unknown`. Use `idle` only for the Genesis sequencer when the operator confirms it is waiting for a transaction.
- Export only Genesis testnet readings for chain ID 57057. Keep Gateway, mainnet, log text, hostnames, account data and credentials out of the file.
- Treat the observer as a trusted source. Studio validates the format and age. It cannot authenticate the observer or verify the identity of a process from a saved file.

## Use an existing sequencer pipeline export

If the authorized observer already records the Genesis sequencer's `/status/pipeline` response, it may supply that array under `sequencer_pipeline` instead of a `sequencer` status. Include the actual observation time and network ID from the observer. The component's last processed block time can be much older. An optional `txpool_status` holds the pending and queued counts from the same sample. This wrapper is for `--source` only, up to 64 KiB.

```json
{
  "chain_id": 57057,
  "observed_at": 1797300000,
  "sequencer_pipeline": [
    {"name": "block_executor", "state": "idle", "specific_state": "waiting_for_transaction"}
  ],
  "txpool_status": {"pending": "0x0", "queued": "0x0"}
}
```

The helper requires exactly one `block_executor`. Only the state pair shown above maps to `idle`. If supplied, both counts must be zero. Nonzero counts or other states produce `unknown`. Generic `idle` can also describe a configured block limit. The process liveness response alone says nothing about this state. Use the normalized summary for an independently observed outage.

Only the reduced summary reaches `operator-health.json`. Imports preserve the source time, replace the full summary atomically and leave the original export alone. Omitted services become unknown. A repeated snapshot cannot renew its timestamp. Older or conflicting reports are refused. Use a single writer for each Studio data directory.

## Interpret gaps

| What you see | What to check |
| --- | --- |
| No operator report connected | Check the selected data directory and whether an authorized observer has supplied a report. Public checks may still work. |
| No reading for a service | The file omits that service. Ask the observer to include a measured status or keep it unknown. |
| Operator reports unknown | The observer explicitly lacks a conclusion. An old public block or an empty queue alone cannot fill the gap. |
| Invalid or unreadable | Check the chain ID, Unix seconds, regular file type, size, JSON keys and allowed status values. The monitor can still use other valid service fields. The importer rejects invalid input before replacing the cache. |
| Expired | More than five minutes passed since observation. Obtain a new sample from the observer. Copying an old file cannot restore freshness. |
| File is fresh but Studio has no current checks | Verify the full Studio instance uses the same data directory and has monitoring enabled. Its normal cycle is about a minute. A stale public monitor snapshot stays stale even after a file import. |

Importing one file does not establish a continuous feed. An existing observer can replace the summary at each fresh observation. Repeated reads of one sample count once for alerts. An absent reading is a gap in coverage and does not trigger an operator outage alert.
