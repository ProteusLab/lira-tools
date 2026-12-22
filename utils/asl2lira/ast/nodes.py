"""ASLv1 AST (modern ASL dialect). Dataclasses mirroring herdtools7/asllib AST."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Union

# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass
class Literal:
    kind: str  # int | real | bits | mask | bool | string
    value: Any
    pos: Optional[tuple] = None


@dataclass
class Var:
    name: str
    pos: Optional[tuple] = None


@dataclass
class Unop:
    op: str  # BNOT | NEG | NOT
    expr: "Expr"
    pos: Optional[tuple] = None


@dataclass
class Binop:
    op: str  # AND BAND BOR BEQ DIV DIVRM XOR EQ NE GT GE IMPL LT LE
    # ADD SUB MOD MUL OR RDIV SHL SHR POW BV_CONCAT STR_CONCAT
    left: "Expr"
    right: "Expr"
    pos: Optional[tuple] = None


@dataclass
class Cond:
    cond: "Expr"
    then: "Expr"
    else_: "Expr"
    pos: Optional[tuple] = None


@dataclass
class Tuple:
    items: list["Expr"]
    pos: Optional[tuple] = None


@dataclass
class Slice:
    e: "Expr"
    slices: list["SliceSpec"]
    pos: Optional[tuple] = None


@dataclass
class GetArray:
    e: "Expr"
    idx: "Expr"
    pos: Optional[tuple] = None


@dataclass
class GetField:
    e: "Expr"
    field: str
    pos: Optional[tuple] = None


@dataclass
class GetFields:
    e: "Expr"
    fields: list[str]
    pos: Optional[tuple] = None


@dataclass
class Call:
    name: str
    params: list["Expr"]  # {} parameters (width args)
    args: list["Expr"]
    pos: Optional[tuple] = None


@dataclass
class ATC:  # expr AS ty (as-type-constraint)
    e: "Expr"
    ty: "Type"
    pos: Optional[tuple] = None


@dataclass
class Arbitrary:
    ty: "Type"
    pos: Optional[tuple] = None


@dataclass
class Pattern:
    e: "Expr"
    pats: list["PatternAtom"]
    negative: bool = False
    pos: Optional[tuple] = None


@dataclass
class Record:  # record constructor: Name{f=expr, ...} or Name{-}
    name: str
    fields: list[tuple[str, "Expr"]]
    pos: Optional[tuple] = None


# ---------------------------------------------------------------------------
# Slices
# ---------------------------------------------------------------------------


@dataclass
class SliceSingle:
    e: "Expr"
    pos: Optional[tuple] = None


@dataclass
class SliceRange:
    lo: "Expr"
    hi: "Expr"
    pos: Optional[tuple] = None


@dataclass
class SliceLength:
    base: "Expr"
    length: "Expr"
    pos: Optional[tuple] = None


@dataclass
class SliceStar:
    base: "Expr"
    width: "Expr"
    pos: Optional[tuple] = None


SliceSpec = Union[SliceSingle, SliceRange, SliceLength, SliceStar]


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


@dataclass
class PatSingle:
    e: "Expr"
    pos: Optional[tuple] = None


@dataclass
class PatMask:
    mask: str
    pos: Optional[tuple] = None


@dataclass
class PatAll:
    pos: Optional[tuple] = None


@dataclass
class PatRange:
    lo: "Expr"
    hi: "Expr"
    pos: Optional[tuple] = None


@dataclass
class PatLeq:
    e: "Expr"
    pos: Optional[tuple] = None


@dataclass
class PatGeq:
    e: "Expr"
    pos: Optional[tuple] = None


@dataclass
class PatTuple:
    items: list["PatternAtom"]
    pos: Optional[tuple] = None


PatternAtom = Union[PatSingle, PatMask, PatAll, PatRange, PatLeq, PatGeq, PatTuple]


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


@dataclass
class IntConstraint:
    kind: str  # pending | exact | range
    e1: Optional["Expr"] = None
    e2: Optional["Expr"] = None
    pos: Optional[tuple] = None


@dataclass
class TInt:
    constraints: Optional[list[IntConstraint]] = None  # None = unconstrained
    pos: Optional[tuple] = None


@dataclass
class TReal:
    pos: Optional[tuple] = None


@dataclass
class TBool:
    pos: Optional[tuple] = None


@dataclass
class TString:
    pos: Optional[tuple] = None


@dataclass
class TBit:
    pos: Optional[tuple] = None


@dataclass
class BitField:
    slices: list[SliceSpec]
    name: str
    nested: Optional[list["BitField"]] = None
    ty: Optional["Type"] = None
    pos: Optional[tuple] = None


@dataclass
class TBits:
    width: Optional["Expr"]
    bitfields: list[BitField] = field(default_factory=list)
    pos: Optional[tuple] = None


@dataclass
class TTuple:
    items: list["Type"]
    pos: Optional[tuple] = None


@dataclass
class TNamed:
    name: str
    pos: Optional[tuple] = None


@dataclass
class TArray:
    length: "Expr"
    of: "Type"
    pos: Optional[tuple] = None


@dataclass
class TEnum:
    items: list[str]
    pos: Optional[tuple] = None


@dataclass
class TRecord:
    fields: list["TypedField"]
    pos: Optional[tuple] = None


@dataclass
class TCollection:
    fields: list["TypedField"]
    pos: Optional[tuple] = None


@dataclass
class TException:
    fields: list["TypedField"]
    pos: Optional[tuple] = None


@dataclass
class TypedField:
    ty: "Type"
    name: str
    pos: Optional[tuple] = None


Type = Union[
    TInt,
    TReal,
    TBool,
    TString,
    TBit,
    TBits,
    TTuple,
    TNamed,
    TArray,
    TEnum,
    TRecord,
    TCollection,
    TException,
]


# ---------------------------------------------------------------------------
# Left-hand-side expressions
# ---------------------------------------------------------------------------


@dataclass
class FieldAccess:
    name: str
    pos: Optional[tuple] = None


@dataclass
class ArrayAccess:
    idx: "Expr"
    pos: Optional[tuple] = None


Access = Union[FieldAccess, ArrayAccess]


@dataclass
class LVar:
    name: str
    access: list[Access] = field(default_factory=list)
    slices: list[SliceSpec] = field(default_factory=list)
    pos: Optional[tuple] = None


@dataclass
class LTuple:
    items: list[Optional["LExpr"]]  # None = discard '-'
    pos: Optional[tuple] = None


@dataclass
class LDiscard:
    pos: Optional[tuple] = None


@dataclass
class LCall:  # setter call lvalue: name{params}(args) [access] [slices]
    call: Call
    access: list[Access] = field(default_factory=list)
    slices: list[SliceSpec] = field(default_factory=list)
    pos: Optional[tuple] = None


@dataclass
class LSetFields:
    base: "LExpr"
    fields: list  # entries: str | None (None = discard)
    pos: Optional[tuple] = None


LExpr = Union[LVar, LTuple, LDiscard, LCall, LSetFields]


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


@dataclass
class Decl:
    kind: str  # let | var | constant
    names: list[Optional[str]]  # None = discard
    ty: Optional[Type] = None
    init: Optional[Expr] = None
    pos: Optional[tuple] = None


@dataclass
class Assign:
    lv: LExpr
    e: Expr
    pos: Optional[tuple] = None


@dataclass
class CallStmt:
    name: str
    params: list[Expr]
    args: list[Expr]
    pos: Optional[tuple] = None


@dataclass
class Return:
    exprs: list[Expr]  # v1: at most one
    pos: Optional[tuple] = None


@dataclass
class AssertStmt:
    e: Expr
    pos: Optional[tuple] = None


@dataclass
class Pass:
    pos: Optional[tuple] = None


@dataclass
class Unreachable:
    pos: Optional[tuple] = None


@dataclass
class Throw:
    e: Expr
    pos: Optional[tuple] = None


@dataclass
class Print:
    args: list[Expr]
    newline: bool = True
    debug: bool = False
    pos: Optional[tuple] = None


@dataclass
class Pragma:
    name: str
    args: list[Expr]
    pos: Optional[tuple] = None


@dataclass
class If:
    cond: Expr
    then: list[Stmt]
    elsifs: list[tuple[Expr, list[Stmt]]]
    else_: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class CaseAlt:
    patterns: list[PatternAtom]
    where: Optional[Expr]
    stmts: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class Case:
    subject: Expr
    alts: list[CaseAlt]
    otherwise: Optional[list[Stmt]] = None
    pos: Optional[tuple] = None


@dataclass
class For:
    var: str
    start: Expr
    direction: str  # to | downto
    end: Expr
    limit: Optional[Expr]
    body: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class While:
    cond: Expr
    limit: Optional[Expr]
    body: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class Repeat:
    body: list[Stmt]
    cond: Expr
    limit: Optional[Expr]
    pos: Optional[tuple] = None


@dataclass
class DirectiveStmt:  # __field/__encoding/__UNPREDICTABLE etc. in decode trees
    name: str
    args: list[object]
    pos: Optional[tuple] = None


Stmt = Union[
    Decl,
    Assign,
    CallStmt,
    Return,
    AssertStmt,
    Pass,
    Unreachable,
    Throw,
    Print,
    Pragma,
    If,
    Case,
    For,
    While,
    Repeat,
    DirectiveStmt,
]


# ---------------------------------------------------------------------------
# Top-level declarations
# ---------------------------------------------------------------------------


@dataclass
class Param:
    name: str
    ty: Optional[Type] = None
    pos: Optional[tuple] = None


@dataclass
class FuncDecl:
    name: str
    params: list[Param]  # {} type parameters
    args: list[Param]  # () value arguments
    return_type: Optional[Type]
    body: list[Stmt]
    qualifier: Optional[str] = None  # pure | readonly | noreturn
    override: Optional[str] = None  # impdef | implementation
    recurse_limit: Optional[Expr] = None
    pos: Optional[tuple] = None


@dataclass
class TypeDecl:
    name: str
    ty: Optional[Type]
    pos: Optional[tuple] = None


@dataclass
class GlobalStorage:
    kind: str  # let | constant | var | config
    name: str
    ty: Optional[Type]
    init: Optional[Expr]
    pos: Optional[tuple] = None


@dataclass
class VarDecls:  # var a, b : ty;
    names: list[str]
    ty: Type
    pos: Optional[tuple] = None


@dataclass
class AccessorDecl:
    name: str
    params: list[Param]
    args: list[Param]
    setter_arg: str
    setter_arg_ty: Type
    getter: Optional[list[Stmt]]
    setter: list[Stmt]
    is_readonly: bool = False
    override: Optional[str] = None
    pos: Optional[tuple] = None


# ---------------------------------------------------------------------------
# mra_tools directive declarations
# ---------------------------------------------------------------------------


@dataclass
class FieldDecl:
    name: str
    msb: int
    width: int
    pos: Optional[tuple] = None


@dataclass
class Encoding:
    name: str
    instruction_set: Optional[str]
    fields: list[FieldDecl]
    opcode: Optional[str]  # mask literal text
    guard: Optional[Expr]
    unpredictables: list[Expr]
    decode: list[Stmt]
    postdecode: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class Instruction:
    name: str
    encodings: list[Encoding]
    execute: Optional[list[Stmt]]
    postdecode: list[Stmt] = field(default_factory=list)
    pos: Optional[tuple] = None


@dataclass
class DecodeTree:
    name: str
    body: list[Stmt]
    pos: Optional[tuple] = None


@dataclass
class RegisterDecl:
    size: int
    fields: list[tuple[int, int, Optional[str]]]  # (msb, lsb, name|None)
    name: str
    array_lo: Optional[int] = None
    array_hi: Optional[int] = None
    pos: Optional[tuple] = None


@dataclass
class AslFile:
    decls: list[object]
    pos: Optional[tuple] = None


Expr = Union[
    Literal,
    Var,
    Unop,
    Binop,
    Cond,
    Tuple,
    Slice,
    GetArray,
    GetField,
    GetFields,
    Call,
    ATC,
    Arbitrary,
    Pattern,
    Record,
]
