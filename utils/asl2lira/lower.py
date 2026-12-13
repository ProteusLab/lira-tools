# utils/asl2lira/lower.py
#
# Lower the parsed ASL pseudocode (utils/asl2lira/asl.py) into the LIRA v0.1.3 IR.
#
# The engine mirrors the protea2lira pattern (the Scope over the
# lira.ir_builder snippets): every ASL expression becomes a chain of IR ops on
# the SnippetBuilder of the current semantic; the ASL let-bindings become plain
# aliases; the decode-time lets (the constants) fold into Python ints.
#
# The design follows the "honest 1:1" principle: the semantics are NOT
# re-authored by hand. The shared ASL functions (AddWithCarry, DecodeShift,
# DecodeBitMasks, ...) are lowered from their own pseudocode bodies and inlined
# at the call sites. Anything the engine cannot lower raises LowerError with a
# precise message.

import re

from lira.ir_builder import SnippetBuilder, Value
from lira.ir import Shape, Statement
from lira.arch import EnvironmentFunction, Operation, SystemRegister
from lira.ir_ops import Add, Mul, Sub

from utils.asl2lira import asl
from utils.asl2lira.asl import (
    Accessor,
    AssignStmt,
    BinOp,
    BitLit,
    Call,
    Cast,
    CallStmt,
    CaseStmt,
    Concat,
    Discard,
    Dotted,
    FuncDef,
    ForStmt,
    IfExpr,
    IfStmt,
    Index,
    InExpr,
    IntLit,
    LetStmt,
    MultiAssignStmt,
    PassStmt,
    ReturnStmt,
    Slice,
    UnOp,
    Var,
    VarStmt,
)


class LowerError(Exception):
    """A lowering failure: the honest, precisely located message."""


def _width(value: Value | int) -> int:
    """Width of a lowered value (the Python ints carry no width)."""
    if isinstance(value, int):
        return 64
    return value.width


class NameState:
    """The per-builder naming: the ASL names with the SSA-like suffixes.

    The first definition of an ASL name keeps it as-is (`operand1`); the
    rebindings/shadowings get the numeric suffixes (`operand1_1`, `operand1_2`).
    Shared across the branch scopes of one snippet so the names stay unique.
    """

    def __init__(self) -> None:
        self.used: set[str] = set()
        self.counters: dict[str, int] = {}

    def fresh(self, base: str) -> str:
        if base not in self.used:
            self.used.add(base)
            return base
        n = self.counters.get(base, 0) + 1
        while f"{base}_{n}" in self.used:
            n += 1
        self.counters[base] = n
        name = f"{base}_{n}"
        self.used.add(name)
        return name


class Scope:
    """The local bindings of the currently lowered function body."""

    def __init__(
        self,
        seq: SnippetBuilder,
        builtins: dict[str, "Function"],
        reg_x: "RegisterFile",
        sysregs: dict[str, SystemRegister],
        params: dict[str, Value | int] | None = None,
        constants: dict[str, int] | None = None,
        names: NameState | None = None,
    ):
        self.seq = seq
        self.builtins = builtins
        self.reg_x = reg_x
        self.sysregs = sysregs
        self.vars: dict[str, Value | int] = dict(params or {})
        self.types: dict[str, str] = {}
        self.constants: dict[str, int] = constants or {}
        self.ret: list[Value | int] = []
        self.last: Value | int | None = None
        # The AST node ids whose values carry the ASL integer semantics
        # (the UInt/SInt conversions); the signed subset uses the
        # sign-extension in the mixed-width operations.
        self.int_ids: set[int] = set()
        self.sint_ids: set[int] = set()
        self.names = names or NameState()

    def bind(self, name: str, value: Value | int | None) -> None:
        """Bind an ASL name to a lowered value, naming the fresh IR value.

        The values created by the lowering get the ASL-derived IR name (the
        first definition as-is, the later ones with the numeric suffixes).
        The rename happens only when no earlier statement reads the value —
        the aliases of the already-read values keep their names. A value is
        renamed at most once (the `_lira_named` marker on the value itself).
        """
        if isinstance(value, Value) and not getattr(value, "_lira_named", False):
            builder = self.seq.seq
            defined = None
            for stmt in builder.stmts:
                if value.name in stmt.inputs:
                    # Already read — the rename would dangle the reference.
                    defined = None
                    break
                if value.name in stmt.outputs:
                    defined = stmt
            if defined is not None:
                old_name = value.name
                new_name = self.names.fresh(name)
                value.name = new_name
                defined.outputs = [
                    new_name if out == old_name else out
                    for out in defined.outputs
                ]
            value._lira_named = True
        self.vars[name] = value

    def lookup(self, name: str) -> Value | int:
        if name in self.vars:
            return self.vars[name]
        if name in self.constants:
            return self.constants[name]
        raise LowerError(f"undefined variable '{name}'")


