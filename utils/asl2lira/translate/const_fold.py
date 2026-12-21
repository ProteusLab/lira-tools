from __future__ import annotations

from typing import Optional

from asl2lira.ast import nodes as A
from asl2lira.ast.enums import AslBinop, AslLitKind, AslUnop
from asl2lira.errors import AslUnsupportedError

from asl2lira.translate.helpers import _BITCALLS, _lit_int, _pat_mask



class ConstFolder:
    """Const-evaluator for ASL expressions."""

    __slots__ = ("consts", "enums", "widths", "masks")

    def __init__(self, consts: dict[str, int],
                 enums: Optional[dict[str, int]] = None,
                 widths: Optional[dict[str, int]] = None,
                 masks: Optional[dict[str, int]] = None):
        self.consts = consts
        self.enums = enums
        self.widths = widths
        self.masks = masks

    def __call__(self, expr: A.Expr) -> Optional[int]:
        if isinstance(expr, A.Tuple):
            return self(expr.items[0]) if len(expr.items) == 1 else None
        if isinstance(expr, A.Literal):
            return self._literal(expr)
        if isinstance(expr, A.Var):
            return self._var(expr)
        if isinstance(expr, A.Unop):
            return self._unop(expr)
        if isinstance(expr, A.Binop):
            return self._binop(expr)
        if isinstance(expr, A.Cond):
            return self._cond(expr)
        if isinstance(expr, A.Call):
            return self._call(expr)
        if isinstance(expr, A.ATC):
            return self(expr.e)
        if isinstance(expr, A.Slice):
            return self._slice(expr)
        if isinstance(expr, A.Pattern):
            return self._pattern(expr)
        return None

    # -- per-node handlers ----------------------------------------------------

    def _literal(self, expr: A.Literal) -> Optional[int]:
        if expr.kind == AslLitKind.INT:
            return _lit_int(expr.value)
        if expr.kind == AslLitKind.BITS:
            return int(expr.value.replace(" ", ""), 2)
        if expr.kind == AslLitKind.BOOL:
            return 1 if expr.value in (True, "TRUE") else 0
        return None

    def _var(self, expr: A.Var) -> Optional[int]:
        v = self.consts.get(expr.name)
        if v is not None:
            if self.masks and expr.name in self.masks:
                w = self.widths.get(expr.name) if self.widths else None
                if w is None or self.masks[expr.name] != (1 << w) - 1:
                    return None
            return v
        if self.enums is not None and expr.name in self.enums:
            return self.enums[expr.name]
        return None

    def _unop(self, expr: A.Unop) -> Optional[int]:
        v = self(expr.expr)
        if v is None:
            return None
        if expr.op == AslUnop.NOT:
            return 1 - v
        if expr.op == AslUnop.BNOT:
            return ~v
        if expr.op == AslUnop.NEG:
            return -v
        return None

    def _binop(self, expr: A.Binop) -> Optional[int]:
        l = self(expr.left)
        r = self(expr.right)
        if l is None or r is None:
            return None
        rw = self._expr_width(expr.right) \
            if expr.op == AslBinop.BV_CONCAT else None
        return expr.op.fold(l, r, rw)

    def _cond(self, expr: A.Cond) -> Optional[int]:
        c = self(expr.cond)
        if c is None:
            return None
        return self(expr.then if c else expr.else_)

    def _call(self, expr: A.Call) -> Optional[int]:
        if expr.name in ("UInt", "SInt") and expr.args:
            return self(expr.args[0])
        if expr.name in _BITCALLS and expr.args:
            return self._bit_pos(expr)
        return None

    def _bit_pos(self, expr: A.Call) -> Optional[int]:
        """HighestSetBit/LowestSetBit(NZ) over a const value or partial-mask field."""
        v = self(expr.args[0])
        if v is None and self.masks:
            arg = expr.args[0]
            # field reference or field slice (e.g. LowestSetBitNZ(imm5[3:0]))
            fname = None
            span = None
            if isinstance(arg, A.Var):
                fname = arg.name
                span = (1 << self.widths.get(fname, 32)) - 1 \
                    if self.widths else None
            elif isinstance(arg, A.Slice) and isinstance(arg.e, A.Var) \
                    and len(arg.slices) == 1 \
                    and isinstance(arg.slices[0], A.SliceRange):
                lo, hi = self._range(arg.slices[0])
                if lo is not None:
                    fname = arg.e.name
                    span = self._span(lo, hi)
            if fname is not None and span is not None:
                m_eff = self.masks.get(fname, 0) & span
                if m_eff:
                    if expr.name == "HighestSetBit":
                        # exact groups: k = lowest set bit of the mask
                        return (m_eff & -m_eff).bit_length() - 1
                    # NZ/LowestSetBit prefix groups:
                    # k = highest set bit of the mask
                    return m_eff.bit_length() - 1
        if v is None:
            return None
        if expr.name in ("HighestSetBit", "HighestSetBitNZ"):
            return v.bit_length() - 1
        return (v & -v).bit_length() - 1

    def _slice(self, expr: A.Slice) -> Optional[int]:
        if (isinstance(expr.e, A.Var) and self.masks
                and expr.e.name in self.masks and expr.e.name in self.widths
                and expr.e.name in self.consts):
            m = self.masks[expr.e.name]
            w = self.widths[expr.e.name]
            if m != (1 << w) - 1 and len(expr.slices) == 1:
                s = expr.slices[0]
                if isinstance(s, A.SliceSingle):
                    idx = self(s.e)
                    if idx is not None and 0 <= idx < w:
                        if (m >> idx) & 1:
                            return (self.consts[expr.e.name] >> idx) & 1
                        return None
                elif isinstance(s, A.SliceRange):
                    lo, hi = self._range(s)
                    if lo is not None:
                        span = self._span(lo, hi)
                        if ((m >> lo) & span) == span:
                            return (self.consts[expr.e.name] >> lo) & span
                        return None
        v = self(expr.e)
        if v is None:
            return None
        for s in expr.slices:
            if isinstance(s, A.SliceSingle):
                idx = self(s.e)
                if idx is None:
                    return None
                v = (v >> idx) & 1
            elif isinstance(s, A.SliceRange):
                lo, hi = self._range(s)
                if lo is None:
                    return None
                v = (v >> lo) & self._span(lo, hi)
            else:
                return None
        return v

    def _pattern(self, expr: A.Pattern) -> Optional[int]:
        v = self(expr.e)
        if v is None:
            return None
        for p in expr.pats:
            if isinstance(p, A.PatMask):
                mask = _pat_mask(p.mask)
                return 1 if (v & mask) == mask else 0
            if isinstance(p, A.PatSingle):
                pv = self(p.e)
                if pv is None:
                    return None
                return 1 if v == pv else 0
        return None

    # -- small helpers --------------------------------------------------------

    def _range(self, s: A.SliceRange) -> Optional[tuple[int, int]]:
        """Const-fold a slice range into sorted (lo, hi); None if dynamic."""
        lo = self(s.lo)
        hi = self(s.hi)
        if lo is None or hi is None:
            return None
        return (lo, hi) if lo <= hi else (hi, lo)

    @staticmethod
    def _span(lo: int, hi: int) -> int:
        """Bit mask covering [lo, hi]."""
        return (1 << (hi - lo + 1)) - 1

    def _expr_width(self, expr: A.Expr) -> int:
        """Bit width of a const expression (for BV_CONCAT folding)."""
        if isinstance(expr, A.Literal):
            if expr.kind == AslLitKind.BITS:
                return len(expr.value)
            if expr.kind == AslLitKind.INT:
                return 32
            if expr.kind == AslLitKind.BOOL:
                return 1
        if isinstance(expr, A.Var) and self.widths \
                and expr.name in self.widths:
            return self.widths[expr.name]
        if isinstance(expr, A.Slice) and len(expr.slices) == 1:
            s = expr.slices[0]
            if isinstance(s, A.SliceSingle):
                return 1
            if isinstance(s, A.SliceRange):
                if isinstance(s.lo, A.Literal) \
                        and isinstance(s.hi, A.Literal):
                    lo = int(s.lo.value) if isinstance(s.lo.value, str) \
                        else s.lo.value
                    hi = int(s.hi.value) if isinstance(s.hi.value, str) \
                        else s.hi.value
                    return max(lo, hi) - min(lo, hi) + 1
        return 32


