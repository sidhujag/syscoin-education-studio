"""Local programming by example for text tools.

Induce a sequence of literal and slice instructions from demonstrations,
then compile it. No application vocabulary, fixed delimiters or precompiled
module is part of the learner.
"""
from hashlib import sha256
from itertools import groupby
from os.path import commonprefix
from unicodedata import category, name, normalize
import re

from . import agent_wasm as wasm


# Assignment and enclosure are independent ("field=[…]", "field: (…)").
_PART = r"[\w.-]"
KEY = rf"(?<!{_PART})({_PART}{{1,64}})"
BRACKET = r"[({\[<]"
OPENER = rf"""["'\s]*(?:[=:](?:\s*{BRACKET})?|{BRACKET})["'\s]*"""
LABEL = KEY + OPENER


PAIRS = {"[": "]", "(": ")", "{": "}", "<": ">", '"': '"', "'": "'"}


# A lexical view, never a substitute for the literal spelling in the source.
_PUNCTUATION = {"Pc": "_", "Pd": "-", "Pi": '"', "Pf": '"', "Ps": "[", "Pe": "]"}


def syntax(text, *, identifiers=False):
    """One code point per input character. Only use this view to locate tokens."""
    if text.isascii() and "'" not in text and '"' not in text:
        return text
    tokens, stack = [], []
    escaped = False
    for i, c in enumerate(text):
        normal = normalize("NFKC", c)
        joined = infix(text, i, normal)
        # An identifier cut depends only on its neighbours. When reading
        # fields, a paired quote can also open an attached value, but its
        # mate must belong to the same enclosing group.
        if not identifiers and not escaped and len(normal) == 1:
            if stack and not joined and _matches(stack[-1][1], normal):
                start, left = stack.pop()
                if category(left) == "Pi" and not re.match(r"\w", text[i+1:i+2]):
                    tokens[start] = '"'
            elif enclosure(normal) and (not joined or category(normal) == "Pi"):
                stack.append((i, normal))
        escaped = not escaped and normal == "\\"
        if joined:
            c = "_"
        elif not c.isascii():
            kind = category(c)
            if kind.startswith("M") or kind == "Cf":
                # A combining mark follows its base, whether a name or a symbol.
                c = "_" if tokens and re.match(_PART, tokens[-1]) else " "
            elif kind in _PUNCTUATION:
                c = _PUNCTUATION[kind]
            elif len(normal) == 1:
                c = normal
        tokens.append(c)
    return "".join(tokens)


def label(text, pattern=LABEL):
    """Locate on the syntax view and identify by the original spelling."""
    if hit := re.search(pattern + r"\Z", syntax(text)):
        return hit.start(), text[slice(*hit.span(1))]


def _field(text):
    return re.fullmatch(LABEL, syntax(text)) is not None


def _cuts_key(text, start, reader, identifiers):
    prose = reader and reader.get("fields") == [] and not reader.get("field_slot")
    part = r"\w" if prose else _PART
    return re.fullmatch(part + r"{2}", identifiers[start-1:start+1]) is not None


def cuts_key(text, start, reader=None):
    """A prose delimiter needs a whole word. Field and row names need a whole identifier."""
    return 0 < start < len(text) and _cuts_key(text, start, reader, syntax(text, identifiers=True))


def infix(text, i, c):
    """A quote between word characters joins a token in every view of the source."""
    if len(c) != 1 or c not in ("'", '"') and category(c) not in ("Pi", "Pf"):
        return False
    return 0 < i < len(text)-1 and all(
        ch.isalnum() or category(ch) in ("Pc", "Cf") or category(ch).startswith("M")
        for ch in (text[i-1], text[i+1]))


def delimiter(text, i, tokens=None):
    """Keep original offsets and distinguish punctuation from word characters."""
    c = normalize("NFKC", text[i])
    if len(c) == 1 and (not 0 < i < len(text)-1 or (tokens or syntax(text))[i] != "_"):
        return c


def enclosure(c):
    return c in PAIRS or c and category(c) in ("Pi", "Ps")


def quoted(c):
    return c in ("'", '"') or category(c) == "Pi"


def closing(c):
    return c in PAIRS.values() or c and category(c) in ("Pf", "Pe")


def _matches(left, right):
    if left in PAIRS:
        return PAIRS[left] == right
    # Unicode categories tell us the direction but not which pair this is.
    return closing(right) and name(left).replace("LEFT", "RIGHT") == name(right)