class Function:
    """A lowered shared ASL function.

    Each materialization lowers the function body into a LIRA snippet; the
    call sites emit the `snippet` statement. The snippet is materialized once
    per the argument-width combination (the ASL parametric types).
    """

    def __init__(self, ctx: "Context", func: FuncDef):
        self.ctx = ctx
        self.func = func
        self._cache: dict[tuple, tuple["Snippet", list[int]]] = {}

    def _materialize(
        self, widths: tuple[int, ...], tparam: int | None = None
    ) -> tuple["Snippet", list[int]]:
        suffix = "_".join(str(w) for w in widths)
        if tparam is not None:
            suffix += f"_{tparam}"
        builder = SnippetBuilder(name=f"{self.func.name}_{suffix}")
        params: dict[str, Value | int] = {}
        for (name, typ), width in zip(self.func.params, widths):
            params[name] = builder.input(len(params), width)
        scope = Scope(
            builder,
            self.ctx.builtins,
            self.ctx.reg_x,
            self.ctx.sysregs,
            params=params,
            constants=self.ctx.constants,
        )
        for name, typ in self.func.params:
            scope.types[name] = typ
        # The MRA parametric types: bits(N) — the N is the shared type
        # parameter, bound either explicitly (the caller's target width) or
        # to the first argument's width (the uniform-width functions).
        n_value = tparam if tparam is not None else widths[0]
        for typ in [typ for _, typ in self.func.params] + list(self.func.rettypes):
            match = re.search(r"bits\((\w+)\)", typ)
            if match and match.group(1) not in scope.vars:
                scope.vars[match.group(1)] = n_value
        for stmt in self.func.body:
            lower_stmt(self.ctx, scope, stmt)
        if len(scope.ret) != len(self.func.rettypes):
            raise LowerError(
                f"{self.func.name}: expected {len(self.func.rettypes)} return "
                f"values, got {len(scope.ret)}"
            )
        for i, value in enumerate(scope.ret):
            builder.output(value, i)
        snippet = builder.build()
        self.ctx.snippets.append(snippet)
        return snippet, [_width(value) for value in scope.ret]

    def __call__(
        self,
        scope: Scope,
        tparam: Value | int | None,
        args: list[Value | int],
    ) -> list[Value | int]:
        if len(args) != len(self.func.params):
            raise LowerError(
                f"{self.func.name}: expected {len(self.func.params)} arguments, "
                f"got {len(args)}"
            )
        widths = tuple(_width(arg) for arg in args)
        tparam_int = tparam if isinstance(tparam, int) else None
        key = (widths, tparam_int)
        pair = self._cache.get(key)
        if pair is None:
            pair = self._materialize(widths, tparam_int)
            self._cache[key] = pair
        snippet, out_widths = pair
        seq = scope.seq.seq
        inputs = [
            arg.name if isinstance(arg, Value) else seq.const(arg, width).name
            for arg, width in zip(args, widths)
        ]
        outputs = [seq._new_temp(width) for width in out_widths]
        seq.stmts.append(
            Statement(
                Shape(1),
                [out.name for out in outputs],
                out_widths,
                "snippet",
                snippet.name,
                inputs,
            )
        )
        return outputs


class Context:
    """The converter-wide state: the register files, the system registers,
    the constants, the lowered functions, and the collected operations."""

    def __init__(self, reg_x: "RegisterFile", reg_z: "RegisterFile" = None):
        self.reg_x = reg_x
        self.reg_z = reg_z
        self.sysregs: dict[str, SystemRegister] = {}
        self.builtins: dict[str, Function] = {}
        self.constants: dict[str, int] = {}
        self.snippets: list["Snippet"] = []
        self.ops: list["Operation"] = []
        self.env_funcs: list["EnvironmentFunction"] = []
        self.sve_enabled: "EnvironmentFunction" | None = None

    def define_builtin(self, func: FuncDef) -> None:
        self.builtins[func.name] = Function(self, func)

    def collect_op(self, op: "Operation") -> None:
        if op not in self.ops:
            self.ops.append(op)