def eval_const(expr: A.Expr, consts: dict[str, int],
               enums: Optional[dict[str, int]] = None,
               widths: Optional[dict[str, int]] = None,
               masks: Optional[dict[str, int]] = None) -> Optional[int]:
    """Try to evaluate *expr* to a constant integer.  Returns None if not const."""
    return ConstFolder(consts, enums, widths, masks)(expr)


# ---------------------------------------------------------------------------
# decode-static helpers


def _type_width_static(ty: A.Type, consts: dict[str, int]) -> int:
    """Static bit width of an ASL type (const-only widths)."""
    if isinstance(ty, A.TInt):
        return 32
    if isinstance(ty, A.TBool):
        return 1
    if isinstance(ty, A.TBit):
        return 1
    if isinstance(ty, A.TBits):
        w = eval_const(ty.width, consts)
        if w is None:
            raise AslUnsupportedError(f"non-const width {ty.width}")
        return w
    if isinstance(ty, A.TNamed):
        if ty.name in ("bit", "boolean"):
            return 1
        return 32
    raise AslUnsupportedError(f"type {ty}")


def type_width(ty: A.Type, consts: dict[str, int],
               enums: Optional[dict[str, int]] = None) -> int:
    """Bit width of an ASL type for env-function signatures."""
    if isinstance(ty, A.TInt):
        return 32
    if isinstance(ty, (A.TBit, A.TBool)):
        return 1
    if isinstance(ty, A.TBits):
        w = eval_const(ty.width, consts, enums)
        return w if w is not None else 32  # dynamic width -> 32
    if isinstance(ty, A.TNamed) and ty.name in ("bit", "boolean"):
        return 1
    return 32