def closing_offset(text, start, opening, tokens=None):
    """Find the matching end of a delimited field, including nested metadata."""
    tokens = tokens if tokens is not None else syntax(text)
    stack = [opening]
    escaped = False
    for i in range(start, len(text)):
        left = stack[-1]
        in_quote = quoted(left)
        c = delimiter(text, i, tokens)
        if escaped:
            escaped = False
        elif c == "\\" and in_quote:
            escaped = True
        elif _matches(left, c):
            if in_quote and i+1 < len(text) and re.match(r"\w", text[i+1]):
                return -1
            stack.pop()
            if not stack:
                return i
        elif enclosure(c) and (not in_quote or category(left) == category(c) == "Pi"):
            if not (c in ("'", '"') and i and re.match(r"\w", text[i-1])):
                stack.append(c)
    return -1


def paired(left, right=None):
    """Compare the original delimiters using the record scanner's pairing rule."""
    token = left.rstrip()
    if not token or not enclosure(opening := delimiter(token, len(token)-1)):
        return False
    return right is None or len(right) == 1 and _matches(opening, delimiter(right, 0))


def enclosed_field(left, right=None):
    return bool(label(left) and paired(left, right))


def _end(left, right):
    """Keep the demonstrated closing character, without any following context."""
    tail = right.lstrip()
    if paired(left, tail[:1]):
        return right[:len(right) - len(tail) + 1]
    return right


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
        heads.append(head[::-1])
        tails.append(tail[:8])
    left = commonprefix(heads)[::-1]
    # A bounded delimiter must not start partway through a field name.
    # Keep the compact context for other kinds of text extraction.
    if len(left) > 32:
        marker = label(left)
        left = left[marker[0]:] if marker and marker[0] < len(left) - 32 else left[-32:]
    right = _end(left, commonprefix(tails))
    # A common substring is not necessarily a common token. Do not
    # teach partial words from the varying context as delimiters.
    if left and any(re.search(r"\w\Z", a[:-len(left)]) for a, _ in pairs):
        left = re.sub(r"^\w+", "", left)
    if right and any(re.match(r"\w", b[len(right):]) for _, b in pairs):
        right = re.sub(r"\w+$", "", right)
    # An excerpt can begin or end at its delimiter. Its exterior layout
    # is not part of that token. Keep whitespace-only delimiters intact.
    left, right = left.lstrip() or left, right.rstrip() or right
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
    if (any(len(p) != len(parts[0]) for p in parts)
            and any(category(c).startswith("M") for t in targets for c in t)):
        # Preserve the original successful induction (and existing compiled
        # artifacts). Only reconsider unequal token counts, which would
        # otherwise be rejected; combining marks can belong to a word.
        def word(c):
            return c.isalnum() or c in "_./-" or category(c).startswith("M")
        parts = [["".join(group) for _, group in groupby(t, key=word)] for t in targets]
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


_RUN = '(func (export "run") (param $n i32) (result i32)'

# Match structural delimiters first, then trim demonstrated whitespace
# within those bounds. Never seek padding across a closing delimiter.
def _space_width():
    """Emit one UTF-8 White_Space predicate for both edges of a slice."""
    lines = ["(func $padding (param $p i32) (param $size i32) (param $back i32) (result i32)",
             " (local $v i32)"]
    # For the trailing edge p is one past the end. Only peek inside
    # the selected value, at the start or at p minus the encoded width.
    groups = (" \t\n\v\f\r", "\u0085\u00a0",
              "\u1680"+''.join(map(chr, range(0x2000, 0x200b)))+"\u2028\u2029\u202f\u205f\u3000")
    for width, group in enumerate(groups, 1):
        address = f"(i32.sub (local.get $p) (i32.mul (local.get $back) (i32.const {width})))"
        if width == 3:
            # The input and output halves share a single 64 KiB page.
            value = f"(i32.and (i32.load {address}) (i32.const 16777215))"
        else:
            value = f"(i32.load{8*width}_u {address})"
        lines.append(f" (if (i32.ge_u (local.get $size) (i32.const {width})) (then (local.set $v {value})")
        for char in group:
            encoded = int.from_bytes(char.encode(), "little")
            lines.append(f"  (if (i32.eq (local.get $v) (i32.const {encoded})) (then (return (i32.const {width}))))")
        lines.append(" ))")
    return "\n".join(lines + [" (i32.const 0))"])


_TRIM_LEFT = """(block $started
 (loop $leading
  (local.set $last (call $padding (local.get $a) (local.get $size) (i32.const 0)))
  (br_if $started (i32.eqz (local.get $last)))
  (local.set $a (i32.add (local.get $a) (local.get $last)))
  (local.set $size (i32.sub (local.get $size) (local.get $last)))
  (br $leading)))"""