def _sve_vector_shape(esize: int) -> Shape:
    """The SVE vector shape for the given element width: the per-lane shape
    of the Z registers, `VL = <lanes> * <esize>`.

    The VL is an implementation-defined multiple of 128 (ZCR_ELx.LEN), so the
    lane count is (VL div 128) * (128 div esize): the base part is the static
    per-128-bit chunk, the `VL_div_128` multiplier resolves to VL/128 in the
    consumer (both names are the dynamic constants the consumer derives).
    """
    return Shape(128 // esize, "VL_div_128")


def _sys_reg_read(scope: Scope, name: str) -> Value:
    """Read a system register (kind `sys_reg.read`)."""
    sr = scope.sysregs[name]
    out = scope.seq.seq._new_temp(sr.size)
    scope.seq.seq.stmts.append(
        Statement(Shape(1), [out.name], [sr.size], "sys_reg.read", sr.name, [])
    )
    return out


def _sys_reg_write(scope: Scope, name: str, value: Value) -> None:
    """Write a system register (kind `sys_reg.write`)."""
    scope.seq.seq.stmts.append(
        Statement(Shape(1), [], [], "sys_reg.write", scope.sysregs[name].name,
                  [value.name])
    )


def _sve_enabled_env(ctx: Context) -> "EnvironmentFunction":
    """The shared `sve_enabled` environment function (the 1-bit result).

    The ASL `HaveSVE()` maps to it. The SVE availability depends on the
    implementation (the exception levels), so it belongs to the environment
    functions rather than the standard operations.
    """
    if ctx.sve_enabled is None:
        ctx.sve_enabled = EnvironmentFunction("HaveSVE", [], [], [1])
        ctx.env_funcs.append(ctx.sve_enabled)
    return ctx.sve_enabled


def _check_sve_enabled_env(ctx: Context) -> "EnvironmentFunction":
    """The `CheckSVEEnabled()` environment function (the trap checks).

    Registered once; the ASL body is implementation-defined (the exception
    level trap checks), so it is an environment function.
    """
    for env in ctx.env_funcs:
        if env.name == "CheckSVEEnabled":
            return env
    env = EnvironmentFunction("CheckSVEEnabled", [], [], [])
    ctx.env_funcs.append(env)
    return env


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------

BINOPS = {
    "+": "add",
    "-": "sub",
    "*": "mul",
    "AND": "and_",
    "&&": "and_",
    "||": "orr",
    "&": "and_",
    "OR": "orr",
    "|": "orr",
    "EOR": "xor",
    "XOR": "xor",
    "^": "xor",
    "<<": "lsl",
    ">>": "lsr",
    "MOD": "rem_u",
    "==": "eq",
    "!=": "ne",
    "<": "slt",
    "<=": "sle",
    ">": "sgt",
    ">=": "sge",
}


def _extend_to(
    seq: SnippetBuilder, value: Value | int, width: int, signed: bool = False
) -> Value:
    """Bring a lowered value to the target width (the ASL implicit extension)."""
    if isinstance(value, int):
        return seq.const(value, width)
    if value.width == width:
        return value
    if value.width < width:
        if signed:
            return seq.extend_sign(value, width)
        return seq.extend_zero(value, width)
    return seq.extract_low(value, width)


def _lower_call(
    ctx: Context, scope: Scope, name: str, param, args: list
) -> list[Value | int]:
    """Invoke a lowered shared function (the builtin inlining)."""
    # The SVE availability check — the environment function (the SVE is an
    # implementation detail, so it is not a standard operation).
    if name == "HaveSVE":
        return scope.seq.seq.env(_sve_enabled_env(ctx), [])
    # The MRA call-forms of the accessors: Zeros(N), Ones(N) (the braces
    # omitted — the width is the first argument).
    if name in ("Zeros", "Ones") and param is None and len(args) == 1:
        return [_lower_accessor(ctx, scope, Accessor(name, None, args))]
    # The MRA call-form of the extensions: ZeroExtend(value, width).
    if name in ("ZeroExtend", "SignExtend") and param is None and len(args) == 2:
        seq = scope.seq
        width = _fold(ctx, scope, args[1])
        value = lower_expr(ctx, scope, args[0])
        if not isinstance(width, int):
            raise LowerError(f"{name}(..., {args[1]!r}): non-constant width")
        return [
            seq.extend_zero(value, width)
            if name == "ZeroExtend"
            else seq.extend_sign(value, width)
        ]
    # The IsZeroBit call-form: the zero test.
    if name == "IsZeroBit" and param is None and len(args) == 1:
        seq = scope.seq
        value = lower_expr(ctx, scope, args[0])
        return [seq.eq(value, seq.const(0, _width(value)))]
    # The ASL primitive shifts: LSL/LSR/ASR/ROR(value, shift_amount).
    if name in ("LSL", "LSR", "ASR", "ROR") and len(args) == 2:
        seq = scope.seq
        value = lower_expr(ctx, scope, args[0])
        shift = lower_expr(ctx, scope, args[1])
        if isinstance(shift, int):
            shift = seq.const(shift, _width(value))
        elif shift.width != _width(value):
            shift = seq.extend_zero(shift, _width(value))
        method = {"LSL": "lsl", "LSR": "lsr", "ASR": "asr", "ROR": "ror"}[name]
        return [getattr(seq, method)(value, shift)]
    builtin = scope.builtins.get(name)
    if builtin is None:
        raise LowerError(
            f"call to unsupported function '{name}' "
            "(no pseudocode body was provided for it)"
        )
    lowered_args = [lower_expr(ctx, scope, arg) for arg in args]
    tparam = (
        param
        if isinstance(param, int)
        else (lower_expr(ctx, scope, param) if param is not None else None)
    )
    return builtin(scope, tparam, lowered_args)


def lower_expr(ctx: Context, scope: Scope, node) -> Value | int:
    """Lower an ASL expression into an IR value (or a folded int)."""
    seq = scope.seq

    if isinstance(node, Var):
        if node.name == "VL":
            # The dynamic vector length — the implementation-defined number
            # (128-2048 bits, the ZCR_ELx.LEN configuration).
            return seq.dyn_const("VL", 64)
        return scope.lookup(node.name)

    if isinstance(node, BitLit):
        return seq.const(int(node.pattern, 2), len(node.pattern))

    if isinstance(node, IntLit):
        return seq.const(node.value, 64)

    if isinstance(node, UnOp):
        value = lower_expr(ctx, scope, node.operand)
        if node.op in ("NOT", "~", "!"):
            return seq.not_(value)
        if node.op == "-":
            return seq.neg(value)
        raise LowerError(f"unsupported unary operator '{node.op}'")

    if isinstance(node, BinOp):
        left = lower_expr(ctx, scope, node.lhs)
        right = lower_expr(ctx, scope, node.rhs)
        if node.op == "DIV":
            width = max(_width(left), _width(right))
            return seq.div_u(
                _extend_to(seq, left, width),
                _extend_to(seq, right, width),
                seq.const(0, width),
            )
        method = BINOPS.get(node.op)
        if method is None:
            raise LowerError(f"unsupported binary operator '{node.op}'")
        if node.op in ("==", "!=", "<", "<=", ">", ">="):
            width = max(_width(left), _width(right))
            left = _extend_to(
                seq, left, width, signed=id(node.lhs) in scope.sint_ids
            )
            right = _extend_to(
                seq, right, width, signed=id(node.rhs) in scope.sint_ids
            )
            return getattr(seq, method)(left, right)
        width = max(_width(left), _width(right))
        int_mode = id(node.lhs) in scope.int_ids or id(node.rhs) in scope.int_ids
        if int_mode and node.op in ("+", "-"):
            # The ASL integer arithmetic is unbounded; the next bit is enough
            # to keep the exact sum (the carry), the truncation is explicit.
            width += 1
        left = _extend_to(seq, left, width, signed=id(node.lhs) in scope.sint_ids)
        right = _extend_to(
            seq, right, width, signed=id(node.rhs) in scope.sint_ids
        )
        result = getattr(seq, method)(left, right)
        if int_mode:
            scope.int_ids.add(id(node))
        if id(node.lhs) in scope.sint_ids or id(node.rhs) in scope.sint_ids:
            scope.sint_ids.add(id(node))
        return result

    if isinstance(node, InExpr):
        value = lower_expr(ctx, scope, node.expr)
        result: Value | None = None
        for item in node.patterns:
            member = _extend_to(seq, lower_expr(ctx, scope, item), _width(value))
            eq = seq.eq(value, member)
            result = eq if result is None else seq.orr(result, eq)
        assert result is not None
        return result

    if isinstance(node, Cast):
        return lower_expr(ctx, scope, node.expr)

    if isinstance(node, IfExpr):
        cond = lower_expr(ctx, scope, node.cond)
        if isinstance(cond, int):
            cond = seq.const(cond, 1)
        true_val = lower_expr(ctx, scope, node.then)
        false_val = lower_expr(ctx, scope, node.else_)
        width = max(_width(true_val), _width(false_val))
        return seq.select(
            cond,
            _extend_to(seq, true_val, width),
            _extend_to(seq, false_val, width),
        )

    if isinstance(node, Accessor):
        if node.name in scope.builtins:
            return _lower_call(ctx, scope, node.name, node.param, node.args)[0]
        return _lower_accessor(ctx, scope, node)

    if isinstance(node, Call):
        if node.name in ("UInt", "SInt"):
            value = lower_expr(ctx, scope, node.args[0])
            scope.int_ids.add(id(node))
            if node.name == "SInt":
                scope.sint_ids.add(id(node))
            return value
        if node.name == "IsZero":
            value = lower_expr(ctx, scope, node.args[0])
            return seq.eq(value, seq.const(0, _width(value)))
        if node.name in scope.builtins:
            return _lower_call(ctx, scope, node.name, None, node.args)[0]
        return _lower_call(ctx, scope, node.name, None, node.args)[0]

    if isinstance(node, Dotted):
        return _lower_dotted(ctx, scope, node)

    if isinstance(node, Index):
        if isinstance(node.base, Var) and node.base.name in ("X", "R"):
            # The MRA array form: X[n] — the register read at the full width.
            index = lower_expr(ctx, scope, node.idx)
            return seq.read(scope.reg_x, index)
        if isinstance(node.base, Var) and node.base.name == "Z":
            # The SVE array form: Z[n] — the vector register read.
            return _lower_accessor(ctx, scope, Accessor("Z", None, [node.idx]))
        base = lower_expr(ctx, scope, node.base)
        index = _fold(ctx, scope, node.idx)
        if isinstance(index, int):
            return seq.extract(base, seq.const(index, _width(base)), 1)
        raise LowerError("non-constant bit index")

    if isinstance(node, Slice):
        base = lower_expr(ctx, scope, node.base)
        hi = _fold(ctx, scope, node.hi)
        lo = _fold(ctx, scope, node.lo)
        if isinstance(hi, int) and isinstance(lo, int):
            return seq.extract(base, seq.const(lo, _width(base)), hi - lo + 1)
        raise LowerError("non-constant slice bounds")

    if isinstance(node, Concat):
        items = [lower_expr(ctx, scope, item) for item in node.items]
        result: Value | int = items[0]
        for item in items[1:]:
            result = seq.concat_hi_lo(result, item)
        return result

    raise LowerError(f"unsupported expression node {type(node).__name__}")


def _lower_dotted(ctx: Context, scope: Scope, node: Dotted) -> Value | int:
    """Lower PSTATE.[N,Z,C,V] reads (the single-flag reads and the full vector).

    The NZCV flags are the [31:28] bits of the NZCV system register
    (regs.asl: `__register 32 { 31:31 N, 30:30 Z, 29:29 C, 28:28 V } NZCV;`).
    """
    seq = scope.seq
    if isinstance(node.base, Var) and node.base.name == "PSTATE":
        order = ["N", "Z", "C", "V"]
        flags = node.fields if node.fields is not None else [node.field]
        value = _sys_reg_read(scope, "NZCV")
        if flags == order:
            return seq.extract(value, seq.const(28, _width(value)), 4)
        if len(flags) == 1 and flags[0] in order:
            return seq.extract(
                value, seq.const(31 - order.index(flags[0]), _width(value)), 1
            )
        raise LowerError(f"unsupported PSTATE access {flags}")
    raise LowerError(f"unsupported dotted access '{node.base}'")


def _lower_accessor(ctx: Context, scope: Scope, node: Accessor) -> Value | int:
    """Lower a state/builtin accessor: X{ds}(n), SP{ds}(), Zeros{N}, UInt(x), ..."""
    seq = scope.seq
    name = node.name

    if name == "Z":
        # The SVE vector register read: 16VL_div_128 8 operand1 = read Z n;
        # (the per-lane shape — see _sve_vector_shape).
        esize = scope.lookup("esize")
        if not isinstance(esize, int):
            raise LowerError(f"Z read: non-constant esize ({esize!r})")
        index = lower_expr(ctx, scope, node.args[0])
        out = seq.seq._new_temp(esize)
        seq.seq.stmts.append(
            Statement(_sve_vector_shape(esize), [out.name], [esize], "read", "Z", [index.name])
        )
        return out

    if name == "X":
        index = lower_expr(ctx, scope, node.args[0])
        value = seq.read(scope.reg_x, index)
        if node.param is not None:
            datasize = _fold(ctx, scope, node.param)
            if not isinstance(datasize, int):
                raise LowerError(f"X{{{node.param}}}: non-constant datasize")
            if datasize < 64:
                value = seq.extract_low(value, datasize)
        return value

    if name == "SP":
        value = seq.read(scope.reg_x, seq.const(31, 64))
        if node.param is not None:
            datasize = _fold(ctx, scope, node.param)
            if not isinstance(datasize, int):
                raise LowerError(f"SP{{{node.param}}}: non-constant datasize")
            if datasize < 64:
                value = seq.extract_low(value, datasize)
        return value

    if name in ("Zeros", "Ones"):
        width_node = node.param if node.param is not None else (
            node.args[0] if node.args else None
        )
        if width_node is None:
            raise LowerError(f"{name}: missing width")
        width = _fold(ctx, scope, width_node)
        if not isinstance(width, int):
            raise LowerError(f"{name}: non-constant width")
        if name == "Zeros":
            return seq.const(0, width)
        return seq.const((1 << width) - 1, width)

    if name in ("ZeroExtend", "SignExtend"):
        width = _fold(ctx, scope, node.param)
        if not isinstance(width, int):
            raise LowerError(f"{name}{{}}: non-constant width")
        value = lower_expr(ctx, scope, node.args[0])
        if name == "ZeroExtend":
            return seq.extend_zero(value, width)
        return seq.extend_sign(value, width)

    if name in ("UInt", "SInt"):
        return lower_expr(ctx, scope, node.args[0])

    if name == "IsZeroBit":
        value = lower_expr(ctx, scope, node.args[0])
        return seq.eq(value, seq.const(0, _width(value)))

    raise LowerError(f"unsupported accessor '{name}'")


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------

_WRITTEN_FLAGS = ("N", "Z", "C", "V")


def _lower_sve_for(ctx: Context, scope: Scope, node: ForStmt) -> None:
    """The SVE elementwise pattern: `for e = 0 to elements-1` with the
    Elem[result, e, esize] = Elem[a, e, esize] OP Elem[b, e, esize] body —
    collapses into the ONE vector op over the lane shape."""
    seq = scope.seq
    if node.name != "e":
        raise LowerError(
            f"unsupported for-loop: {node.name} = {node.start} to {node.end}"
        )
    write = node.body[-1]
    if not (
        isinstance(write, asl.AssignStmt)
        and isinstance(write.target, Accessor)
        and write.target.name == "Elem"
        and isinstance(write.value, asl.BinOp)
        and write.value.op in ("+", "-", "*")
    ):
        raise LowerError(f"unsupported elementwise body: {write!r}")
    # The operand mapping: the element lets bind the Elem[operand, e, esize] reads.
    operand_names: dict[str, str] = {}
    for stmt in node.body[:-1]:
        if (
            isinstance(stmt, asl.LetStmt)
            and isinstance(stmt.value, Accessor)
            and stmt.value.name == "Elem"
        ):
            operand_names[stmt.name] = stmt.value.args[0].name
    lhs, rhs = write.value.lhs, write.value.rhs
    a = scope.lookup(operand_names[lhs.name])
    b = scope.lookup(operand_names[rhs.name])
    esize = scope.lookup("esize")
    if not isinstance(esize, int):
        raise LowerError(f"non-constant esize ({esize!r})")
    kind_cls = {"+": Add, "-": Sub, "*": Mul}[write.value.op]
    op = kind_cls(esize)
    out = seq.seq._new_temp(esize)
    seq.seq.add_op(op, [a.name, b.name], [out.name], shape=_sve_vector_shape(esize))
    ctx.collect_op(op)
    scope.bind(write.target.args[0].name, out)


def _lower_write(ctx: Context, scope: Scope, lhs, value: Value | int) -> None:
    """Lower an ASL assignment to the state: X{ds}(n) = v / PSTATE.[...] = v."""
    seq = scope.seq

    if isinstance(lhs, Accessor) and lhs.name == "Z":
        # The SVE vector register write: 16VL_div_128 = write Z <d> <result>;
        index = lower_expr(ctx, scope, lhs.args[0])
        seq.write(ctx.reg_z, index, value, shape=_sve_vector_shape(_width(value)))
        return

    if isinstance(lhs, Index) and isinstance(lhs.base, Var) and lhs.base.name == "Z":
        # The MRA array form: Z[d] = result — the vector register write.
        index = lower_expr(ctx, scope, lhs.idx)
        seq.write(ctx.reg_z, index, value, shape=_sve_vector_shape(_width(value)))
        return

    if isinstance(lhs, Accessor) and lhs.name == "X":
        index = lower_expr(ctx, scope, lhs.args[0])
        value = _extend_to(seq, value, 64)
        seq.write(scope.reg_x, index, value)
        return

    if isinstance(lhs, Index) and isinstance(lhs.base, Var) and lhs.base.name in ("X", "R"):
        # The MRA array form: X[d] = result — the register write.
        index = lower_expr(ctx, scope, lhs.idx)
        value = _extend_to(seq, value, 64)
        seq.write(scope.reg_x, index, value)
        return

    if isinstance(lhs, Accessor) and lhs.name == "SP":
        seq.write(scope.reg_x, seq.const(31, 64), value)
        return

    if isinstance(lhs, Dotted) and isinstance(lhs.base, Var) and lhs.base.name == "PSTATE":
        flags = lhs.fields if lhs.fields is not None else [lhs.field]
        if flags == list(_WRITTEN_FLAGS):
            # The full [N,Z,C,V] write: merge into the [31:28] bits of NZCV.
            old = _sys_reg_read(scope, "NZCV")
            merged = seq.insert(
                old, _extend_to(seq, value, 4), seq.const(28, _width(old))
            )
            _sys_reg_write(scope, "NZCV", merged)
            return
        if len(flags) == 1 and flags[0] in _WRITTEN_FLAGS:
            # The single-flag write: merge the bit into its NZCV position.
            bit = 31 - _WRITTEN_FLAGS.index(flags[0])
            old = _sys_reg_read(scope, "NZCV")
            merged = seq.insert(
                old, _extend_to(seq, value, 1), seq.const(bit, _width(old))
            )
            _sys_reg_write(scope, "NZCV", merged)
            return
        raise LowerError(f"unsupported PSTATE write {flags}")

    if isinstance(lhs, Var):
        scope.bind(lhs.name, value)
        scope.last = value
        return

    raise LowerError(f"unsupported assignment target {type(lhs).__name__}")


def lower_stmt(ctx: Context, scope: Scope, node) -> None:
    """Lower one ASL statement."""
    seq = scope.seq

    if isinstance(node, LetStmt):
        if node.name == "elements":
            # The lane count (VL DIV esize): the vector shapes already carry
            # the lane count, and the for-range is structural, so the value
            # itself is not lowered into the IR. A semantics that uses
            # `elements` as a value would fail the lookup honestly.
            scope.types[node.name] = node.typ
            return
        if node.typ == "bits(VL)":
            # The SVE vector let: bits(VL) operand1 = Z[n]; — the vector read.
            value = lower_expr(ctx, scope, node.value)
            scope.bind(node.name, value)
            scope.types[node.name] = node.typ
            return
        if (
            isinstance(node.value, (Accessor, Call))
            and node.value.name in ("ZeroExtend", "SignExtend")
            and getattr(node.value, "param", None) is None
        ):
            # ZeroExtend{} without the explicit width: the width comes from
            # the let's declared type (the ASL contextual extension).
            width = _type_width(ctx, scope, node.typ)
            arg = lower_expr(ctx, scope, node.value.args[0])
            value = (
                seq.extend_zero(arg, width)
                if node.value.name == "ZeroExtend"
                else seq.extend_sign(arg, width)
            )
            scope.bind(node.name, value)
        else:
            value = node.value
            if (
                isinstance(value, (Accessor, Call))
                and getattr(value, "param", None) is None
                and value.name in scope.builtins
                and node.typ is not None
                and node.typ.startswith("bits(")
            ):
                # The ret-type-driven parametric call: the bits(N) of the
                # declared type binds the function's N (e.g. ShiftReg).
                tparam = _type_width(ctx, scope, node.typ)
                results = _lower_call(ctx, scope, value.name, tparam, value.args)
                value = results[0]
            else:
                value = _fold(ctx, scope, node.value)
            if node.typ is not None:
                width = _type_width(ctx, scope, node.typ)
                if isinstance(value, Value) and value.width > width:
                    value = seq.extract_low(value, width)
            scope.bind(node.name, value)
        if node.typ is not None:
            scope.types[node.name] = node.typ
        return

    if isinstance(node, VarStmt):
        for name in node.names:
            scope.bind(name, None)
            if node.typ is not None:
                scope.types[name] = node.typ
        return

    if isinstance(node, AssignStmt):
        if (
            isinstance(node.target, Var)
            and node.target.name in scope.types
            and isinstance(node.value, (Accessor, Call))
            and node.value.name in ("ZeroExtend", "SignExtend")
            and getattr(node.value, "param", None) is None
        ):
            # The contextual extension: the width comes from the declared type.
            width = _type_width(ctx, scope, scope.types[node.target.name])
            arg = lower_expr(ctx, scope, node.value.args[0])
            value = (
                seq.extend_zero(arg, width)
                if node.value.name == "ZeroExtend"
                else seq.extend_sign(arg, width)
            )
        else:
            value = lower_expr(ctx, scope, node.value)
            if isinstance(node.target, Var) and node.target.name in scope.types:
                width = _type_width(ctx, scope, scope.types[node.target.name])
                if isinstance(value, Value) and value.width > width:
                    value = seq.extract_low(value, width)
        _lower_write(ctx, scope, node.target, value)
        return

    if isinstance(node, MultiAssignStmt):
        fn = node.fn
        results = _lower_call(ctx, scope, fn.name, getattr(fn, "param", None), fn.args)
        for target, value in zip(node.targets, results):
            if isinstance(target, Discard):
                continue
            _lower_write(ctx, scope, target, value)
        return

    if isinstance(node, IfStmt):
        _lower_if(ctx, scope, node)
        return

    if isinstance(node, CaseStmt):
        _lower_case(ctx, scope, node)
        return

    if isinstance(node, ForStmt):
        _lower_sve_for(ctx, scope, node)
        return

    if isinstance(node, ReturnStmt):
        scope.ret = [lower_expr(ctx, scope, value) for value in node.values]
        return

    # The statement calls: the SVE availability check lowers to the
    # `sve_enabled` operation; anything else is a hard failure (the policy:
    # no silent drops — the whole ASL body must reach the IR).
    if isinstance(node, CallStmt):
        if isinstance(node.call, (Call, Accessor)) and node.call.name == "CheckSVEEnabled":
            seq.seq.env(_check_sve_enabled_env(ctx), [])
            return
        raise LowerError(f"unsupported statement call {node.call!r}")
    if isinstance(node, (asl.AssertStmt, PassStmt)):
        raise LowerError(f"unsupported statement {type(node).__name__}")

    raise LowerError(f"unsupported statement {type(node).__name__}")


def _lower_case(ctx: Context, scope: Scope, node: CaseStmt) -> None:
    """Lower a case statement into a select chain.

    The PoC cases take one of two shapes, both handled by the lowering:
    the value-producing form (every when-body returns) and the rebinding
    form (every when-body assigns the same variable). The patterns are the
    literal strings ('0'/'1'/'xx'), possibly negated ('!').
    """
    if not node.whens:
        return
    subject = lower_expr(ctx, scope, node.expr)
    width = _width(subject)
    conditions: list[Value] = []
    children: list[Scope] = []
    for patterns, body in node.whens:
        conditions.append(_pattern_match(scope, subject, patterns, width))
        children.append(_lower_case_body(ctx, scope, body))

    # The value-producing form: the case stands for the returned value.
    if all(body_returns(body) for _, body in node.whens):
        value: Value | int | None = None
        for cond, child in reversed(list(zip(conditions, children))):
            result = child.ret[0]
            if value is None:
                value = result
            else:
                w = max(_width(result), _width(value))
                value = scope.seq.select(
                    cond,
                    _extend_to(scope.seq, result, w),
                    _extend_to(scope.seq, value, w),
                )
        assert value is not None
        scope.ret = [value]
        return

    # The rebinding form: every variable the bodies assign is merged with a
    # per-variable select chain.
    assigned: set[str] = set()
    for _, body in node.whens:
        for stmt in body:
            if isinstance(stmt, AssignStmt) and isinstance(stmt.target, Var):
                assigned.add(stmt.target.name)
    for name in assigned:
        value: Value | int | None = None
        for cond, child in reversed(list(zip(conditions, children))):
            result = child.vars.get(name)
            if result is None:
                continue
            if value is None:
                value = result
            else:
                w = max(_width(result), _width(value))
                value = scope.seq.select(
                    cond,
                    _extend_to(scope.seq, result, w),
                    _extend_to(scope.seq, value, w),
                )
        if value is not None:
            scope.bind(name, value)


def _lower_case_body(ctx: Context, scope: Scope, body: list) -> Scope:
    child = Scope(
        scope.seq,
        scope.builtins,
        scope.reg_x,
        scope.sysregs,
        params=dict(scope.vars),
        constants=scope.constants,
        names=scope.names,
    )
    child.types = dict(scope.types)
    for stmt in body:
        lower_stmt(ctx, child, stmt)
    return child


def _case_bound_var(node: CaseStmt) -> str | None:
    """The single variable every when-body assigns (the rebinding form)."""
    names: set[str] | None = None
    for _, body in node.whens:
        assigned = {
            stmt.target.name
            for stmt in body
            if isinstance(stmt, AssignStmt) and isinstance(stmt.target, Var)
        }
        if not assigned:
            return None
        names = assigned if names is None else (names & assigned)
    return next(iter(names)) if names and len(names) == 1 else None


def body_returns(body: list) -> bool:
    return any(isinstance(stmt, ReturnStmt) for stmt in body)


def _pattern_match(
    scope: Scope, subject: Value, patterns: list[str], width: int
) -> Value:
    """The condition of one case branch: the subject matches the patterns.

    The single-pattern case is the eq against the literal (with the x-bits as
    the don't-cares); the enum-member patterns resolve via the constants; the
    negated patterns invert the test.
    """
    seq = scope.seq
    if isinstance(subject, int):
        subject = seq.const(subject, width)
    if len(patterns) != 1:
        raise LowerError("multi-position case patterns are not lowered yet")
    pattern = patterns[0]
    negated = pattern.startswith("!")
    if negated:
        pattern = pattern[1:]
    if pattern == "_":
        result = seq.const(1, 1)
        return seq.not_(result) if negated else result
    if pattern.startswith("0x"):
        value = int(pattern, 16)
        text = f"{value:0{width}b}"
    elif all(ch in "01x" for ch in pattern):
        text = pattern
    else:
        value = scope.constants.get(pattern)
        if value is None:
            raise LowerError(f"unknown case pattern '{pattern}'")
        text = f"{value:0{width}b}"
    if len(text) > width:
        raise LowerError(f"case pattern '{pattern}' wider than the subject")
    text = text.zfill(width)
    fixed = 0
    mask = 0
    for i, ch in enumerate(reversed(text)):
        if ch in "01":
            fixed |= int(ch) << i
            mask |= 1 << i
    matched = seq.and_(subject, seq.const(mask, width))
    result = seq.eq(matched, seq.const(fixed, width))
    return seq.not_(result) if negated else result


def _type_width(ctx: Context, scope: Scope, typ: str | None) -> int:
    """Width implied by an ASL type text: bits(N), bit, or integer{}."""
    if typ is None:
        raise LowerError("missing type")
    if typ in ("integer{}", "integer"):
        return 64
    if typ in ("bit", "boolean"):
        return 1
    if typ in ("ShiftType", "LogicalOp"):
        return 2
    if typ.startswith("bits(") and typ.endswith(")"):
        inner = typ[5:-1]
        if inner.isdigit():
            return int(inner)
        value = _fold(ctx, scope, Var(inner))
        if isinstance(value, int):
            return value
        raise LowerError(f"non-constant width in type '{typ}'")
    raise LowerError(f"unsupported type '{typ}'")


def _fold(ctx: Context, scope: Scope, node) -> Value | int:
    """Lower a let-bound expression, folding the constant subexpressions.

    The decode-time lets (datasize, sf, N, ...) are pure integer arithmetic on
    the constants: they become Python ints. Everything that touches a runtime
    value stays an IR value.
    """
    try:
        return _fold_int(ctx, scope, node)
    except LowerError:
        return lower_expr(ctx, scope, node)


def _fold_int(ctx: Context, scope: Scope, node) -> int:
    """Fold a constant integer expression; raise LowerError if not constant."""
    if isinstance(node, IntLit):
        return node.value
    if isinstance(node, BitLit):
        return int(node.pattern, 2)
    if isinstance(node, Var):
        value = scope.lookup(node.name)
        if isinstance(value, int):
            return value
        raise LowerError("not constant")
    if isinstance(node, UnOp):
        operand = _fold_int(ctx, scope, node.operand)
        if node.op == "-":
            return -operand
        if node.op == "NOT":
            return ~operand
        raise LowerError("not constant")
    if isinstance(node, BinOp):
        left = _fold_int(ctx, scope, node.lhs)
        right = _fold_int(ctx, scope, node.rhs)
        ops = {
            "+": lambda a, b: a + b,
            "-": lambda a, b: a - b,
            "*": lambda a, b: a * b,
            "<<": lambda a, b: a << b,
            ">>": lambda a, b: a >> b,
            "==": lambda a, b: int(a == b),
            "!=": lambda a, b: int(a != b),
            "<": lambda a, b: int(a < b),
            "<=": lambda a, b: int(a <= b),
            ">": lambda a, b: int(a > b),
            ">=": lambda a, b: int(a >= b),
            "AND": lambda a, b: a & b,
            "OR": lambda a, b: a | b,
            "EOR": lambda a, b: a ^ b,
            "DIV": lambda a, b: a // b,
            "MOD": lambda a, b: a % b,
        }
        if node.op not in ops:
            raise LowerError("not constant")
        return ops[node.op](left, right)
    if isinstance(node, Cast):
        return _fold_int(ctx, scope, node.expr)
    if isinstance(node, Index):
        base = _fold_int(ctx, scope, node.base)
        idx = _fold_int(ctx, scope, node.idx)
        return (base >> idx) & 1
    if isinstance(node, Slice):
        base = _fold_int(ctx, scope, node.base)
        hi = _fold_int(ctx, scope, node.hi)
        lo = _fold_int(ctx, scope, node.lo)
        return (base >> lo) & ((1 << (hi - lo + 1)) - 1)
    if isinstance(node, IfExpr):
        cond = _fold_int(ctx, scope, node.cond)
        return _fold_int(ctx, scope, node.then if cond else node.else_)
    if isinstance(node, Call) and node.name in ("UInt", "SInt"):
        return _fold_int(ctx, scope, node.args[0])
    if isinstance(node, Accessor) and node.name == "UInt":
        return _fold_int(ctx, scope, node.args[0])
    raise LowerError("not constant")


def _lower_if(ctx: Context, scope: Scope, node: IfStmt) -> None:
    """Lower an if statement.

    The PoC forms: the Decode guards (if ... then UNDEFINED; — no IR effect),
    the guarded X/SP write (the SP lives at the index 31 of the X file), the
    conditional single write (if setflags then PSTATE = v; — the select over
    the old value), and the rebinding if (the branch scopes merged with the
    selects).
    """
    if len(node.then) == 1 and isinstance(node.then[0], asl.CallStmt):
        call = node.then[0].call
        if isinstance(call, asl.Var) and call.name == "UNDEFINED" and not node.else_:
            return
        if isinstance(call, asl.Call) and call.name == "EndOfDecode" and not node.else_:
            return
    if (
        len(node.then) == 1
        and len(node.else_) == 1
        and isinstance(node.then[0], asl.AssignStmt)
        and isinstance(node.else_[0], asl.AssignStmt)
    ):
        then_lhs = node.then[0].target
        else_lhs = node.else_[0].target
        then_sp = isinstance(then_lhs, Accessor) and then_lhs.name == "SP"
        else_sp = isinstance(else_lhs, Accessor) and else_lhs.name == "SP"
        if (then_sp and else_lhs is not None) or (else_sp and then_lhs is not None):
            # The X and SP writes target the same register file; keep the X one.
            stmt = node.else_[0] if then_sp else node.then[0]
            lower_stmt(ctx, scope, stmt)
            return

    cond = lower_expr(ctx, scope, node.cond)
    if isinstance(cond, int):
        cond = scope.seq.const(cond, 1)

    # The conditional single write: if setflags then PSTATE.[N,Z,C,V] = nzcv;
    if not node.else_ and len(node.then) == 1 and isinstance(node.then[0], asl.AssignStmt):
        target = node.then[0].target
        old = lower_expr(ctx, scope, target)
        new = lower_expr(ctx, scope, node.then[0].value)
        width = max(_width(old), _width(new))
        merged = scope.seq.select(
            cond,
            _extend_to(scope.seq, new, width),
            _extend_to(scope.seq, old, width),
        )
        _lower_write(ctx, scope, target, merged)
        return

    # The rebinding form: the branch scopes merged with the selects.
    then_scope = _branch_scope(ctx, scope)
    for stmt in node.then:
        if _is_state_write(stmt):
            raise LowerError("if statement with a state write in the branch")
        lower_stmt(ctx, then_scope, stmt)
    else_scope = _branch_scope(ctx, scope)
    for stmt in node.else_:
        if _is_state_write(stmt):
            raise LowerError("if statement with a state write in the branch")
        lower_stmt(ctx, else_scope, stmt)
    # Only the variables the branches actually assign are merged; the
    # untouched bindings (the constants, the operands) stay as they are.
    bound = {
        stmt.target.name
        for stmt in list(node.then) + list(node.else_)
        if isinstance(stmt, asl.AssignStmt) and isinstance(stmt.target, asl.Var)
    }
    for name in bound:
        then_value = then_scope.vars.get(name)
        else_value = else_scope.vars.get(name)
        if then_value is None or else_value is None:
            continue
        width = max(_width(then_value), _width(else_value))
        merged = scope.seq.select(
            cond,
            _extend_to(scope.seq, then_value, width),
            _extend_to(scope.seq, else_value, width),
        )
        scope.bind(name, merged)


def _is_state_write(stmt) -> bool:
    """An assignment to the architectural state (the registers or the flags)."""
    if not isinstance(stmt, asl.AssignStmt):
        return False
    target = stmt.target
    if isinstance(target, (Accessor, Index)):
        return True
    if isinstance(target, Dotted):
        return True
    return False


def _branch_scope(ctx: Context, scope: Scope) -> Scope:
    child = Scope(
        scope.seq,
        scope.builtins,
        scope.reg_x,
        scope.sysregs,
        params=dict(scope.vars),
        constants=scope.constants,
        names=scope.names,
    )
    child.types = dict(scope.types)
    child.int_ids = set(scope.int_ids)
    child.sint_ids = set(scope.sint_ids)
    return child


def lower_function(ctx: Context, func: FuncDef) -> None:
    """Register a shared ASL function for the later inlining at the call sites."""
    ctx.define_builtin(func)


def lower_body(
    ctx: Context, builder: SnippetBuilder, stmts: list, params: dict[str, Value]
) -> Scope:
    """Lower a semantic body (the Execute section) into the given builder."""
    scope = Scope(builder, ctx.builtins, ctx.reg_x, ctx.sysregs, params=params)
    for stmt in stmts:
        lower_stmt(ctx, scope, stmt)
    return scope
