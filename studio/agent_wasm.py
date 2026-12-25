"""Run a single pure tool in a short-lived WebAssembly process.

This file is also the trusted child entry point. Only the child loads the
compiler. No imports, WASI, callbacks or handles are available to the guest.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time


ABI = "studio.wasm.utf8.v1"
ENGINE = "51.0.0"
UNAVAILABLE = "Isolation unavailable. Install wasmtime==" + ENGINE + " on a supported worker."
TYPES = ("string", "integer", "boolean", "strings")
LIMITS = dict(input_bytes=32768, output_bytes=4096, memory_bytes=65536,
              fuel=5_000_000, wall_ms=3000, cases=6, source_bytes=24576)


class RunnerUnavailable(ValueError):
    """A requested guest could not start because its optional engine is absent."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def encode(value, kind, *, output=False):
    """Wire strings use raw UTF-8. All other types are canonical JSON."""
    if not ((kind == "string" and type(value) is str)
            or (kind == "integer" and type(value) is int and -(2**63) <= value < 2**63)
            or (kind == "boolean" and type(value) is bool)
            or (kind == "strings" and type(value) is list and len(value) <= 128
                and all(type(s) is str for s in value))):
        raise ValueError("The value does not satisfy the tool contract.")
    text = value if kind == "string" else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > LIMITS["output_bytes" if output else "input_bytes"]:
        raise ValueError("The value exceeds this tool's byte limit.")
    return text


def _execute(wasm, source, inputs):
    cfg = wasm.Config()
    cfg.parallel_compilation = False
    # Linux copy-on-write images can hit RLIMIT_FSIZE=0 before run().
    # Initialize data segments directly in each fresh one-page memory.
    cfg.memory_init_cow = False
    cfg.consume_fuel = True
    cfg.wasm_threads = False
    cfg.wasm_multi_memory = False
    cfg.wasm_memory64 = False
    cfg.wasm_gc = False
    cfg.wasm_relaxed_simd = False
    cfg.max_wasm_stack = 128 * 1024
    cfg.memory_reservation = LIMITS["memory_bytes"]
    cfg.memory_reservation_for_growth = 0
    cfg.memory_guard_size = 0
    engine = wasm.Engine(cfg)
    try:
        binary = wasm.wat2wasm(source)
        module = wasm.Module(engine, binary)
    except wasm.WasmtimeError:
        return {"error": "Invalid WebAssembly module."}
    exports = {item.name: item.type for item in module.exports}
    if module.imports:
        return {"error": "Imports are not allowed."}
    if (set(exports) != {"run", "memory"} or not isinstance(exports["memory"], wasm.MemoryType)
            or not isinstance(exports["run"], wasm.FuncType)
            or exports["memory"].limits.min != 1 or exports["memory"].limits.max != 1
            or exports["run"].params != [wasm.ValType.i32()]
            or exports["run"].results != [wasm.ValType.i32()]):
        return {"error": "Expected memory 1 1 and run(i32) -> i32."}
    cases = []
    for text in inputs:
        # A fresh Store prevents leaking the previous case through guest state.
        with wasm.Store(engine) as store:
            store.set_limits(memory_size=LIMITS["memory_bytes"], memories=1, instances=1,
                             table_elements=0, tables=0)
            store.set_fuel(LIMITS["fuel"])
            try:
                handles = wasm.Instance(store, module, []).exports(store)
                memory = handles["memory"]
                data = text.encode("utf-8")
                memory.write(store, data, 0)
                n = handles["run"](store, len(data))
                if not 0 <= n <= LIMITS["output_bytes"]:
                    result = {"error": "Invalid output length."}
                else:
                    result = {"text": memory.read(store, 32768, 32768+n).decode("utf-8")}
            except UnicodeError:
                result = {"error": "Output is not UTF-8."}
            except (wasm.Trap, wasm.WasmtimeError):
                result = {"error": "Tool trapped or exhausted its limits."}
            cases.append(dict(result, fuel=LIMITS["fuel"]-store.get_fuel()))
    return dict(cases=cases, module_sha256=hashlib.sha256(binary).hexdigest())


def _child():
    # Bound compiler resources as well as the per-instance Store. OS support
    # is mandatory. A missing limit or wrong engine fails closed in the parent.
    import resource
    # Darwin does not implement RLIMIT_AS. The Store cap and wasm stack
    # limit below are enforced on both systems. Linux also limits the JIT.
    if sys.platform not in ("linux", "darwin"):
        raise RuntimeError
    bounds = [(resource.RLIMIT_CPU, 2), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0)]
    if sys.platform == "linux":
        bounds.append((resource.RLIMIT_AS, 512 * 1024**2))
    for kind, cap in bounds:
        resource.setrlimit(kind, (cap, cap))
    sys.path.append(sys.argv[1])
    from importlib.metadata import version
    if version("wasmtime") != ENGINE:
        raise RuntimeError
    import wasmtime
    request = json.loads(sys.stdin.buffer.read(1_500_000))
    result = _execute(wasmtime, request["source"], request["inputs"])
    sys.stdout.write(canonical(result))


def engine_path():
    """Locate the optional engine without importing it in the parent."""
    try:
        spec = importlib.util.find_spec("wasmtime")
        if spec and spec.origin:
            return str(Path(spec.origin).resolve().parent.parent)
    except (OSError, ValueError, ImportError):
        pass


def run(source, contract, inputs, *, defer_unavailable=False):
    """Return checked results and total wall time including compile and IPC."""
    start = time.perf_counter_ns()
    if (type(source) is not str or not source.lstrip().startswith("(module")
            or len(source.encode()) > LIMITS["source_bytes"]
            or not 1 <= len(inputs) <= LIMITS["cases"]):
        raise ValueError("Give a bounded WebAssembly text module and one to six inputs.")
    wire = [encode(value, contract["input"]) for value in inputs]
    error = UNAVAILABLE
    result = {}
    # Check only at the actual launch boundary. An earlier independent
    # lookup can become stale before this decision. Once a child is attempted,
    # its failure remains a result, not an unstarted execution.
    path = engine_path()
    if defer_unavailable and not path:
        raise RunnerUnavailable(UNAVAILABLE)
    try:
        if path:
            cmd = [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), path]
            from . import agent_activity
            with agent_activity.working():
                proc = subprocess.run(cmd, cwd="/", env={}, close_fds=True, check=True,
                                      input=canonical(dict(source=source, inputs=wire)).encode("ascii"),
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      timeout=LIMITS["wall_ms"] / 1000)
            if len(proc.stdout) <= 200000:
                result = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        error = "Isolated tool exceeded the wall deadline."
    except (OSError, ValueError, ImportError, subprocess.SubprocessError):
        pass
    rows = result.get("cases", [])
    if len(rows) != len(inputs):
        rows = [{"error": result.get("error", error)} for _ in inputs]
    for row in rows:
        if "text" in row:
            text = row.pop("text")
            try:
                kind = contract["output"]
                value = text if kind == "string" else json.loads(text)
                encode(value, kind, output=True)
                row["value"] = value
            except (ValueError, RecursionError):
                row["error"] = "Output does not satisfy the contract."
    return dict(cases=rows, module_sha256=result.get("module_sha256", ""),
                elapsed_ns=time.perf_counter_ns()-start)


if __name__ == "__main__":
    _child()