_TRIM = """(block $trimmed
 (loop $trim
  (local.set $last (call $padding (i32.add (local.get $a) (local.get $size)) (local.get $size) (i32.const 1)))
  (br_if $trimmed (i32.eqz (local.get $last)))
  (local.set $size (i32.sub (local.get $size) (local.get $last)))
  (br $trim)))"""


def _padded(left, right):
    return (left != left.rstrip() or right != right.lstrip()) and enclosed_field(left, right.lstrip())


def _bounds(left, right):
    return (left.rstrip(), right.lstrip()) if _padded(left, right) else (left, right)


def _compile(program, *, field=False):
    routines, code = [], ["(local.set $w (i32.const 32768))"]
    for step in program:
        if isinstance(step, str):
            for byte in step.encode():
                code.append(f"(i32.store8 (local.get $w) (i32.const {byte}))")
                code.append("(local.set $w (i32.add (local.get $w) (i32.const 1)))")
            continue
        left, right = _bounds(*step)
        leading, trailing = left != step[0], right != step[1]
        if left:
            symbol = f"$s{len(routines)}"
            routines.append(_seek(symbol, left, field=field and _field(left)))
            code.append(f"(local.set $a (i32.add (call {symbol} (i32.const 0) (local.get $n)) "
                        f"(i32.const {len(left.encode())})))")
        else:
            code.append("(local.set $a (i32.const 0))")
        end = "(local.get $n)"
        if right:
            symbol = f"$s{len(routines)}"
            routines.append(_seek(symbol, right))
            end = f"(call {symbol} (local.get $a) (local.get $n))"
        code.append(f"(local.set $size (i32.sub {end} (local.get $a)))")
        if leading:
            code.append(_TRIM_LEFT)
        if trailing:
            code.append(_TRIM)
        code.extend(("(memory.copy (local.get $w) (local.get $a) (local.get $size))",
                     "(local.set $w (i32.add (local.get $w) (local.get $size)))"))
    if _TRIM_LEFT in code or _TRIM in code:
        routines.insert(0, _space_width())
    return "\n".join(['(module (memory (export "memory") 1 1)', *routines,
                      _RUN,
                      '(local $a i32) (local $size i32) (local $w i32)' +
                      (' (local $last i32)' if _TRIM in code or _TRIM_LEFT in code else ''), *code,
                      '(i32.sub (local.get $w) (i32.const 32768))))'])


def _probe(examples):
    return "probe" + wasm.digest(examples)[:8]


def has_probe(tests):
    """A generated variation test travels with the artifact through import."""
    return len(tests) >= 3 and isinstance(tests[-1]["input"], str) and _probe(tests[:-1]) in tests[-1]["input"]


def _fork_program(source):
    """Recover a candidate slice program when the original examples are private.

    A recipient's checks can have different separators or constant columns.
    Read only the literal bytes and slice boundaries emitted by _compile.
    The caller checks the whole module byte for byte before using the result.
    """
    helpers, marker, body = source.partition(_RUN)
    if not marker or "\n(func $s" not in helpers:
        return []
    program, literal = [], bytearray()
    try:
        tokens = iter(helpers.split("\n(func $s")[1:])
        def delimiter(line):
            if "(call $s" not in line:
                return ""
            values = re.findall(r"load8_u offset=\d+ \(local.get \$p\)\) \(i32.const (\d{1,3})\)", next(tokens))
            return bytes(map(int, values)).decode()
        left = ""
        for line in body.splitlines():
            if byte := re.fullmatch(r"\(i32.store8 \(local.get \$w\) \(i32.const (\d{1,3})\)\)", line):
                literal.append(int(byte[1]))
            elif line.startswith("(local.set $a "):
                if literal:
                    program.append(literal.decode())
                    literal.clear()
                left = delimiter(line)
            elif line.startswith("(local.set $size "):
                program.append((left, delimiter(line)))
            elif line in ("(block $started", "(block $trimmed"):
                if not program or not isinstance(program[-1], tuple):
                    return []
                left, right = program[-1]
                program[-1] = (left + " ", right) if line.endswith("$started") else (left, " " + right)
        if literal:
            program.append(literal.decode())
    except (ValueError, StopIteration):
        return []
    return program


def _example_program(tests):
    return _induce([t["input"] for t in tests], [t["output"] for t in tests])[0]


def demonstrated(tests):
    """The input contract of the reader these examples would teach from scratch."""
    try:
        program = _example_program(tests)
    except ValueError:
        return None
    return _selector(program, tests, bounded=True)


