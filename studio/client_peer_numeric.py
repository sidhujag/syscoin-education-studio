"""Public numeric experiments for the existing isolated CPU runner.

No source is executed here. The parser limits the language before admission.
The registered worker's offline container still enforces time and memory bounds.
"""
import ast
from decimal import Decimal, InvalidOperation
import json
import re

from . import client_dialogue


_BUILTINS = set("""abs all any bool divmod enumerate float int len list max min pow range reversed
                   round sorted sum tuple zip""".split())
_MODULES = {
    "math": set("""acos acosh asin asinh atan atan2 atanh cbrt ceil comb copysign cos cosh degrees
        dist erf erfc exp exp2 expm1 fabs factorial floor fmod frexp fsum gamma gcd hypot isclose
        isfinite isinf isnan isqrt lcm ldexp lgamma log log10 log1p log2 modf nextafter perm pow
        prod radians remainder sin sinh sqrt tan tanh trunc ulp""".split()),
    "statistics": set("""mean fmean geometric_mean harmonic_mean median median_low median_high
        median_grouped mode multimode quantiles pstdev pvariance stdev variance covariance
        correlation linear_regression""".split()),
}
_NODES = (ast.Module, ast.Assign, ast.AugAssign, ast.For, ast.If, ast.IfExp, ast.Break,
          ast.Continue, ast.Pass, ast.Expr, ast.Load, ast.Store, ast.Tuple, ast.List,
          ast.ListComp, ast.GeneratorExp, ast.comprehension, ast.Subscript, ast.Slice,
          ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Add, ast.Sub, ast.Mult,
          ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.BitAnd, ast.BitOr, ast.BitXor,
          ast.LShift, ast.RShift, ast.USub, ast.UAdd, ast.Invert, ast.And, ast.Or,
          ast.Not, ast.Eq, ast.NotEq, ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.In, ast.NotIn)
_UNSUPPORTED = "Use a bounded numeric program ending in one print of a number or vector."


def _result_number(token):
    """Keep ordinary float receipts stable without rounding a finer reported decimal."""
    try:
        exact=Decimal(token)
    except InvalidOperation:
        raise ValueError("Invalid decimal result.") from None
    if not exact.is_finite() or exact.copy_abs()>10**24:
        raise ValueError("Expected finite numeric results.")
    value=float(exact)
    return value if Decimal(str(value))==exact else exact


def _bounded(value):
    # Python's nearest float to 10**24 is smaller than the integer limit.
    return type(value) in (int,float,Decimal) and -(10**24)<=value<=10**24


def public(text, limit, label):
    if type(text) is not str or len(text)>limit:
        raise ValueError(f"Use up to {limit} characters for {label}.")
    clean = client_dialogue.clean(text, limit, label)
    if ((label!="program" and clean!=text)
            or re.search(r"(?i)https?://|[\w.-]+@[\w.-]+|join1_", clean)):
        raise ValueError("Use only public numeric inputs and a public purpose.")
    return clean


def program(source):
    """Keep the original bytes, including spacing, for the signed receipt and runner."""
    public(source, 6000, "program")
    if (len(source.encode()) > 6000
            or re.search(r"(?m)^[ \t]*#.*?coding[=:]", "\n".join(source.splitlines()[:2]))):
        raise ValueError(_UNSUPPORTED)
    try:
        tree = ast.parse(source, mode="exec")
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError(_UNSUPPORTED) from None
    if not tree.body or not isinstance(tree.body[-1], ast.Expr):
        raise ValueError(_UNSUPPORTED)
    output = tree.body[-1].value
    if not (isinstance(output, ast.Call) and isinstance(output.func, ast.Name)
            and output.func.id == "print" and len(output.args) == 1 and not output.keywords):
        raise ValueError(_UNSUPPORTED)
    variables = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
                 and isinstance(node.ctx, ast.Store)}
    if any(name.startswith("_") or name in _BUILTINS or name in _MODULES or name=="print"
           for name in variables):
        raise ValueError(_UNSUPPORTED)
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Import):
            if any(t.name not in _MODULES or t.asname for t in node.names):
                raise ValueError(_UNSUPPORTED)
        elif isinstance(node, ast.Name):
            if node.id not in variables:
                raise ValueError(_UNSUPPORTED)
        elif isinstance(node, ast.Constant):
            if type(node.value) is float:
                # The AST's rounded float can hide a decimal just above the cap.
                _result_number(ast.get_source_segment(source,node))
            elif type(node.value) is not bool and not _bounded(node.value):
                raise ValueError(_UNSUPPORTED)
        elif isinstance(node, ast.Call):
            fn = node.func
            numeric = isinstance(fn, ast.Name) and fn.id in _BUILTINS
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
                name = fn.value.id
                numeric = fn.attr in _MODULES.get(name, ()) or (name in variables and fn.attr=="append")
            if (node is not output and not numeric) or any(not k.arg or k.arg.startswith("_") for k in node.keywords):
                raise ValueError(_UNSUPPORTED)
            stack.extend(node.args)
            stack.extend(k.value for k in node.keywords)
        elif isinstance(node, ast.Attribute):
            if not (isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name)
                    and node.value.id=="math" and node.attr in ("pi","e","tau")):
                raise ValueError(_UNSUPPORTED)
        elif isinstance(node, _NODES):
            stack.extend(ast.iter_child_nodes(node))
        else:
            raise ValueError(_UNSUPPORTED)
    return source


def output(value, *, expected_size=None):
    """Canonical numeric receipt for independent, hosted CPU and fixed-size rental jobs."""
    if type(value) is not str or len(value)>2200:
        raise ValueError("Invalid numeric result.")
    numbers = json.loads(value, parse_float=_result_number)
    if type(numbers) is not list:
        numbers = [numbers]
    if not 1<=len(numbers)<=64 or not all(map(_bounded,numbers)):
        raise ValueError("Expected one to 64 finite numbers.")
    if expected_size is not None and len(numbers)!=expected_size:
        raise ValueError("Expected the requested number of results.")
    result = "[" + ",".join(map(str,numbers)) + "]"
    if len(result)>2200:
        raise ValueError("Invalid numeric result.")
    return result
