"""Enums mirroring the ASLv1 operator and data-type vocabulary.

Synchronised with asllib (https://github.com/herd/herdtools7)
``AST.mli``: binop/unop mnemonic lists, plus the mra_tools decode-tree extensions
"""

from enum import Enum
from typing import NamedTuple, Optional

from lira import ir_ops as O


class _OpLira(NamedTuple):
    """LIRA lowering of an ASL binop."""

    sb_method: str
    lane_op: type
    cmp: bool = False


class AslBinop(str, Enum):
    AND = "AND"
    BAND = "BAND"
    BEQ = "BEQ"
    BIC = "BIC"
    BOR = "BOR"
    BV_CONCAT = "BV_CONCAT"
    DIV = "DIV"
    DIVRM = "DIVRM"
    EQ = "EQ"
    GT = "GT"
    GE = "GE"
    IMPL = "IMPL"
    LE = "LE"
    LT = "LT"
    MOD = "MOD"
    MUL = "MUL"
    NE = "NE"
    OR = "OR"
    ADD = "ADD"
    POW = "POW"
    RDIV = "RDIV"
    SHL = "SHL"
    SHR = "SHR"
    STR_CONCAT = "STR_CONCAT"
    SUB = "SUB"
    XOR = "XOR"
    # mra_tools decode-tree extensions (not in AST.mli)
    FIELD = "FIELD"  # `msb +: width` -- bit-field slice
    FIELD_STAR = "FIELD_STAR"  # `base *: width`

    def fold(self, l: int, r: int, rw: "int | None" = None) -> "int | None":
        if self is AslBinop.BV_CONCAT:
            return None if rw is None else (l << rw) | r
        return {
            AslBinop.ADD: l + r,
            AslBinop.SUB: l - r,
            AslBinop.MUL: l * r,
            AslBinop.SHL: l << r,
            AslBinop.SHR: l >> r,
            AslBinop.AND: l & r,
            AslBinop.XOR: l ^ r,
            AslBinop.OR: l | r,
            AslBinop.BIC: l & ~r,
            AslBinop.BAND: 1 if l and r else 0,
            AslBinop.BOR: 1 if l or r else 0,
            AslBinop.BEQ: 1 if l == r else 0,
            AslBinop.EQ: 1 if l == r else 0,
            AslBinop.NE: 1 if l != r else 0,
            AslBinop.LT: 1 if l < r else 0,
            AslBinop.GT: 1 if l > r else 0,
            AslBinop.LE: 1 if l <= r else 0,
            AslBinop.GE: 1 if l >= r else 0,
            AslBinop.IMPL: 1 if l == 0 or r else 0,
            AslBinop.MOD: None if r == 0 else l % r,
            AslBinop.DIV: None if r == 0 else l // r,
            AslBinop.DIVRM: None if r == 0 else (l + r // 2) // r,
            AslBinop.POW: l**r,
        }.get(self)

    @property
    def lira(self) -> Optional[_OpLira]:
        """The standard LIRA lowering of this operator (None if none)."""
        return _BINOP_LIRA.get(self)

    @property
    def is_cmp(self) -> bool:
        """True for boolean (1-bit) operators."""
        info = _BINOP_LIRA.get(self)
        return info is not None and info.cmp

    def int_width(self, l: int, r: int, int_mode: bool) -> int:
        """Result width of this operator on ``l``/``r``-bit operands."""
        if int_mode:
            if self is AslBinop.ADD or self is AslBinop.SUB:
                return max(l, r) + 1
            if self is AslBinop.MUL:
                return l + r
        return max(l, r)


#: Standard BaseOps biject the ASL arithmetic operators
_BINOP_LIRA: dict[AslBinop, _OpLira] = {
    AslBinop.ADD: _OpLira("add", O.Add),
    AslBinop.SUB: _OpLira("sub", O.Sub),
    AslBinop.MUL: _OpLira("mul", O.Mul),
    AslBinop.AND: _OpLira("and_", O.And),
    AslBinop.XOR: _OpLira("xor", O.Xor),
    AslBinop.OR: _OpLira("orr", O.Orr),
    AslBinop.EQ: _OpLira("eq", O.Eq, True),
    AslBinop.NE: _OpLira("ne", O.Ne, True),
    AslBinop.LT: _OpLira("slt", O.Slt, True),
    AslBinop.GT: _OpLira("sgt", O.Sgt, True),
    AslBinop.LE: _OpLira("sle", O.Sle, True),
    AslBinop.GE: _OpLira("sge", O.Sge, True),
    AslBinop.SHL: _OpLira("lsl", O.Lsl),
    AslBinop.SHR: _OpLira("lsr", O.Lsr),
    AslBinop.BAND: _OpLira("and_", O.And, True),
    AslBinop.BOR: _OpLira("orr", O.Orr, True),
}


class AslUnop(str, Enum):
    """Unary operators (AST.mli unop list)."""

    BNOT = "BNOT"  # `!` / `NOT`
    NEG = "NEG"  # `-`
    NOT = "NOT"  # `NOT` keyword (boolean negation)


class AslValKind(str, Enum):
    """Value-class tag used in the translator's type environment."""

    INT = "int"
    BITS = "bits"
    BOOL = "bool"


class AslLitKind(str, Enum):
    """Literal kinds (AST.mli literal list)."""

    INT = "int"
    REAL = "real"
    BITS = "bits"
    MASK = "mask"
    BOOL = "bool"
    STRING = "string"


class AslConstraintKind(str, Enum):
    """Integer-constraint kinds (AST.mli ``constraint_kind``)."""
    PENDING = "pending"
    EXACT = "exact"
    RANGE = "range"


class AslGlobalStorageKind(str, Enum):
    """Global-storage declaration kinds (AST.mli ``global_storage_kind``).

    Declarations (:class:`asl2lira.ast.nodes.Decl`) use the subset
    ``let``/``var``/``constant``.
    """
    LET = "let"
    CONSTANT = "constant"
    VAR = "var"
    CONFIG = "config"
