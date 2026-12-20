"""Bounded, offline analysis of JSON. Programs are interpreted as data in a fresh child."""
import ast
import json
import math
import operator
import os
import subprocess
import sys
import tempfile


LANGUAGE = (
    "Pure Python subset (9000 chars). Input is JSON variable data (32 KiB). Use simple assignments "
    "then one final return of JSON (3000 chars). Use numbers, strings, booleans, None, lists, "
    "dicts with literal string keys, indexing, slices, numeric + - * / // % ** (integer power -16..16), "
    "string +, scalar comparisons, in, and/or/not, a if condition else b, single-loop list "
    "comprehensions or generators with optional if. Positional calls only: len, range, sum, min, max, sorted, "
    "abs, round, int, float, str, any, all. No imports, attributes, mutation, definitions or I/O. Example:\n"
    "rows = data['items']\n"
    "return {'labels': [r['name'] for r in rows], 'values': [r['height'] for r in rows]}"
)
_SOURCE = 9000
_DATA = 32 * 1024
_OUTPUT = 3000
_REQUEST = _SOURCE * 6 + _DATA + 8
_REPLY = 16 * 1024
_STEPS = 100_000
_ITEMS = 16_384
_BITS = 256
_MEMORY = 128 * 1024 * 1024
_NUMBERS = (int, float, bool)
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
               ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
               ast.Pow: operator.pow}
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
            ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}
_AGGREGATE = {"sum": sum, "min": min, "max": max, "sorted": sorted, "any": any, "all": all}


class _Invalid(Exception):
    """Only fixed, public explanations reach the caller."""


def _error(message):
    return {"ok": False, "output": message}


def _scalar(value):
    if type(value) is int and value.bit_length() > _BITS:
        raise _Invalid("Use integers up to 256 bits.")
    if type(value) is float and not math.isfinite(value):
        raise _Invalid("Use finite numbers.")
    if type(value) not in _NUMBERS and type(value) is not str and value is not None:
        raise _Invalid("Expected a JSON scalar.")
    return value


def _input_size(value, left=_DATA, depth=0):
    # Count before encoding, including repeated references. Never build a huge JSON request.
    if left <= 0 or depth > 48:
        raise _Invalid("Use at most 32 KiB of JSON input and 48 levels of nesting.")
    left -= 1
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise _Invalid("Use string keys for JSON objects.")
            left = _input_size(item, left - len(key), depth + 1)
    elif type(value) is list:
        for item in value:
            left = _input_size(item, left, depth + 1)
    elif type(_scalar(value)) is str:
        left -= len(value)
    if left < 0:
        raise _Invalid("Use at most 32 KiB of JSON input.")
    return left


def _encode(value, limit):
    # Shared sublists may be referenced many times. Stop encoding at the output limit.
    chunks = []
    for chunk in json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":")).iterencode(value):
        limit -= len(chunk)
        if limit < 0:
            raise _Invalid("Return a smaller summary (3000 JSON characters maximum).")
        chunks.append(chunk)
    return "".join(chunks)


def _check_memory():
    import resource
    scale = 1 if sys.platform == "darwin" else 1024
    if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale <= _MEMORY:
        return
    # On Linux ru_maxrss can include the parent's high-water mark before
    # exec. With the hard address-space ceiling in force, check the peak
    # of this executable's own memory map. Missing evidence fails closed.
    if sys.platform == "linux" and 0 < resource.getrlimit(resource.RLIMIT_AS)[1] <= _MEMORY:
        try:
            with open("/proc/self/status", "rb") as status:
                for line in status:
                    if line.startswith(b"VmHWM:"):
                        _, amount, unit = line.split()
                        if unit == b"kB" and 0 < int(amount) * 1024 <= _MEMORY:
                            return
                        break
        except (OSError, ValueError):
            pass
    raise _Invalid("Analysis exceeded the memory limit. Use a smaller sample.")


