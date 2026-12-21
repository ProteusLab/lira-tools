from __future__ import annotations

from typing import Optional

from lira.arch import Shape
from lira.ir_builder import Value

from asl2lira.ast import nodes as A
from asl2lira.errors import AslUnsupportedError


# NOTE: Calls with no semantics of their own
_NOOP_CALLS = ("ConstrainUnpredictable", "EndOfInstruction",
               "ConstrainUnpredictableBool", "Undefined",
               "AArch64_Undefined", "AArch32_Undefined", "See")

_CONSTRAINT_CALLS = _NOOP_CALLS[:3]

# NOTE: ASL bit-position builtins (HighestSetBit is value-based, the others
#       are mask-based; NZ = nonzero prefix).
_BITCALLS = frozenset({"HighestSetBit", "LowestSetBit",
                       "HighestSetBitNZ", "LowestSetBitNZ"})

# NOTE: MEM/part P accessors handled by the translator itself (not via factory snippets)
TRANSLATOR_ACCESSORS = frozenset({"Mem", "Elem", "ElemP"})


def _is_sint_view(expr) -> bool:
    return isinstance(expr, A.Call) and expr.name == "SInt"


def _fn_key(name: str, pvals: list[int]) -> str:
    """Width-instantiated key for a {}-parameterized function call."""
    return name if not pvals else f"{name}_{'_'.join(map(str, pvals))}"


def _contains_constraint(stmts) -> bool:
    for s in stmts:
        if isinstance(s, (A.CallStmt, A.Assign)):
            e = s.e if isinstance(s, A.Assign) else None
            if isinstance(s, A.CallStmt) and s.name in _CONSTRAINT_CALLS:
                return True
            if e is not None and isinstance(e, A.Call) \
                    and e.name in _CONSTRAINT_CALLS:
                return True
        if isinstance(s, A.If):
            if _contains_constraint(s.then) \
                    or _contains_constraint(s.else_ or []):
                return True
        if isinstance(s, A.Case):
            for alt in s.alts:
                if _contains_constraint(alt.stmts):
                    return True
            if s.otherwise and _contains_constraint(s.otherwise):
                return True
    return False


# ---------------------------------------------------------------------------
# small builders


def _lit_int(value: str) -> int:
    return int(value.replace("_", ""), 0)


def _pat_mask(mask: str) -> int:
    return int(mask.replace("x", "0").replace(" ", ""), 2)


def _zero_extend(sb, v: Value, width: int) -> Value:
    if v.width == width:
        return v
    if v.width > width:
        raise AslUnsupportedError(
            f"zero-extend narrowing {v.width} -> {width}")
    return sb.extend_zero(v, width)


def _sign_extend(sb, v: Value, width: int) -> Value:
    if v.width == width:
        return v
    if v.width > width:
        raise AslUnsupportedError(
            f"sign-extend narrowing {v.width} -> {width}")
    return sb.extend_sign(v, width)



def _join_shapes(a: Optional[Shape], b: Optional[Shape]) -> Optional[Shape]:
    if a is None:
        return b
    if b is None:
        return a
    if a != b:
        raise AslUnsupportedError(f"conflicting vector shapes {a} vs {b}")
    return a


def _concat(sb, parts: list[Value]) -> Value:
    acc = parts[0]
    for p in parts[1:]:
        acc = sb.concat_hi_lo(acc, p)
    return acc


# NOTE: Decode-declared names whose values become static per variant
WIDTH_NAMES = {"esize", "datasize", "destsize", "elements", "tsize",
               "scale", "regsize", "size"}

# NOTE: Flag-like decode names driven by a field equality.
FLAG_NAMES = {"poly", "merging", "wback", "postindex"}

# NOTE: Fields always appended to the variant suffix when enumerated.
FORCE_SUFFIX_FIELDS = {"op", "L", "opc", "o1", "o0", "U", "M", "opc2",
                       "tsize"}