def reader(manifest, *, synthesized=False):
    """Describe selectors from the verified program, without publishing examples."""
    if manifest["contract"] != {"input": "string", "output": "string"}:
        return
    if synthesized:
        program = _example_program(manifest["tests"])
    else:
        program = _fork_program(manifest["source"])
    if not program:
        return
    # Only a verified executable may claim the contract. A fresh
    # demonstration alone can be used for comparison, never for dispatch.
    source = manifest["source"]
    bounded = source == _compile(program, field=True)
    if not bounded and source != _compile(program):
        if synthesized or any(_padded(*s) for s in program if isinstance(s, tuple)):
            raise ValueError("Recheck the learned field boundaries before automatic selection.")
        return
    return _selector(program, manifest.get("tests", ()), bounded=bounded)


def _selector(program, tests, *, bounded):
    # Captions and separators do not turn a record reader into a document
    # tool. Check every slice, not just the first varying part of the output.
    slices = [step for step in program if isinstance(step, tuple)]
    if not any(left or right for left, right in slices):
        return  # Whole-input transforms do not select a record.
    matches = [label(left) for left, _ in slices]
    fields = list(dict.fromkeys(m[1] for m in matches if m))
    # An imported executable may still seek beyond a field's closing
    # delimiter. It needs fresh examples before automatic selection.
    if any(_end(left, right) != right for left, right in slices):
        raise ValueError("Recheck the learned field boundaries before automatic selection.")
    # Unlabelled slices still contribute to the result. A known label
    # covers only its own slice, even when it is the sole recognizable key.
    if len(matches) > 1 and len(matches) > len(fields):
        names = dict(fields=fields, partial=True)
    else:
        names = {"field": fields[0]} if len(fields) == 1 else {"fields": fields}
    # Expose only complete field syntax. The same two normalized predicates
    # drive preflight and the executable, even for private literal context.
    forms, opaque = [], []
    for step in slices:
        left, right = _bounds(*step)
        if _field(left) and paired(left, right):
            forms.append([left, right])
        else:
            opaque.append([[len(s), sha256(s.encode()).hexdigest()] for s in (left, right)])
    # An unnamed delimiter can itself be the demonstrated field slot,
    # even when the key varies. Do not expose the keys or training text.
    if len(program) == 1 and not fields:
        left, right = slices[0]
        if len(left) == 1 and paired(left, right):
            labels = [label(case["input"].partition(left)[0], KEY + r"\s*")
                      for case in tests]
            if all(labels) and len({label[1] for label in labels}) > 1:
                names["field_slot"] = True
    if forms:
        names["forms"] = forms
    if opaque:
        names["opaque"] = opaque
    return dict(version=3 if opaque else 2, scope="record", bounded=bounded, **names)


def _literal(text, token):
    """Resolve a private boundary locally without publishing its example text."""
    if isinstance(token, str):
        return token
    size, tag = token
    for i in range(len(text) - size + 1):
        candidate = text[i:i+size]
        if sha256(candidate.encode()).hexdigest() == tag:
            return candidate


def positions(reader, text):
    """Replay the executable's two seeks for every slice, in source coordinates."""
    ranges = []
    identifiers = None
    for tokens in (*reader.get("forms", ()), *reader.get("opaque", ())):
        left, right = (_literal(text, t) for t in tokens)
        if left is None or right is None:
            return
        pattern = re.escape(left)
        if reader["bounded"] and _field(left):
            # _seek skips a qualified prefix and any preceding non-ASCII byte.
            pattern = r"(?<![\w.\-\x80-\U0010ffff])" + pattern
        hit = re.search(pattern, text)
        if not hit:
            return
        if left and 0 < hit.start() < len(text):
            if identifiers is None:
                identifiers = syntax(text, identifiers=True)
            if _cuts_key(text, hit.start(), reader, identifiers):
                return
        stop = text.find(right, hit.end()) if right else len(text)
        if stop <= hit.end():
            return
        ranges.append((hit.start(), hit.end(), stop, stop+len(right)))
    return ranges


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
    marker = _probe(examples)
    # A fixed output token may equal one demonstrated field value. Only
    # slice instructions can change when that input value is replaced.
    extra = dict(input=sources[0].replace(variable, marker, 1),
                 output="".join(marker if isinstance(step, tuple) and t == variable else t
                                for step, t in zip(program, tokens, strict=True)))
    return dict(name=name, purpose=purpose or f"Extract {name} from text",
                source=_compile(program, field=True), capabilities=[], dependencies=[],
                contract=dict(input="string", output="string"), tests=[*examples, extra])