class _Program:
    """Only the operations below exist. No Python globals, bytecode or host objects."""

    def __init__(self, data):
        self.scope = {"data": data}
        self.left = _STEPS
        self.next_check = _STEPS

    def spend(self, cost=1):
        self.left -= cost
        if self.left < 0:
            raise _Invalid("Analysis exceeded the work limit. Use a smaller sample.")
        if self.left <= self.next_check:
            _check_memory()
            self.next_check = self.left - 1024

    def sequence(self, values):
        if type(values) not in (list, str, dict) or len(values) > _ITEMS:
            raise _Invalid("Use a list, string or object with at most 16384 entries.")
        self.spend(len(values))
        return values

    def call(self, name, args):
        if name == "len" and len(args) == 1 and type(args[0]) in (list, dict, str):
            return len(args[0])
        if name == "range" and 1 <= len(args) <= 3 and all(type(v) is int for v in args):
            values = range(*args)
            if len(values) > _ITEMS:
                raise _Invalid("Use a range with at most 16384 entries.")
            self.spend(len(values))
            return list(values)
        if name in _AGGREGATE and args:
            if len(args) == 1:
                items = self.sequence(args[0])
            elif name in ("min", "max"):
                items = args
            else:
                raise _Invalid("Pass a single list to this aggregation.")
            for item in items:
                if type(_scalar(item)) is str:
                    self.spend(len(item))
            result = _AGGREGATE[name](items)
            return result if name == "sorted" else _scalar(result)
        if name == "round" and len(args) in (1, 2) and type(args[0]) in _NUMBERS:
            if len(args) == 2 and (type(args[1]) is not int or abs(args[1]) > 16):
                raise _Invalid("Use at most 16 places for rounding.")
            return _scalar(round(*args))
        if name in ("abs", "int", "float", "str") and len(args) == 1:
            value = _scalar(args[0])
            if type(value) is str:
                self.spend(len(value))
            return _scalar({"abs": abs, "int": int, "float": float, "str": str}[name](value))
        raise _Invalid("Use only the listed analysis functions with positional arguments.")

    def compare(self, op, left, right):
        _scalar(left)
        if op in (ast.In, ast.NotIn):
            self.sequence(right)
            return (left in right) == (op is ast.In)
        _scalar(right)
        if op in (ast.Is, ast.IsNot) and right is None:
            return (left is None) == (op is ast.Is)
        if op in _COMPARE:
            return _COMPARE[op](left, right)
        raise _Invalid("Unsupported comparison.")

    def expression(self, node):
        self.spend()
        if isinstance(node, ast.Constant):
            return _scalar(node.value)
        if isinstance(node, ast.Name) and node.id in self.scope:
            return self.scope[node.id]
        if isinstance(node, ast.List):
            return [self.expression(v) for v in node.elts]
        if isinstance(node, ast.Dict) and all(isinstance(k, ast.Constant) and type(k.value) is str for k in node.keys):
            return {k.value: self.expression(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.Subscript):
            value = self.expression(node.value)
            if isinstance(node.slice, ast.Slice) and type(value) in (list, str):
                self.sequence(value)
                return value[slice(*(None if part is None else self.expression(part)
                                     for part in (node.slice.lower, node.slice.upper, node.slice.step)))]
            index = self.expression(node.slice)
            if ((type(value) in (list, str) and type(index) is int) or
                    (type(value) is dict and type(index) is str)):
                return value[index]
        if isinstance(node, ast.IfExp):
            return self.expression(node.body if self.expression(node.test) else node.orelse)
        if isinstance(node, ast.BoolOp):
            for part in node.values:
                result = self.expression(part)
                if bool(result) == isinstance(node.op, ast.Or):
                    break
            return result
        if isinstance(node, ast.UnaryOp):
            value = self.expression(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if type(value) in _NUMBERS and type(node.op) in (ast.UAdd, ast.USub):
                return -value if isinstance(node.op, ast.USub) else +value
        if isinstance(node, ast.Compare):
            left = self.expression(node.left)
            for op, part in zip(node.ops, node.comparators):
                right = self.expression(part)
                if not self.compare(type(op), left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
            left, right = self.expression(node.left), self.expression(node.right)
            if isinstance(node.op, ast.Add) and type(left) is type(right) is str:
                self.spend(len(left) + len(right))
                return left + right
            if type(left) in _NUMBERS and type(right) in _NUMBERS:
                if isinstance(node.op, ast.Pow) and (type(right) is not int or abs(right) > 16):
                    raise _Invalid("Use an integer exponent between -16 and 16.")
                return _scalar(_ARITHMETIC[type(node.op)](left, right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            return self.call(node.func.id, [self.expression(v) for v in node.args])
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)) and len(node.generators) == 1:
            loop = node.generators[0]
            if not loop.is_async and isinstance(loop.target, ast.Name):
                values = self.sequence(self.expression(loop.iter))
                name = loop.target.id
                previous = self.scope.get(name)
                present = name in self.scope
                result = []
                for value in values:
                    self.scope[name] = value
                    if all(self.expression(test) for test in loop.ifs):
                        result.append(self.expression(node.elt))
                if present:
                    self.scope[name] = previous
                else:
                    self.scope.pop(name, None)
                return result
        raise _Invalid("Unsupported expression. Use the analysis subset and data['field'] for input.")

    def compute(self, source):
        tree = ast.parse(source)
        if sum(1 for _ in ast.walk(tree)) > 1800:
            raise _Invalid("Use a smaller program.")
        if not tree.body or not isinstance(tree.body[-1], ast.Return) or tree.body[-1].value is None:
            raise _Invalid("End the analysis with return and a JSON value.")
        for line in tree.body[:-1]:
            if not isinstance(line, ast.Assign) or len(line.targets) != 1 or not isinstance(line.targets[0], ast.Name):
                raise _Invalid("Use simple assignments before the final return.")
            self.scope[line.targets[0].id] = self.expression(line.value)
        return self.expression(tree.body[-1].value)


def _worker():
    import resource
    import signal

    # No file output. The step, scalar and collection budgets apply on both platforms.
    # Darwin aliases RLIMIT_AS to RSS, so it is not a reliable address-space ceiling.
    limits = [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CPU, 1)]
    if sys.platform == "linux":
        limits.append((resource.RLIMIT_AS, _MEMORY))
    try:
        for kind, maximum in limits:
            hard = resource.getrlimit(kind)[1]
            n = maximum if hard == resource.RLIM_INFINITY else min(hard, maximum)
            resource.setrlimit(kind, (n, n))
        signal.setitimer(signal.ITIMER_REAL, 1.5)
    except (ValueError, OSError):
        return _error("Local analysis resource limits unavailable.")
    request = sys.stdin.buffer.read(_REQUEST + 1)
    if len(request) > _REQUEST:
        raise _Invalid("Analysis request too large.")
    source, data = json.loads(request)
    if type(source) is not str or len(source) > _SOURCE:
        raise _Invalid("Use at most 9000 characters of source.")
    _check_memory()
    value = _Program(data).compute(source)
    _check_memory()
    return {"ok": True, "output": _encode(value, _OUTPUT)}


def _child():
    try:
        reply = _worker()
    except _Invalid as error:
        reply = _error(str(error))
    except SyntaxError as error:
        reply = _error(f"Invalid analysis syntax on line {error.lineno or 1}.")
    except ZeroDivisionError:
        reply = _error("Division by zero. Check for a zero denominator in the arithmetic.")
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
        reply = _error("Check input fields, numeric types, indexes and arithmetic.")
    except (RecursionError, MemoryError):
        reply = _error("Use a smaller or less deeply nested analysis.")
    try:
        encoded = json.dumps(reply, ensure_ascii=False).encode("utf-8")
    except UnicodeError:
        encoded = json.dumps(_error("Use valid Unicode text.")).encode("utf-8")
    if len(encoded) <= _REPLY:
        sys.stdout.buffer.write(encoded)


def run(source, data):
    """Run one isolated computation. A successful output is a complete JSON string."""
    if sys.platform not in ("darwin", "linux") or not sys.executable:
        return _error("Local analysis is unavailable on this system.")
    if type(source) is not str or len(source) > _SOURCE or not source.strip():
        return _error("Supply an analysis between 1 and 9000 characters.")
    try:
        _input_size(data)
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > _DATA:
            return _error("Use at most 32 KiB of JSON input.")
        request = b"[" + json.dumps(source, ensure_ascii=False).encode("utf-8") + b"," + raw + b"]"
    except _Invalid as error:
        return _error(str(error))
    except (TypeError, ValueError, RecursionError, OverflowError):
        return _error("Supply valid JSON input and text.")
    try:
        with tempfile.TemporaryDirectory(prefix="studio-analysis-") as directory:
            child = subprocess.run([sys.executable, "-I", "-S", "-B", os.path.abspath(__file__)],
                                   input=request, cwd=directory, env={}, close_fds=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2)
        if child.returncode < 0:
            return _error("Analysis stopped at a resource or time limit.")
        if child.returncode == 0 and len(child.stdout) <= _REPLY:
            reply = json.loads(child.stdout)
            if (type(reply) is dict and set(reply) == {"ok", "output"} and type(reply["ok"]) is bool and
                    type(reply["output"]) is str and len(reply["output"]) <= _OUTPUT):
                if reply["ok"]:
                    json.loads(reply["output"])  # A partial result must never count as a success.
                return reply
    except subprocess.TimeoutExpired:
        return _error("Analysis timed out.")
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return _error("Local analysis runtime unavailable.")


if __name__ == "__main__" and sys.flags.isolated and sys.flags.no_site:
    _child()
