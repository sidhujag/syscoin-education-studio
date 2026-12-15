"""Check an authorized local Genesis operator export. Only --import writes a Studio report."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import time

from . import credentials, operations as ops
from .operations import OperatorReportError


def _count(value):
    if type(value) is int and 0 <= value < 2**64:
        return value
    if isinstance(value, str) and re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]{0,15})", value):
        return int(value, 16)
    raise OperatorReportError("Use nonnegative transaction counts in txpool_status.")


def _sequencer(report):
    """Reduce an exported Genesis sequencer /status/pipeline snapshot in memory."""
    if "sequencer" in report:
        raise OperatorReportError("Supply sequencer or sequencer_pipeline, not both.")
    pipeline = report.pop("sequencer_pipeline")
    if not isinstance(pipeline, list) or not all(isinstance(row, dict) for row in pipeline):
        raise OperatorReportError("Export the sequencer pipeline as an array of component records.")
    if any(row.get("name") == "external_node_command_source" for row in pipeline):
        raise OperatorReportError("An external node cannot supply the sequencer pipeline.")
    executors = [row for row in pipeline if row.get("name") == "block_executor"]
    if len(executors) != 1 or any(type(executors[0].get(key)) is not str for key in ("state", "specific_state")):
        raise OperatorReportError("Include exactly one block_executor with state and specific_state.")
    executor = executors[0]
    idle = executor["state"] == "idle" and executor["specific_state"] == "waiting_for_transaction"
    if "txpool_status" in report:
        pool = report.pop("txpool_status")
        if not isinstance(pool, dict) or set(pool) != {"pending", "queued"}:
            raise OperatorReportError("Include both pending and queued counts in txpool_status.")
        if _count(pool["pending"]) + _count(pool["queued"]):
            return "unknown", "Transaction counts are nonzero. Idle is unconfirmed."
    # Several other executor states are also labelled idle, including a configured halt.
    if idle:
        return "idle", ""
    return "unknown", "This pipeline state alone cannot confirm idle or sequencer health."


def read_export(file, now, *, source=False):
    report = ops._operator_json(file, limit=65536 if source else 4096)
    note = ""
    if source and "sequencer_pipeline" in report:
        report["sequencer"], note = _sequencer(report)
    readings = ops._operator_readings(report, now)
    supplied = report.keys() & ops.OPERATOR.keys()
    if not supplied:
        raise OperatorReportError("No operator readings supplied. Include at least one observed service.")
    for key in ops.OPERATOR:
        if key in supplied and readings[key]["observed_at"] is None:
            raise OperatorReportError(f"Invalid {key} status. Check the allowed values in docs/operator-feed.md.")
    return report, readings, note


def _studio_folder(data):
    if (data / "organization.sqlite").exists():
        raise OperatorReportError("Choose the full Studio data directory. Standalone Organization has no sampler.")
    return data


def _save(data, report):
    """Serialize CLI imports and replace only the normalized cache, never a source."""
    target = data / ops.OPERATOR_FILE
    fd = os.open(data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = int(time.time())
        if not 0 <= now - report["observed_at"] <= ops.REPORT_TTL:
            raise OperatorReportError("The export is no longer current. Obtain a fresh observation.")
        try:
            current = ops._operator_json(target)
            ops._operator_readings(current, now)
        except FileNotFoundError:
            current = None
        except OperatorReportError as error:
            raise OperatorReportError(f"Check the installed report before importing. {error}") from None
        if current is not None:
            if current == report:
                return "Already imported. The original observation time is unchanged."
            if current["observed_at"] >= report["observed_at"]:
                raise OperatorReportError("A newer or conflicting report is already present. Check the observer.")
        with tempfile.NamedTemporaryFile(dir=data, mode="w", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(report, stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
    finally:
        os.close(fd)
    return "Saved operator-health.json. An enabled Studio monitor reads it on its next cycle."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--data", type=Path, help="Existing full Studio data directory (defaults to the active one).")
    parser.add_argument("--source", type=Path, help="Check a local export instead of the installed report.")
    parser.add_argument("--import", dest="save", action="store_true",
                        help="Atomically replace the Studio report with this fresh, validated --source export.")
    args = parser.parse_args(argv)
    if args.save and not args.source:
        parser.error("--import requires --source FILE")
    try:
        now = int(time.time())
        file = args.source or _studio_folder(args.data or credentials.default_data()) / ops.OPERATOR_FILE
        report, readings, note = read_export(file, now, source=bool(args.source))
        at = report["observed_at"]
        stamp = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        print(f"Genesis testnet operator sample from {stamp} ({now - at}s ago).")
        for key, reading in readings.items():
            print(f"{key} — {reading['detail']}")
        if now - at > ops.REPORT_TTL:
            print("Expired. Request a fresh observation. Copying the file cannot renew it.")
            return 1
        if note:
            print(note)
        if args.save:
            print(_save(_studio_folder(args.data or credentials.default_data()), report))
        elif args.source:
            print("Checked only. Add --import to save this snapshot in Studio.")
        else:
            print("File check only. Public RPC replies cannot verify private services.")
        return 0
    except FileNotFoundError:
        if args.source:
            print("Missing local export or Studio data directory. Verify --source and --data.")
        else:
            print("No operator report connected. Check --data or import a fresh operator-health.json snapshot.")
    except OperatorReportError as error:
        print(error)
    except (OSError, UnicodeError):
        print("Cannot access the Studio data directory. Check permissions and retry after any other import.")
    print("No report written. See docs/operator-feed.md.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
