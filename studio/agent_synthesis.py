"""Local programming by example for text tools.

Induce a sequence of literal and slice instructions from demonstrations,
then compile it. No application vocabulary, fixed delimiters or precompiled
module is part of the learner.
"""
from os.path import commonprefix
import re

from . import agent_wasm as wasm


OPENER = r"""["'\s]*[=:({\[<]["'\s]*"""
LABEL = r"(?<![\w.-])([\w.-]{1,64})" + OPENER


def _slice(sources, values, fields=()):
    """Construct two byte predicates that agree on every demonstration."""
    if len(set(values)) < 2 or not all(values):
        return None
    if any(s.count(v) != 1 for s, v in zip(sources, values)):
        return None
    pairs = [s.split(v) for s, v in zip(sources, values)]
    # A neighboring variable can coincidentally have a common prefix or
    # suffix. Never learn that fragment as part of a field delimiter.
    heads, tails = [], []
    for i, (head, tail) in enumerate(pairs):
        for field in fields:
            other = field[i]
            if field == values or not other or sources[i].count(other) != 1:
                continue
            head = head.rsplit(other, 1)[-1]
            tail = tail.split(other, 1)[0]
        heads.append(head[-32:][::-1])
        tails.append(tail[:8])
    left = commonprefix(heads)[::-1]
    right = commonprefix(tails)
    if (not left and any(a for a, _ in pairs)) or (not right and any(b for _, b in pairs)):
        return None
    if any((left and left in a[:-len(left)]) or (right and right in v)
           for (a, _), v in zip(pairs, values)):
        return None
    return left, right


def _induce(sources, targets):
    if bounds := _slice(sources, targets):
        return [bounds], [targets[0]], targets[0]
    parts = [re.findall(r"[\w./-]+|[^\w./-]+", t) for t in targets]
    if len(parts[0]) > 32 or any(len(p) != len(parts[0]) for p in parts):
        raise ValueError("Use comparable example outputs or author WebAssembly directly.")
    program = []
    variation = None
    columns = list(zip(*parts))
    fields = [column for column in columns if len(set(column)) > 1]
    for column in columns:
        if len(set(column)) == 1:
            program.append(column[0])
        elif bounds := _slice(sources, column, fields):
            variation = column[0]
            program.append(bounds)
        else:
            raise ValueError("Cannot infer this field. Give distinct examples with stable boundaries.")
    if not variation:
        raise ValueError("At least two example outputs must differ.")
    return program, parts[0], variation


def _seek(symbol, token, *, field=False):
    """Emit comparisons for this learned boundary, with no external library."""
    data = token.encode()
    probes = []
    for i, c in enumerate(data):
        probes.append(f'(br_if $miss (i32.ne (i32.load8_u offset={i} (local.get $p)) (i32.const {c})))')
    if field:
        # A qualified key is a distinct field. Inspect the previous byte only
        # on a literal match and never read before the start of the buffer.
        probes.append("""(if (local.get $p) (then
    (local.set $prev (i32.load8_u (i32.sub (local.get $p) (i32.const 1))))
    (br_if $miss (i32.le_u (i32.sub (local.get $prev) (i32.const 48)) (i32.const 9)))
    (br_if $miss (i32.le_u (i32.sub (i32.or (local.get $prev) (i32.const 32)) (i32.const 97)) (i32.const 25)))
    (br_if $miss (i32.eq (local.get $prev) (i32.const 95)))
    (br_if $miss (i32.le_u (i32.sub (local.get $prev) (i32.const 45)) (i32.const 1)))
    (br_if $miss (i32.ge_u (local.get $prev) (i32.const 128)))))""")
    local = " (local $prev i32)" if field else ""
    return f"""(func {symbol} (param $p i32) (param $n i32) (result i32){local}
 (loop $next
  (if (i32.gt_u (i32.add (local.get $p) (i32.const {len(data)})) (local.get $n)) (then unreachable))
  (block $miss
   {' '.join(probes)}
   (return (local.get $p)))
  (local.set $p (i32.add (local.get $p) (i32.const 1)))
  (br $next))
 unreachable)"""


def _compile(program, *, field=False):
    routines, code = [], ["(local.set $w (i32.const 32768))"]
    for step in program:
        if isinstance(step, str):
            for byte in step.encode():
                code.append(f"(i32.store8 (local.get $w) (i32.const {byte}))")
                code.append("(local.set $w (i32.add (local.get $w) (i32.const 1)))")
            continue
        left, right = step
        if left:
            symbol = f"$s{len(routines)}"
            routines.append(_seek(symbol, left, field=field))
            code.append(f"(local.set $a (i32.add (call {symbol} (i32.const 0) (local.get $n)) "
                        f"(i32.const {len(left.encode())})))")
        else:
            code.append("(local.set $a (i32.const 0))")
        end = "(local.get $n)"
        if right:
            symbol = f"$s{len(routines)}"
            routines.append(_seek(symbol, right))
            end = f"(call {symbol} (local.get $a) (local.get $n))"
        code.extend((f"(local.set $size (i32.sub {end} (local.get $a)))",
                     "(memory.copy (local.get $w) (local.get $a) (local.get $size))",
                     "(local.set $w (i32.add (local.get $w) (local.get $size)))"))
    return "\n".join(['(module (memory (export "memory") 1 1)', *routines,
                      '(func (export "run") (param $n i32) (result i32)',
                      '(local $a i32) (local $size i32) (local $w i32)', *code,
                      '(i32.sub (local.get $w) (i32.const 32768))))'])


def _field(program):
    return (len(program) == 1 and isinstance(program[0], tuple)
            and re.fullmatch(LABEL, program[0][0]) is not None)


def reader(manifest):
    """Reveal just a field and its scope, derived from a verified single-slice program."""
    if manifest["contract"] != {"input": "string", "output": "string"}:
        return
    tests = manifest["tests"]
    bounds = _slice([t["input"] for t in tests], [t["output"] for t in tests])
    if not bounds or not (match := re.search(LABEL + "$", bounds[0])):
        return
    # A transfer can have any origin or public title. Neither the declared
    # purpose nor coincidentally matching examples establish the executable.
    field = _field([bounds])
    if manifest["source"] != _compile([bounds], field=field):
        if not field or manifest["source"] != _compile([bounds]):
            return
        field = False
    return dict(version=1, scope="record", field=match[1], bounded=field or match.start() > 0)


def proposal(name, examples, *, purpose=None):
    """Generate a new module and a deterministic variation test, offline."""
    if type(examples) is not list or not 2 <= len(examples) < wasm.LIMITS["cases"]:
        raise ValueError("Give two to five labelled examples.")
    sources, targets = [], []
    for case in examples:
        if type(case) is not dict or set(case) != {"input", "output"}:
            raise ValueError("Use input and output pairs.")
        sources.append(wasm.encode(case["input"], "string"))
        targets.append(wasm.encode(case["output"], "string", output=True))
    program, tokens, variable = _induce(sources, targets)
    marker = "probe" + wasm.digest(examples)[:8]
    extra = dict(input=sources[0].replace(variable, marker, 1),
                 output="".join(marker if t == variable else t for t in tokens))
    return dict(name=name, purpose=purpose or f"Extract {name} from text",
                source=_compile(program, field=_field(program)), capabilities=[], dependencies=[],
                contract=dict(input="string", output="string"), tests=[*examples, extra])
