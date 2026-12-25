from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, NamedTuple, Optional

from lira import ir_ops as O
from lira.arch import Attribute, EnvironmentFunction, Shape, Snippet
from lira.ir import Statement
from lira.ir_builder import ArchBuilder, SnippetBuilder, Value
from lira.ir_ser_txt import serialize_statement_seq
from lira.ir_std import StmtKind

from asl2lira import arch_model
from asl2lira.ast import nodes as A
from asl2lira.ast import visitor as av
from asl2lira.ast.enums import AslBinop, AslLitKind, AslUnop, AslValKind
from asl2lira.errors import AslError, AslUnsupportedError

from asl2lira.translate.const_fold import _type_width_static, eval_const, type_width
from asl2lira.translate.helpers import (
    _concat,
    _CONSTRAINT_CALLS,
    _NOOP_CALLS,
    _contains_constraint,
    _fn_key,
    _is_sint_view,
    _join_shapes,
    _lit_int,
    _pat_mask,
    _sign_extend,
    _zero_extend,
    TRANSLATOR_ACCESSORS,
)

# NOTE: ASL call names sharing one ``_call_*`` dispatcher
_CALL_ALIASES: dict[str, str] = {
    "UInt": "IntView",
    "SInt": "IntView",
    "LSL": "Shift",
    "LSR": "Shift",
    "ASR": "Shift",
    "ROR": "Shift",
    "Z": "ZVRead",  # Z{}
    "V": "ZVRead",  # V{}
    "SP_EL0": "SPELx",
    "SP_EL1": "SPELx",
    "SP_EL2": "SPELx",
    "SP_EL3": "SPELx",
}


class _EnvCall(NamedTuple):
    func: EnvironmentFunction
    args: list[Value]


class _RegWrite(NamedTuple):
    rf: object
    rsi: Value
    value: Value


class _SysRegWrite(NamedTuple):
    sr: object
    field: object
    value: Value


@dataclass
class Translator:
    # NOTE: Statement classes with no LIRA semantics
    STMT_NOOP: ClassVar[frozenset] = frozenset(
        {
            A.AssertStmt,
            A.Pass,
            A.Unreachable,
            A.Print,
            A.Pragma,
        }
    )

    sb: SnippetBuilder
    consts: dict[str, int] = field(default_factory=dict)
    env: dict[str, Value] = field(default_factory=dict)
    value_types: dict[str, AslValKind] = field(default_factory=dict)
    env_funcs: dict[str, EnvironmentFunction] = field(default_factory=dict)
    enums: dict[str, int] = field(default_factory=dict)
    sys_regs: dict = field(default_factory=dict)
    factory: Optional[FunctionFactory] = None

    # NOTE: arch.asl global var names
    globals_: frozenset = frozenset()
    # NOTE: in helper/accessor bodies it means implementation-defined -> env fallback.
    allow_arbitrary: bool = False
    _writes: set[str] = field(default_factory=set)
    _side_effects: list = field(default_factory=list)
    # NOTE: Deferred side effects: inside if/case branches writes and env calls
    # NOTE: are recorded, so the merge point emits cond.write/cond.env (or select-merge).
    _defer_side_effects: bool = False
    # NOTE: Helper-snippet return widths; empty = statement-list context.
    ret_widths: list[int] = field(default_factory=list)
    # NOTE: Per-return integer flags (translate in int_mode); filled by the factory.
    ret_ints: list[bool] = field(default_factory=list)
    # NOTE: Deferred returns: a (cond, values) chain; if/case merges
    # NOTE: compose guards, _emit_returns folds it into a select-chain.
    returns: list = field(default_factory=list)
    # Vector context: set when the current snippet's execute body contains
    # a lane loop (``for e = 0 to elements-1``).
    _vector: Optional[dict] = None
    _loop_var: Optional[str] = None
    vshape: dict[str, Shape] = field(default_factory=dict)  # value -> Shape

    def bind(self, name: str, value: Value, ty: Optional[str] = None):
        self.env[name] = value
        if ty is not None:
            self.value_types[name] = ty
        self._writes.add(name)

    # -- vector support -------------------------------------------------------

    def _shape_of(self, v: Value) -> Optional[Shape]:
        return self.vshape.get(v.name)

    def _is_vec(self, v: Value) -> bool:
        return self.vshape.get(v.name) is not None

    def _lane_op(
        self, op_cls, width_args, args: list[Value], out_bits: int, shape: Shape
    ) -> Value:
        """Emit a per-lane elementwise op."""
        op = self.sb._cache_op(op_cls, *width_args)
        out = self.sb.op(op, args, shape)
        assert out.width == out_bits
        self.vshape[out.name] = shape
        return out

    def _broadcast(self, v: Value, shape: Shape) -> Value:
        """Broadcast scalar *v* across *shape* (kind='broadcast')."""
        out = self.sb.broadcast(v, shape)
        self.vshape[out.name] = shape
        return out

    def _vread(self, rf, idx: Value, width: int, shape: Shape) -> Value:
        """Per-lane register read (explicit lane width)."""
        out = self.sb.read(rf, idx, shape, width=width)
        self.vshape[out.name] = shape
        return out

    def _vwrite(self, rf, idx: Value, value: Value, shape: Shape):
        self.sb.write(rf, idx, value, shape)

    def _lanes_conv(self, v: Value, width: int, shape: Shape, op_cls) -> Value:
        if not self._is_vec(v):
            v = self._broadcast(v, shape)
        if v.width == width:
            return v
        op = self.sb._cache_op(op_cls, v.width, width)
        out = self.sb.op(op, [v], shape)
        self.vshape[out.name] = shape
        return out

    def _zero_extend_lanes(self, v: Value, width: int, shape: Shape) -> Value:
        return self._lanes_conv(v, width, shape, O.ExtendZero)

    def _sign_extend_lanes(self, v: Value, width: int, shape: Shape) -> Value:
        return self._lanes_conv(v, width, shape, O.ExtendSign)

    def _extract_low_lanes(self, v: Value, width: int, shape: Shape) -> Value:
        return self._lanes_conv(v, width, shape, O.ExtractLow)

    def _select(self, cond: Value, a: Value, b: Value, signed: bool = False) -> Value:
        sb = self.sb
        sh = _join_shapes(self._shape_of(a), self._shape_of(b))
        w = max(a.width, b.width)
        if sh is None:
            ext = _sign_extend if signed else _zero_extend
            return sb.select(cond, ext(sb, a, w), ext(sb, b, w))
        ext = self._sign_extend_lanes if signed else self._zero_extend_lanes
        a = ext(a, w, sh)
        b = ext(b, w, sh)
        c = self._extract_low_lanes(cond, 1, sh)
        op = sb._cache_op(O.Select, w)
        out = sb.op(op, [c, a, b], sh)
        self.vshape[out.name] = sh
        return out

    def _signed_operand(self, expr, op_mode: bool) -> bool:
        return (
            op_mode
            or _is_sint_view(expr)
            or (
                isinstance(expr, A.Var)
                and self.value_types.get(expr.name) == AslValKind.INT
            )
        )

    def _snippet_call(
        self,
        snip: str,
        args: list[Value],
        out_widths: list[int],
        in_widths: Optional[list[int]] = None,
        shape: Optional[Shape] = None,
    ) -> list[Value]:
        """Emit a snippet call (kind='snippet') with N return values."""
        sb = self.sb
        if in_widths is not None:
            args = [self._fit_width(v, w, shape) for v, w in zip(args, in_widths)]
        outs = [sb.seq._new_temp(w) for w in out_widths]
        sb.seq.stmts.append(
            Statement(
                shape if shape is not None else Shape(1),
                [o.name for o in outs],
                list(out_widths),
                StmtKind.SNIPPET,
                snip,
                [v.name for v in args],
            )
        )
        if shape is not None:
            for o in outs:
                self.vshape[o.name] = shape
        return outs

    def _fit_width(self, v: Value, width: int, shape: Optional[Shape]) -> Value:
        """Fit a call argument to the callee's declared input width."""
        if v.width == width:
            return v
        if shape is not None:
            op = O.ExtractLow if v.width > width else O.ExtendZero
            return self._lanes_conv(v, width, shape, op)
        return (
            self.sb.extract_low(v, width)
            if v.width > width
            else _zero_extend(self.sb, v, width)
        )

    # -- call resolution ------------------------------------------------------

    def _const_params(self, params) -> Optional[list[int]]:
        pvals = [eval_const(p, self.consts, self.enums) for p in (params or [])]
        return None if any(pv is None for pv in pvals) else pvals

    def _resolve_call(
        self,
        name: str,
        args: list[Value],
        pvals: list[int],
        pos,
        shape: Optional[Shape] = None,
        arg_widths: Optional[list[int]] = None,
        vec_args: Optional[list[bool]] = None,
    ) -> tuple[StmtKind, object, Optional[list[int]], Optional[list[int]]]:
        """Classify and instantiate a call."""
        key = _fn_key(name, pvals)
        func = self.env_funcs.get(key)
        if func is not None:
            return StmtKind.ENV, func, None, None
        if self.factory is None:
            raise AslUnsupportedError(f"call {name}", pos)
        fn = self.factory.funcs.get(name)
        if fn is not None and fn.qualifier == "noreturn":
            # noreturn diverts control; a snippet call would fall through -> env
            raise AslUnsupportedError(f"noreturn call {name}", pos)
        if fn is None and name in self.sys_regs:
            # bare whole-register sysreg read: not representable as
            # sys_reg.read (per-field)
            raise AslUnsupportedError(f"whole-register sysreg call {name}", pos)
        if fn is None and self.factory._accessor_for(name, len(args)) is None:
            raise AslUnsupportedError(f"call {name}", pos)
        try:
            snip, retw, in_widths = self.factory.build_snippet(
                name,
                pvals,
                nargs=len(args),
                shape=shape,
                arg_widths=arg_widths,
                vec_args=vec_args,
            )
        except AslUnsupportedError:
            func = self.factory.env(name, pvals, nargs=len(args))
            self.env_funcs[key] = func
            return StmtKind.ENV, func, None, None

        return StmtKind.SNIPPET, snip, retw, in_widths

    # -- side effects ---------------------------------------------------------

    def _emit_env_call(self, func: EnvironmentFunction, args: list[Value]):
        if self._defer_side_effects:
            self._side_effects.append(_EnvCall(func, args))
            return
        self.sb.env(func, args)

    def _emit_reg_write(self, rf, rsi: Value, value: Value):
        if self._defer_side_effects:
            self._side_effects.append(_RegWrite(rf, rsi, value))
            return
        self.sb.write(rf, rsi, value, Shape(1))

    def _emit_sys_reg_write(self, sr, field, value: Value):
        if self._defer_side_effects:
            self._side_effects.append(_SysRegWrite(sr, field, value))
            return
        self.sb.sys_reg_write(sr, field, value)

    # -- expressions ----------------------------------------------------------

    def translate_expr(self, expr: A.Expr, int_mode: bool = False) -> Value:
        m = getattr(self, f"_t_{type(expr).__name__}", None)
        if m is None:
            raise AslUnsupportedError(f"expr {type(expr).__name__}", expr.pos)
        return m(expr, int_mode)

    def _t_Literal(self, expr: A.Literal, int_mode: bool) -> Value:
        sb = self.sb
        if expr.kind == AslLitKind.INT:
            return sb.const(_lit_int(expr.value), 32)
        if expr.kind == AslLitKind.BITS:
            # bit patterns may carry spaces for readability: '000 011'
            bv = expr.value.replace(" ", "")
            return sb.const(int(bv, 2), len(bv))
        if expr.kind == AslLitKind.BOOL:
            return sb.const(1 if expr.value in (True, "TRUE") else 0, 1)
        raise AslUnsupportedError(f"literal kind {expr.kind}", expr.pos)

    def _t_Var(self, expr: A.Var, int_mode: bool) -> Value:
        sb = self.sb
        v = self.env.get(expr.name)
        if v is not None:
            return v
        c = self.consts.get(expr.name)
        if c is not None:
            return sb.const(c, 32)
        if expr.name in self.enums:
            return sb.const(self.enums[expr.name], 32)
        if expr.name in self.globals_ and expr.name not in self.sys_regs:
            # arch.asl globals (besides PSTATE/sysregs) are not translatable -> env function
            raise AslUnsupportedError(f"global variable {expr.name}", expr.pos)
        if expr.name == arch_model.VL:
            # SVE vector length: runtime dynamic constant (128 * VL_div_128)
            return sb.dyn_const(arch_model.VL, 32)
        raise AslUnsupportedError(f"undefined variable {expr.name}", expr.pos)

    def _t_Unop(self, expr: A.Unop, int_mode: bool) -> Value:
        sb = self.sb
        v = self.translate_expr(expr.expr)
        if self._is_vec(v):
            sh = self._shape_of(v)
            if expr.op in (AslUnop.NOT, AslUnop.BNOT):
                return self._lane_op(O.Not, (v.width,), [v], v.width, sh)
            if expr.op == AslUnop.NEG:
                return self._lane_op(O.Neg, (v.width,), [v], v.width, sh)
        if expr.op in (AslUnop.NOT, AslUnop.BNOT):
            return sb.not_(v)
        if expr.op == AslUnop.NEG:
            return sb.neg(v)
        raise AslUnsupportedError(f"unop {expr.op}", expr.pos)

    def _t_Cond(self, expr: A.Cond, int_mode: bool) -> Value:
        c = eval_const(expr.cond, self.consts, self.enums)
        if c is not None:
            return self.translate_expr(expr.then if c else expr.else_, int_mode)
        cond = self.translate_expr(expr.cond)
        tv = self.translate_expr(expr.then, int_mode)
        ev = self.translate_expr(expr.else_, int_mode)
        return self._select(cond, tv, ev)

    def _t_Arbitrary(self, expr: A.Arbitrary, int_mode: bool) -> Value:
        if not self.allow_arbitrary:
            # ARBITRARY in a helper body = implementation-defined -> env fallback
            raise AslUnsupportedError("ARBITRARY in a snippet body", expr.pos)
        # UNKNOWN value: placeholder const 0 (selecting branch statically false)
        return self.sb.const(0, self._type_width(expr.ty))

    def _t_ATC(self, expr: A.ATC, int_mode: bool) -> Value:
        # NOTE: `e as ty` — type assertion/view, decl coercion does the work
        v = self.translate_expr(expr.e)
        return self._to_type_width(v, expr.ty)

    def _t_GetArray(self, expr: A.GetArray, int_mode: bool) -> Value:
        # physical storage: `_R[[n]]` -> GPR, `_Z[[n]]` -> vector, `_P[[n]]` -> predicate.
        if isinstance(expr.e, A.Var):
            rf = arch_model.RF_BY_NAME.get(expr.e.name)
            if rf is not None:
                return self.sb.read(rf, self.translate_expr(expr.idx), Shape(1))
        raise AslUnsupportedError(f"GetArray {expr.e}", expr.pos)

    def _t_GetField(self, expr: A.GetField, int_mode: bool) -> Value:
        sb = self.sb
        # NOTE: system-register field read (`PSTATE.N`, `SCTLR_EL2().EE`):
        # the base is a collection var or zero-arg sysreg call.
        base_name = None
        if isinstance(expr.e, A.Var):
            base_name = expr.e.name
        elif isinstance(expr.e, A.Call) and not expr.e.args and not expr.e.params:
            base_name = expr.e.name
        if base_name is not None:
            sr = self.sys_regs.get(base_name)
            if sr is not None:
                field = next((f for f in sr.fields if f.name == expr.field), None)
                if field is None:
                    raise AslUnsupportedError(
                        f"sysreg field {base_name}.{expr.field}", expr.pos
                    )
                return sb.sys_reg_read(sr, field)
        if (
            isinstance(expr.e, A.Var)
            and expr.e.name == "accdesc"
            and expr.field == "acctype"
        ):
            # accdesc is opaque; LS targets use AccType_NORMAL (= 0) only.
            return sb.const(0, 32)
        raise AslUnsupportedError(f"field read {expr.e.name}.{expr.field}", expr.pos)

    def _t_Pattern(self, expr: A.Pattern, int_mode: bool) -> Value:
        sb = self.sb
        v = self.translate_expr(expr.e)
        if self._is_vec(v):
            raise AslUnsupportedError("vector pattern match", expr.pos)
        parts = []
        for pat in expr.pats:
            if isinstance(pat, A.PatMask):
                maskv = _pat_mask(pat.mask)
                parts.append(
                    sb.eq(
                        sb.and_(v, sb.const(maskv, v.width)), sb.const(maskv, v.width)
                    )
                )
            elif isinstance(pat, A.PatSingle):
                if isinstance(pat.e, A.Literal) and pat.e.kind == AslLitKind.BITS:
                    bv = int(pat.e.value.replace(" ", ""), 2)
                    w = len(pat.e.value.replace(" ", ""))
                    parts.append(
                        sb.eq(
                            (
                                sb.extract_low(v, w)
                                if v.width > w
                                else _zero_extend(sb, v, w)
                            ),
                            sb.const(bv, w),
                        )
                    )
                else:
                    pv = self.translate_expr(pat.e)
                    w = max(v.width, pv.width)
                    parts.append(sb.eq(_zero_extend(sb, v, w), _zero_extend(sb, pv, w)))
            else:
                raise AslUnsupportedError("pattern match", pat.pos)

        m = parts[0]
        for p in parts[1:]:
            m = sb.orr(m, p)

        return sb.not_(m) if expr.negative else m

    def _t_Tuple(self, expr: A.Tuple, int_mode: bool) -> Value:
        if len(expr.items) == 1:
            return self.translate_expr(expr.items[0], int_mode=int_mode)
        raise AslUnsupportedError("tuple in value position", expr.pos)

    def _t_Binop(self, expr: A.Binop, int_mode: bool) -> Value:
        sb = self.sb
        c = eval_const(expr, self.consts, self.enums)
        if c is not None:
            w = 1 if expr.op.is_cmp else 32
            return sb.const(c, w)
        op = expr.op
        if op == AslBinop.BV_CONCAT:
            parts = [self.translate_expr(expr.left), self.translate_expr(expr.right)]
            if any(self._is_vec(p) for p in parts):
                raise AslUnsupportedError("vector BV_CONCAT", expr.pos)
            return _concat(sb, parts)

        if op == AslBinop.DIV:
            # DIV is integer-only in ASL (bits DIV is a type error): div_s only.
            if not int_mode:
                raise AslUnsupportedError("bits DIV", expr.pos)
            l = self.translate_expr(expr.left, True)
            r = self.translate_expr(expr.right, True)
            w = max(l.width, r.width)
            l = _sign_extend(sb, l, w)
            r = _sign_extend(sb, r, w)
            zero = sb.const(0, w)
            return sb.div_s(l, r, zero)
        info = op.lira
        if info is None:
            raise AslUnsupportedError(f"binop {op}", expr.pos)

        op_mode = int_mode and op not in (AslBinop.BAND, AslBinop.BOR)
        l = self.translate_expr(expr.left, op_mode)
        r = self.translate_expr(expr.right, op_mode)

        # ASL integers are unbounded
        w = op.int_width(l.width, r.width, int_mode)
        shape = _join_shapes(self._shape_of(l), self._shape_of(r))

        l, r = self._binop_operands(expr, op_mode, l, r, w, shape, info.cmp)
        out_bits = 1 if info.cmp else w
        if shape is not None:
            return self._lane_op(info.lane_op, (w,), [l, r], out_bits, shape)

        # ASLv1 integer ``>>`` is arithmetic; the bitvector form stays logical
        if op_mode and op == AslBinop.SHR:
            return sb.asr(l, r)
        return getattr(sb, info.sb_method)(l, r)

    def _binop_operands(
        self,
        expr: A.Binop,
        op_mode: bool,
        l: Value,
        r: Value,
        w: int,
        shape: Shape,
        cmp: bool,
    ) -> tuple[Value, Value]:
        """Coerce both operands to width *w*, sign- or zero-extending."""
        sl = self._signed_operand(expr.left, op_mode) if cmp else op_mode
        sr = self._signed_operand(expr.right, op_mode) if cmp else op_mode

        if shape is not None:
            l = (self._sign_extend_lanes if sl else self._zero_extend_lanes)(
                l, w, shape
            )
            r = (self._sign_extend_lanes if sr else self._zero_extend_lanes)(
                r, w, shape
            )
        else:
            l = (_sign_extend if sl else _zero_extend)(self.sb, l, w)
            r = (_sign_extend if sr else _zero_extend)(self.sb, r, w)
        return l, r

    def _t_Call(self, expr: A.Call, int_mode: bool) -> Value:
        sb = self.sb
        name = expr.name
        m = getattr(self, f"_call_{name}", None)
        if m is None:
            alias = _CALL_ALIASES.get(name)
            if alias is not None:
                m = getattr(self, f"_call_{alias}")
        if m is not None:
            return m(expr)
        if name in _NOOP_CALLS:
            return sb.const(0, 1)
        args = [self.translate_expr(a) for a in expr.args]
        pvals = self._const_params(expr.params)
        if pvals is None:
            raise AslUnsupportedError(
                f"call {name} with non-const {{}} params", expr.pos
            )

        shape = None
        arg_widths = None
        vec_args = None
        if self._vector is not None and any(self._is_vec(a) for a in args):
            shape = Shape(self._vector["lanes"], self._vector["mult"])
        if self.factory is not None:
            fn = self.factory.funcs.get(name)
            if (
                fn is not None
                and len(fn.args) == len(args)
                and (
                    shape is not None or any(isinstance(p.ty, A.TInt) for p in fn.args)
                )
            ):
                inputs, _, _ = self.factory._widths_of(
                    fn.params, fn.args, fn.return_type, pvals
                )
                arg_widths = [a.width for a in args]
                vec_args = [self._is_vec(a) for a in args]
                for i, p in enumerate(fn.args):
                    if (
                        not isinstance(p.ty, A.TInt)
                        and shape is not None
                        and args[i].width != inputs[i]
                    ):
                        if args[i].width > inputs[i]:
                            args[i] = self._extract_low_lanes(args[i], inputs[i], shape)
                        elif _is_sint_view(expr.args[i]):
                            args[i] = self._sign_extend_lanes(args[i], inputs[i], shape)
                        else:
                            args[i] = self._zero_extend_lanes(args[i], inputs[i], shape)

        kind, target, retw, in_widths = self._resolve_call(
            name,
            args,
            pvals,
            expr.pos,
            shape=shape,
            arg_widths=arg_widths,
            vec_args=vec_args,
        )
        if kind is StmtKind.ENV:
            args = [self._fit_width(a, w, shape) for a, w in zip(args, target.inputs)]
            return sb.env(target, args)[0]
        return self._snippet_call(target, args, retw, in_widths, shape)[0]

    # --- t_call builtin handlers ---------------------------------------------

    def _call_IntView(self, expr: A.Call) -> Value:
        return self.translate_expr(expr.args[0])

    def _call_Zeros(self, expr: A.Call) -> Value:
        sb = self.sb
        if expr.params:
            n = eval_const(expr.params[0], self.consts, self.enums)
            if n is not None:
                return sb.const(0, n)
            return sb.const(0, 1)  # Zeros{VL}: context width applied by caller
        if expr.args:
            n = eval_const(expr.args[0], self.consts, self.enums)
            return sb.const(0, n)
        return sb.const(0, 1)  # context width applied by caller

    def _call_Ones(self, expr: A.Call) -> Value:
        sb = self.sb
        if expr.params:
            n = eval_const(expr.params[0], self.consts, self.enums)
            if n is not None:
                return sb.const((1 << n) - 1, n)
            return sb.const(1, 1)
        if expr.args:
            n = eval_const(expr.args[0], self.consts, self.enums)
            return sb.const((1 << n) - 1, n)
        return sb.const(1, 1)

    def _call_ZeroExtend(self, expr: A.Call) -> Value:
        args = [self.translate_expr(a) for a in expr.args]
        if expr.params:
            n = eval_const(expr.params[0], self.consts, self.enums)
            if n and n < arch_model.MAX_VL and args[0].width < n:
                return self.sb.extend_zero(args[0], n)
        return args[0]  # empty {}: decl coercion applies the width

    def _call_SignExtend(self, expr: A.Call) -> Value:
        args = [self.translate_expr(a) for a in expr.args]
        if expr.params:
            n = eval_const(expr.params[0], self.consts, self.enums)
            if n and args[0].width < n:
                return self.sb.extend_sign(args[0], n)
        return args[0]

    def _call_Min(self, expr: A.Call) -> Value:
        sb = self.sb
        a, b = (self.translate_expr(x) for x in expr.args)
        w = max(a.width, b.width)
        return sb.select(
            sb.slt(_zero_extend(sb, a, w), _zero_extend(sb, b, w)),
            _zero_extend(sb, a, w),
            _zero_extend(sb, b, w),
        )

    # NOTE: register accessors X{}/SP{}/Z{}/V{}/P{}/PC64:
    # the getters translate from their arch.asl bodies (factory accessor snippets);

    def _call_SPELx(self, expr: A.Call) -> Value:
        # Banked stack pointers SP_EL0..SP_EL3.
        return self.sb.read(
            arch_model.SP_RF,
            self.sb.const(arch_model.SP_BANKED[expr.name], 32),
            Shape(1),
        )

    def _call_ZVRead(self, expr: A.Call) -> Value:
        args = [self.translate_expr(a) for a in expr.args]
        if self._vector is not None:
            esize = self._vector["esize"]
            lanes = self._vector["lanes"]
            mult = self._vector["mult"]
            return self._vread(arch_model.Z_RF, args[0], esize, Shape(lanes, mult))
        return self._accessor_getter(expr, args)

    def _call_P(self, expr: A.Call) -> Value:
        args = [self.translate_expr(a) for a in expr.args]
        if self._vector is not None:
            esize = self._vector["esize"]
            lanes = self._vector["lanes"]
            mult = self._vector["mult"]
            return self._vread(arch_model.P_RF, args[0], esize // 8, Shape(lanes, mult))
        return self._accessor_getter(expr, args)

    def _accessor_getter(self, expr: A.Call, args: list[Value]) -> Value:
        if (
            self.factory is None
            or self.factory._accessor_for(expr.name, len(expr.args)) is None
        ):
            raise AslUnsupportedError(f"call {expr.name}", expr.pos)
        # Dynamic {} width param -> width-agnostic form
        pvals = self._const_params(expr.params) or []
        snip, retw, in_widths = self.factory.build_snippet(
            expr.name, pvals, nargs=len(expr.args)
        )
        return self._snippet_call(snip, args, retw, in_widths)[0]

    def _call_PC64(self, expr: A.Call) -> Value:
        func = self.env_funcs.get("PC64")
        if func is None and self.factory is not None:
            func = self.factory.env("PC64", [])
            self.env_funcs["PC64"] = func
        return self.sb.env(func, [])[0]

    def _call_ActivePredicateElement(self, expr: A.Call) -> Value:
        # bit (e * esize/8) of the predicate — per-lane lsb.
        mask = self.translate_expr(expr.args[0])
        shape = self._shape_of(mask)
        if shape is None:
            raise AslUnsupportedError("scalar ActivePredicateElement", expr.pos)
        return self._extract_low_lanes(mask, 1, shape)

    def _call_AnyActiveElement(self, expr: A.Call) -> Value:
        # TRUE if any lane of the predicate mask is active.
        sb = self.sb
        mask = self.translate_expr(expr.args[0])
        shape = self._shape_of(mask)
        if shape is None:
            raise AslUnsupportedError("scalar AnyActiveElement", expr.pos)
        pw = mask.width
        neq = self._lane_op(
            O.Ne, (pw,), [mask, self._broadcast(sb.const(0, pw), shape)], 1, shape
        )
        op = sb._cache_op(O.Orr, 1)
        # fold.op requires an initial state (1 <= state_dim < len(inputs));
        # start with 0 and OR-reduce the per-lane inequality mask.
        return sb.fold(op, [sb.const(0, 1)], [neq])[0]

    def _call_IsZero(self, expr: A.Call) -> Value:
        v = self.translate_expr(expr.args[0])
        return self.sb.eq(v, self.sb.const(0, v.width))

    def _call_Shift(self, expr: A.Call) -> Value:
        # LSL/LSR/ASR/ROR are v1 builtins without arch.asl decls;
        sb = self.sb
        v, amt = (self.translate_expr(a) for a in expr.args)
        sh = self._shape_of(v)
        if sh is not None:
            s = (
                self._extract_low_lanes(amt, v.width, sh)
                if amt.width > v.width
                else self._zero_extend_lanes(amt, v.width, sh)
            )
            return self._lane_op(
                {"LSL": O.Lsl, "LSR": O.Lsr, "ASR": O.Asr, "ROR": O.Ror}[expr.name],
                (v.width,),
                [v, s],
                v.width,
                sh,
            )
        s = (
            sb.extract_low(amt, v.width)
            if amt.width > v.width
            else _zero_extend(sb, amt, v.width)
        )
        return {"LSL": sb.lsl, "LSR": sb.lsr, "ASR": sb.asr, "ROR": sb.ror}[expr.name](
            v, s
        )

    def _call_Mem(self, expr: A.Call) -> Value:
        # v1 Mem{size}(address, accdesc) -> impdef PhysMemRead
        sb = self.sb
        n = eval_const(expr.params[0], self.consts, self.enums) if expr.params else None
        if n is None:
            raise AslUnsupportedError("dynamic Mem{} size", expr.pos)
        args = [self.translate_expr(a) for a in expr.args]
        if len(args) != 2:
            raise AslUnsupportedError("Mem read with != 2 args", expr.pos)
        return sb.env(
            self.env_funcs["PhysMemRead"], [args[0], sb.const(n, 32), args[1]]
        )[0]

    def _t_Slice(self, expr: A.Slice, int_mode: bool = False) -> Value:
        sb = self.sb
        e = expr.e

        if len(expr.slices) != 1:
            raise AslUnsupportedError("multi-index slice", expr.pos)
        s = expr.slices[0]
        v = self.translate_expr(expr.e)
        if isinstance(s, A.SliceSingle):
            idx = eval_const(s.e, self.consts, self.enums)
            if idx is None:
                raise AslUnsupportedError("dynamic slice index", expr.pos)
            return sb.extract(v, sb.const(idx, v.width), 1)

        if isinstance(s, A.SliceRange):
            lo = eval_const(s.lo, self.consts, self.enums)
            hi = eval_const(s.hi, self.consts, self.enums)
            if hi == 0 and lo is None:
                # full-register runtime-width slice (`x[width-1:0]`)
                return v
            if lo is None or hi is None:
                raise AslUnsupportedError("dynamic slice bounds", expr.pos)
            lo, hi = min(lo, hi), max(lo, hi)
            w = hi - lo + 1
            if self._is_vec(v):
                sh = self._shape_of(v)
                return (
                    self._extract_low_lanes(v, w, sh)
                    if v.width > w
                    else self._zero_extend_lanes(v, w, sh)
                )
            return sb.extract(v, sb.const(lo, v.width), w)

        if isinstance(s, A.SliceLength):
            # e[a +: w] does not occur: env fallback
            raise AslUnsupportedError("slice length", expr.pos)
        if isinstance(s, A.SliceStar):
            # v1: e[a *: w] — element slice
            if self._is_vec(v):
                return v  # per-lane identity inside the lane loop
            base, w = s.base, s.width
            cc = dict(self.consts)
            if self._loop_var:
                cc[self._loop_var] = 0  # scalar lane loop: e == 0
            bw = eval_const(base, cc, self.enums)
            ww = eval_const(w, cc, self.enums)
            if ww is None:
                raise AslUnsupportedError("dynamic element width", expr.pos)
            if bw is None:
                # dynamic element index: runtime shift (lsl/lsr take dynamic amounts)
                idx = self.translate_expr(base)
                idx = (
                    sb.extract_low(idx, v.width)
                    if idx.width > v.width
                    else _zero_extend(sb, idx, v.width)
                )
                if ww > 1:
                    idx = sb.lsl(idx, sb.const(ww.bit_length() - 1, v.width))
                return sb.extract_low(sb.lsr(v, idx), ww)
            return sb.extract(v, sb.const(bw * ww, v.width), ww)

        raise AslUnsupportedError("slice kind", expr.pos)

    # -- statements -----------------------------------------------------------

    def t_stmts(self, stmts):
        for s in stmts:
            self.t_stmt(s)

    def t_stmt(self, stmt: A.Stmt):
        m = getattr(self, f"_stmt_{type(stmt).__name__}", None)
        if m is None:
            if type(stmt) in Translator.STMT_NOOP:
                return  # assert/pass/unreachable/throw/print/pragma
            raise AslUnsupportedError(f"stmt {type(stmt).__name__}", stmt.pos)
        m(stmt)

    def _stmt_Assign(self, stmt: A.Assign):
        self.t_assign(stmt.lv, stmt.e)

    def _stmt_Decl(self, stmt: A.Decl):
        names = [n for n in stmt.names if n is not None]  # v1: discards
        ty = stmt.ty
        if isinstance(ty, (A.TRecord, A.TCollection, A.TException)):
            # record values are not representable in LIRA -> env fallback
            raise AslUnsupportedError("record-typed local", stmt.pos)
        if isinstance(ty, A.TTuple):
            self._decl_TTuple(stmt, names)
        else:
            self._decl_Scalar(stmt, names)

    def _decl_TTuple(self, stmt: A.Decl, names):
        """Tuple destructuring decl: ``let (a, b) : (t1, t2) = f(...)``."""
        sb = self.sb
        ty = stmt.ty
        if any(
            isinstance(it, (A.TRecord, A.TCollection, A.TException)) for it in ty.items
        ):
            raise AslUnsupportedError("record-typed tuple local", stmt.pos)
        if stmt.init is None:
            raise AslUnsupportedError("uninit tuple decl", stmt.pos)
        if isinstance(stmt.init, A.Call) and self.factory is not None:
            args = [self.translate_expr(a) for a in stmt.init.args]
            pvals = self._const_params(stmt.init.params)
            if pvals is None:
                raise AslUnsupportedError(
                    f"tuple decl {stmt.init.name} with non-const {{}} " f"params",
                    stmt.pos,
                )
            if stmt.init.name in self.factory.funcs:
                fn = self.factory.funcs[stmt.init.name]
                if fn.qualifier == "noreturn":
                    raise AslUnsupportedError(
                        f"noreturn call {stmt.init.name}", stmt.pos
                    )

            # tuple-returning bodies translate to env functions
            func = self.factory.env(stmt.init.name, pvals, nargs=len(stmt.init.args))
            args = [self._fit_width(a, w, None) for a, w in zip(args, func.inputs)]
            vals = sb.env(func, args)
        else:
            raise AslUnsupportedError("tuple decl init", stmt.pos)
        if len(vals) != len(names) or len(vals) != len(ty.items):
            raise AslUnsupportedError("tuple decl arity", stmt.pos)
        for n, v, it in zip(names, vals, ty.items):
            v = self._to_type_width(v, it)
            self.bind(
                n, v, AslValKind.INT if isinstance(it, A.TInt) else AslValKind.BITS
            )

    def _decl_Scalar(self, stmt: A.Decl, names):
        sb = self.sb
        ty = stmt.ty
        int_mode = isinstance(ty, A.TInt)
        if stmt.init is not None:
            # {}-param inference:
            #    `var result : bits(N) = X{}(reg);`  (accessor)
            #    `let offset : bits(64) = ExtendReg{}(...);`  (function)
            # NOTE: ASLv1 allows omitting the {} parameters
            if (
                isinstance(stmt.init, A.Call)
                and self.factory is not None
                and ty is not None
            ):
                acc = self.factory._accessor_for(stmt.init.name, len(stmt.init.args))
                fn = self.factory.funcs.get(stmt.init.name) if acc is None else None
                params = (
                    acc.params
                    if acc is not None
                    else (fn.params if fn is not None else [])
                )
                if params:
                    given = len(stmt.init.params or [])
                    if given < len(params):
                        try:
                            w = _type_width_static(ty, self.consts)
                        except AslUnsupportedError:
                            w = None
                        if w is not None:
                            stmt.init.params = list(stmt.init.params or []) + [
                                A.Literal("int", str(w), pos=stmt.pos)
                            ] * (len(params) - given)
            v = self.translate_expr(stmt.init, int_mode=int_mode)

            if len(names) == 1:
                c = eval_const(stmt.init, self.consts, self.enums)
                if c is not None:
                    self.consts[names[0]] = c

            # ASL integers are unbounded: int locals keep their computed width
            if not int_mode:
                v = self._to_type_width(v, ty)
            for n in names:
                self.bind(n, v, AslValKind.INT if int_mode else AslValKind.BITS)
        else:
            # Uninitialized locals (ASL: UNKNOWN) become const 0.
            w = self._type_width(ty)
            zero = sb.const(0, w)
            for n in names:
                self.bind(n, zero, AslValKind.INT if int_mode else AslValKind.BITS)

    def _stmt_CallStmt(self, stmt: A.CallStmt):
        name = stmt.name
        if name in _NOOP_CALLS:
            return  # no semantics: constraint/undefined markers, decoder hints
        # plain function call as a statement: run and discard outputs;
        # untranslatable bodies become env functions.
        args = [self.translate_expr(a) for a in stmt.args]
        pvals = self._const_params(stmt.params)
        if pvals is None:
            raise AslUnsupportedError(
                f"call stmt {name} with non-const {{}} params", stmt.pos
            )
        kind, target, retw, in_widths = self._resolve_call(name, args, pvals, stmt.pos)
        if kind is StmtKind.ENV:
            args = [self._fit_width(a, w, None) for a, w in zip(args, target.inputs)]
            self._emit_env_call(target, args)
            return
        self._snippet_call(target, args, retw, in_widths)

    def _stmt_Return(self, stmt: A.Return):
        sb = self.sb
        if not self.ret_widths:
            if not stmt.exprs:
                return  # bare `return;` in a void function
            raise AslUnsupportedError("return outside a function body", stmt.pos)
        exprs = stmt.exprs
        if len(exprs) == 1 and isinstance(exprs[0], A.Tuple):
            exprs = exprs[0].items
        values = []
        for i, e in enumerate(exprs):
            int_mode = self.ret_ints[i] if i < len(self.ret_ints) else False
            v = self.translate_expr(e, int_mode=int_mode)
            if i < len(self.ret_widths) and not int_mode:
                # integer returns keep their computed width;
                # bitvector returns are narrowed/extended to the signature width
                w = self.ret_widths[i]
                v = sb.extract_low(v, w) if v.width > w else _zero_extend(sb, v, w)
            values.append(v)
        # Returns are deferred: branch merges compose them into a
        # select-chain, _emit_returns materializes the output statements.
        self.returns.append((None, values))

    def _stmt_For(self, stmt: A.For):
        """Vectorize `for e = 0 to elements-1 ...` lane loops."""
        sb = self.sb
        start = eval_const(stmt.start, self.consts, self.enums)
        if start != 0 or stmt.direction != "to":
            raise AslUnsupportedError("unsupported for-loop", stmt.pos)
        self._loop_var = stmt.var
        if self._vector is not None:
            self._vector["var"] = stmt.var
            self.bind(stmt.var, sb.const(0, 32), AslValKind.INT)
            self.t_stmts(stmt.body)
            return
        elements = self.consts.get("elements")
        if elements == 1:
            self.bind(stmt.var, sb.const(0, 32), AslValKind.INT)
            self.t_stmts(stmt.body)
            return
        esize = self.consts.get("esize")
        if esize is None:
            raise AslUnsupportedError("vector loop without esize", stmt.pos)
        lanes = elements if elements is not None else 128 // esize
        mult = None if elements is not None else arch_model.VL_MULT
        self._vector = {"lanes": lanes, "mult": mult, "esize": esize, "var": stmt.var}
        self.bind(stmt.var, sb.const(0, 32), AslValKind.INT)
        self.t_stmts(stmt.body)

    def t_assign(self, lv: A.LExpr, e: A.Expr):
        m = getattr(self, f"_assign_{type(lv).__name__}", None)
        if m is None:
            raise AslUnsupportedError(f"lvalue {type(lv).__name__}", lv.pos)
        m(lv, e)

    def _assign_LVar(self, lv: A.LVar, e: A.Expr):
        sb = self.sb
        if lv.access:
            # physical storage writes `_R[[n]] = v` etc.
            if len(lv.access) == 1 and isinstance(lv.access[0], A.ArrayAccess):
                rf = arch_model.RF_BY_NAME.get(lv.name)
                if rf is not None:
                    idx = self.translate_expr(lv.access[0].idx)
                    w = rf.reg_size.lanes_base
                    v = self.translate_expr(e)
                    v = sb.extract_low(v, w) if v.width > w else _zero_extend(sb, v, w)
                    self._emit_reg_write(rf, idx, v)
                    return
            # system-register field write (`PSTATE.N = n;`, `NZCV.C = '1';`)
            sr = self.sys_regs.get(lv.name)
            if (
                sr is not None
                and len(lv.access) == 1
                and isinstance(lv.access[0], A.FieldAccess)
            ):
                fname = lv.access[0].name
                field = next((f for f in sr.fields if f.name == fname), None)
                if field is None:
                    raise AslUnsupportedError(f"sysreg field {lv.name}.{fname}", lv.pos)
                v = self.translate_expr(e)
                w = field.msb - field.lsb + 1
                self._emit_sys_reg_write(
                    sr,
                    field,
                    sb.extract_low(v, w) if v.width > w else _zero_extend(sb, v, w),
                )
                return
            raise AslUnsupportedError(f"{lv.name} lvalue", lv.pos)
        int_mode = self.value_types.get(lv.name) == AslValKind.INT
        if lv.slices:
            # v1 slice lvalue: `x[11:0] = ...`, `result[(...)*:esize] = v`
            self._assign_LVar_slices(lv, e)
            return
        if lv.name in self.globals_ and lv.name not in self.sys_regs:
            # writing an arch.asl global (besides PSTATE/sysregs) -> env fallback
            raise AslUnsupportedError(f"global write {lv.name}", lv.pos)
        if (
            isinstance(e, A.Call)
            and e.name in ("Zeros", "Ones")
            and not e.args
            and lv.name in self.env
        ):
            # context-width Zeros()/Ones() (e.g. `x = Ones();`)
            w = self.env[lv.name].width
            v = sb.const(0 if e.name == "Zeros" else (1 << w) - 1, w)
        else:
            v = self.translate_expr(e, int_mode=int_mode)
        self.bind(lv.name, v, self.value_types.get(lv.name))

    def _assign_LSetFields(self, lv: A.LSetFields, e: A.Expr):
        # NOTE: field-list write `PSTATE.[N,Z,C,V] = nzcv`;
        sb = self.sb
        if not isinstance(lv.base, A.LVar):
            raise AslUnsupportedError("LSetFields base", lv.pos)
        sr = self.sys_regs.get(lv.base.name)
        if sr is None:
            raise AslUnsupportedError(f"LSetFields {lv.base.name}", lv.pos)
        fields = []
        for fname in lv.fields:
            if fname is None:
                continue  # discard slot
            field = next((f for f in sr.fields if f.name == fname), None)
            if field is None:
                raise AslUnsupportedError(f"sysreg field {sr.name}.{fname}", lv.pos)
            fields.append(field)
        v = self.translate_expr(e)
        total = sum(f.msb - f.lsb + 1 for f in fields)
        v = sb.extract_low(v, total) if v.width > total else _zero_extend(sb, v, total)
        shift = total
        for field in fields:
            w = field.msb - field.lsb + 1
            shift -= w
            fv = (
                v
                if shift == 0 and w == total
                else (
                    sb.extract(v, sb.const(shift, v.width), w)
                    if shift
                    else sb.extract_low(v, w)
                )
            )
            self._emit_sys_reg_write(sr, field, fv)

    def _assign_LVar_slices(self, lv: A.LVar, e: A.Expr):
        sb = self.sb
        # local variable with a slice lvalue
        base = self.env.get(lv.name)
        if base is None:
            raise AslUnsupportedError(f"undefined {lv.name}", lv.pos)
        if len(lv.slices) != 1:
            raise AslUnsupportedError("multi-index lslice", lv.pos)
        s = lv.slices[0]
        if isinstance(s, (A.SliceStar, A.SliceLength)):
            # per-lane element write on a local vector target:
            # `result[(...)*:esize] = v` (v1 star-slices)
            if self._vector is None:
                # scalar lane loop (elements == 1): whole-scalar write
                base_e = s.base if isinstance(s, A.SliceStar) else s.base
                ok = eval_const(base_e, self.consts, self.enums) == 0
                if (
                    not ok
                    and isinstance(base_e, A.Var)
                    and base_e.name == self._loop_var
                ):
                    ok = True
                if not ok:
                    raise AslUnsupportedError("scalar star-slice write", lv.pos)
                v = self.translate_expr(e)
                self.bind(
                    lv.name,
                    (
                        sb.extract_low(v, base.width)
                        if v.width > base.width
                        else _zero_extend(sb, v, base.width)
                    ),
                    AslValKind.BITS,
                )
                return
            v = self.translate_expr(e)
            if not self._is_vec(v):
                lanes = self._vector["lanes"]
                mult = self._vector["mult"]
                v = self._broadcast(v, Shape(lanes, mult))
            self.bind(lv.name, v, AslValKind.BITS)
            return
        if isinstance(s, A.SliceRange):
            # `base[hi:lo] = v` -> insert; bounds may be dynamic
            # (MOVZ/MOVK: `result[pos+15:pos] = imm`).
            v = self.translate_expr(e)
            lo_c = eval_const(s.lo, self.consts, self.enums)
            hi_c = eval_const(s.hi, self.consts, self.enums)
            if lo_c is not None and hi_c is not None:
                w = hi_c - lo_c + 1
                v = sb.extract_low(v, w) if v.width > w else _zero_extend(sb, v, w)
                if lo_c == 0 and w == base.width:
                    self.bind(lv.name, v, AslValKind.BITS)
                    return
                lsb = sb.const(lo_c, base.width)
            else:
                if s.lo is None:
                    raise AslUnsupportedError("dynamic slice write", lv.pos)
                lo = self.translate_expr(s.lo)
                lsb = (
                    sb.extract_low(lo, base.width)
                    if lo.width > base.width
                    else _zero_extend(sb, lo, base.width)
                )
            self.bind(lv.name, sb.insert(base, v, lsb), AslValKind.BITS)
            return
        raise AslUnsupportedError("local slice write", lv.pos)

    def _assign_LTuple(self, lv: A.LTuple, e: A.Expr):
        vals = self.t_tuple_rhs(e)
        if len(vals) != len(lv.items):
            raise AslUnsupportedError("tuple arity mismatch", lv.pos)
        for item, val in zip(lv.items, vals):
            if isinstance(item, A.LVar):
                self.bind(item.name, val)
            elif item is None or isinstance(item, A.LDiscard):
                pass
            else:
                raise AslUnsupportedError("tuple lvalue item", lv.pos)

    def _assign_LCall(self, lv: A.LCall, e: A.Expr):
        sb = self.sb
        # setter-call lvalue: Z{VL}(d) = result,
        # X{datasize}(d) = ..., SP{64}() = ..., V{...}(d) = ...
        call = lv.call
        if call.name in self.sys_regs and call.name not in arch_model.SP_BANKED:
            raise AslUnsupportedError(
                f"whole-register sysreg write {call.name}", lv.pos
            )
        v = self.translate_expr(e)
        if call.name == "Mem":
            # v1 Mem setter -> impdef leaf PhysMemWrite (arch.asl:8409):
            #   PhysMemWrite(address, size_bits, accdesc, value)
            n = (
                eval_const(call.params[0], self.consts, self.enums)
                if call.params
                else None
            )
            if n is None:
                raise AslUnsupportedError("dynamic Mem{} size", lv.pos)
            args = [self.translate_expr(a) for a in call.args]
            if len(args) != 2:
                raise AslUnsupportedError("Mem write with != 2 args", lv.pos)
            self._emit_env_call(
                self.env_funcs["PhysMemWrite"],
                [
                    args[0],
                    sb.const(n, 32),
                    args[1],
                    (
                        sb.extract_low(v, 128)
                        if v.width > 128
                        else _zero_extend(sb, v, 128)
                    ),
                ],
            )
            return
        if call.name in ("Z", "V") and self._is_vec(v):
            idx = self.translate_expr(call.args[0])
            self._vwrite(
                arch_model.VECTOR_ACCESSOR_RF[call.name], idx, v, self._shape_of(v)
            )
            return
        if call.name in arch_model.SP_BANKED:
            # banked SP write (defer-aware: conditional inside setter bodies)
            idx = sb.const(arch_model.SP_BANKED[call.name], 32)
            self._emit_reg_write(
                arch_model.SP_RF,
                idx,
                sb.extract_low(v, 64) if v.width > 64 else _zero_extend(sb, v, 64),
            )
            return

        # generic accessor setter (X{width}(n) = value, ...) -> setter snippet
        if self.factory is not None:
            acc = self.factory._accessor_for(call.name, len(call.args))
            if acc is not None and acc.setter:
                # Dynamic {} width param: width-agnostic setter
                pvals = self._const_params(call.params) or []
                snip, retw, in_widths = self.factory.setter_snippet(
                    call.name, pvals, nargs=len(call.args)
                )
                args = [self.translate_expr(a) for a in call.args] + [v]
                self._snippet_call(snip, args, [], in_widths)
                return
        raise AslUnsupportedError(f"setter {call.name}", lv.pos)

    def t_tuple_rhs(self, e: A.Expr) -> list[Value]:
        if isinstance(e, A.Call):
            args = [self.translate_expr(a) for a in e.args]
            pvals = self._const_params(e.params)
            if pvals is None:
                raise AslUnsupportedError("tuple call with non-const {} params", e.pos)
            if self.factory is not None:
                fn = self.factory.funcs.get(e.name)
                if fn is not None and fn.qualifier == "noreturn":
                    raise AslUnsupportedError(f"noreturn call {e.name}", e.pos)
                try:
                    snip, retw, in_widths = self.factory.build_snippet(e.name, pvals)
                    return self._snippet_call(snip, args, retw, in_widths)
                except AslUnsupportedError:
                    func = self.factory.env(e.name, pvals)
                    args = [
                        self._fit_width(a, w, None) for a, w in zip(args, func.inputs)
                    ]
                    return self.sb.env(func, args)
            raise AslUnsupportedError(f"tuple rhs call {e.name}", e.pos)
        if isinstance(e, A.Tuple):
            return [self.translate_expr(x) for x in e.items]
        raise AslUnsupportedError("tuple rhs", e.pos)

    def _run_branch(self, stmts) -> tuple[dict, set, list, list]:
        """Translate a branch body with deferred side effects."""
        prev_defer = self._defer_side_effects
        prev_writes = self._writes
        prev_side_effects = self._side_effects
        prev_returns = self.returns
        self._writes = set()
        self._side_effects = []
        self.returns = []
        self._defer_side_effects = True
        self.t_stmts(stmts)
        env = dict(self.env)
        writes = set(self._writes)
        side_effects = list(self._side_effects)
        returns = list(self.returns)
        self._writes = prev_writes
        self._side_effects = prev_side_effects
        self.returns = prev_returns
        self._defer_side_effects = prev_defer
        return env, writes, side_effects, returns

    def _merge_if_values(self, cond, orig_env, env_t, writes_t, env_e, writes_e):
        """Select-merge the variables written in the if/else branches."""
        merged = dict(orig_env)
        signed = any(
            self.value_types.get(n) == AslValKind.INT for n in writes_t | writes_e
        )
        for name in writes_t | writes_e:
            tv = env_t.get(name)
            ev = env_e.get(name)
            if name not in orig_env:
                merged[name] = tv if tv is not None else ev
                continue
            merged[name] = self._select(
                cond,
                tv if tv is not None else orig_env[name],
                ev if ev is not None else orig_env[name],
                signed=signed,
            )
        return merged

    def _merge_side_effects(self, cond, pending_t, pending_e):
        """Merge deferred branch side effects into cond.env/cond.write stmts."""
        sb = self.sb
        writes_t = [it for it in pending_t if isinstance(it, _RegWrite)]
        writes_e = [it for it in pending_e if isinstance(it, _RegWrite)]
        if writes_t and writes_e:
            keys_t = {(it.rf.name, it.rsi.name): it for it in writes_t}
            keys_e = {(it.rf.name, it.rsi.name): it for it in writes_e}
            if set(keys_t) != set(keys_e):
                raise AslUnsupportedError("asymmetric register writes")
            for key in keys_t:
                wt, we = keys_t[key], keys_e[key]
                rsi = self._select(cond, wt.rsi, we.rsi)
                val = self._select(cond, wt.value, we.value)
                w = wt.rf.reg_size.lanes_base
                sb.write(
                    wt.rf,
                    rsi,
                    (
                        sb.extract_low(val, w)
                        if val.width > w
                        else _zero_extend(sb, val, w)
                    ),
                    Shape(1),
                )
        elif writes_t or writes_e:
            for wr in writes_t or writes_e:
                c = cond if writes_t else sb.not_(cond)
                w = wr.rf.reg_size.lanes_base
                sb.cond_write(
                    wr.rf,
                    wr.rsi,
                    c,
                    (
                        sb.extract_low(wr.value, w)
                        if wr.value.width > w
                        else _zero_extend(sb, wr.value, w)
                    ),
                    Shape(1),
                )
        envs_t = [it for it in pending_t if isinstance(it, _EnvCall)]
        envs_e = [it for it in pending_e if isinstance(it, _EnvCall)]
        for it in envs_t:
            sb.cond_env(it.func, cond, it.args, [])
        for it in envs_e:
            sb.cond_env(it.func, sb.not_(cond), it.args, [])

        sregs_t = [it for it in pending_t if isinstance(it, _SysRegWrite)]
        sregs_e = [it for it in pending_e if isinstance(it, _SysRegWrite)]
        if sregs_t and sregs_e:
            keys_t = {(it.sr.name, it.field.name): it for it in sregs_t}
            keys_e = {(it.sr.name, it.field.name): it for it in sregs_e}
            if set(keys_t) != set(keys_e):
                raise AslUnsupportedError("asymmetric sysreg writes")
            for key in keys_t:
                wt, we = keys_t[key], keys_e[key]
                sb.sys_reg_write(
                    wt.sr, wt.field, self._select(cond, wt.value, we.value)
                )
        elif sregs_t or sregs_e:
            for wr in sregs_t or sregs_e:
                c = cond if sregs_t else sb.not_(cond)
                sb.cond_sys_reg_write(wr.sr, wr.field, c, wr.value)

    def _stmt_If(self, stmt: A.If):
        if _contains_constraint(stmt.then) or _contains_constraint(stmt.else_ or []):
            # Constraint-mechanics blocks are skipped entirely;
            # their variable writes are folded constants (wback etc.) or unused.
            return
        c = eval_const(stmt.cond, self.consts, self.enums)
        if c is not None:
            self.t_stmts(stmt.then if c else (stmt.else_ or []))
            return
        cond = self.translate_expr(stmt.cond)
        orig_env = dict(self.env)
        orig_value_types = dict(self.value_types)

        if stmt.elsifs:
            e0 = stmt.elsifs[0]
            else_stmts = [
                A.If(
                    cond=e0[0],
                    then=e0[1],
                    elsifs=stmt.elsifs[1:],
                    else_=stmt.else_,
                    pos=e0[0].pos,
                )
            ]
        else:
            else_stmts = stmt.else_ or []
        env_t, writes_t, pending_t, ret_t = self._run_branch(stmt.then)
        self.env = dict(orig_env)
        self.value_types = dict(orig_value_types)
        env_e, writes_e, pending_e, ret_e = self._run_branch(else_stmts)
        self.env = self._merge_if_values(
            cond, orig_env, env_t, writes_t, env_e, writes_e
        )
        # Nested merges update self.env but not the ambient _writes set:
        # propagate so outer _run_branch captures see them.
        self._writes |= writes_t | writes_e
        self._merge_side_effects(cond, pending_t, pending_e)
        # Returns in the then-branch are guarded by the condition; the
        # else-branch chain already carries its own guards.
        self.returns += [(cond, vals) for _, vals in ret_t] + ret_e

    def _emit_side_effect(self, item, cond: Value):
        sb = self.sb
        if isinstance(item, _EnvCall):
            sb.cond_env(item.func, cond, item.args, [])
        elif isinstance(item, _RegWrite):
            # register write in ONE branch only -> conditional write
            w = item.rf.reg_size.lanes_base
            sb.cond_write(
                item.rf,
                item.rsi,
                cond,
                (
                    sb.extract_low(item.value, w)
                    if item.value.width > w
                    else _zero_extend(sb, item.value, w)
                ),
                Shape(1),
            )
        else:  # _SysRegWrite in ONE branch only -> conditional field write
            sb.cond_sys_reg_write(item.sr, item.field, cond, item.value)

    def _stmt_Case(self, stmt: A.Case):
        sb = self.sb
        subject = self.translate_expr(stmt.subject)
        prev = None
        for alt in stmt.alts:
            m = self._matches(alt.patterns, subject)
            if alt.where is not None:
                m = sb.and_(m, self.translate_expr(alt.where))
            if prev is not None:
                m = sb.and_(m, sb.not_(prev))
            prev = sb.orr(m, prev) if prev is not None else m
            orig_env = dict(self.env)
            env_a, writes_a, pending_a, ret_a = self._run_branch(alt.stmts)
            self.env = dict(orig_env)
            for name in writes_a:
                av = env_a[name]
                if name not in orig_env:
                    self.env[name] = av
                    continue
                self.env[name] = self._select(m, av, orig_env[name])
            self._writes |= writes_a
            self.returns += [(m, vals) for _, vals in ret_a]
            for item in pending_a:
                self._emit_side_effect(item, m)
        if stmt.otherwise:
            cond_o = sb.not_(prev) if prev is not None else sb.const(1, 1)
            orig_env = dict(self.env)
            env_o, writes_o, pending_o, ret_o = self._run_branch(stmt.otherwise)
            self.env = dict(orig_env)
            for name in writes_o:
                ov_ = env_o[name]
                if name not in orig_env:
                    self.env[name] = ov_
                    continue
                self.env[name] = self._select(cond_o, ov_, orig_env[name])
            self._writes |= writes_o
            self.returns += [(cond_o, vals) for _, vals in ret_o]
            for item in pending_o:
                self._emit_side_effect(item, cond_o)

    def _matches(self, patterns, subject: Value) -> Value:
        sb = self.sb
        parts = (
            patterns[0].items
            if (len(patterns) == 1 and isinstance(patterns[0], A.PatTuple))
            else patterns
        )
        conds = []
        for pat in parts:
            if isinstance(pat, A.PatSingle):
                v = self.translate_expr(pat.e)
                conds.append(
                    sb.eq(
                        (
                            sb.extract_low(subject, v.width)
                            if subject.width > v.width
                            else _zero_extend(sb, subject, v.width)
                        ),
                        v,
                    )
                )
            elif isinstance(pat, A.PatMask):
                maskv = _pat_mask(pat.mask)
                m = sb.const(maskv, subject.width)
                conds.append(sb.eq(sb.and_(subject, m), m))
            elif isinstance(pat, A.PatAll):
                continue
            else:
                raise AslUnsupportedError("case pattern", pat.pos)
        result = conds[0]
        for c in conds[1:]:
            result = sb.and_(result, c)
        return result

    # -- types ----------------------------------------------------------------

    def _type_width(self, ty: A.Type) -> int:
        try:
            return _type_width_static(ty, self.consts)
        except AslUnsupportedError:
            if isinstance(ty, A.TBits):
                # bits(VL)/bits(PL)-style runtime widths
                return 128
            raise

    def _to_type_width(self, v: Value, ty: A.Type) -> Value:
        if self._is_vec(v):
            # vector values keep their per-lane width unless the target is a
            # const-width bits type dividing evenly across the lanes
            if isinstance(ty, A.TInt):
                return v
            if isinstance(ty, A.TBits):
                w = eval_const(ty.width, self.consts, self.enums)
                if w is not None and w % self._shape_of(v).lanes_base == 0:
                    sh = self._shape_of(v)
                    pw = w // sh.lanes_base
                    return (
                        self._extract_low_lanes(v, pw, sh)
                        if v.width > pw
                        else self._zero_extend_lanes(v, pw, sh)
                    )
            return v
        if isinstance(ty, A.TInt):
            # ASL integer is unbounded: widen narrow values to 32, never truncate
            return v if v.width >= 32 else self.sb.extend_zero(v, 32)
        w = self._type_width(ty)
        return self.sb.extract_low(v, w) if v.width > w else _zero_extend(self.sb, v, w)


# --- FunctionFactory: arch.asl function instantiation ---------------------


def _bind_params(
    t: Translator,
    params: list[A.Param],
    shape: Optional[Shape] = None,
    arg_widths: Optional[list[int]] = None,
    vec_args: Optional[list[bool]] = None,
):
    """Bind function parameters as ``input(i, w)`` statements."""
    for i, p in enumerate(params):
        if arg_widths is not None and isinstance(p.ty, A.TInt):
            w = arg_widths[i]
        else:
            w = t._type_width(p.ty)
        v = t.sb.input(i, w)
        if shape is not None and vec_args and vec_args[i]:
            # per-lane input: replace the Shape(1) statement with a shaped
            # one; the value shape then propagates through the body.
            t.sb.seq.stmts[-1] = Statement(shape, [v.name], [w], "input", str(i), [])
            t.vshape[v.name] = shape
        int_like = isinstance(p.ty, A.TInt) or (
            w == 32 and not isinstance(p.ty, A.TBits)
        )
        t.bind(p.name, v, AslValKind.INT if int_like else AslValKind.BITS)


def _emit_returns(
    t: Translator, arity: int, shape: Optional[Shape] = None
) -> list[int]:
    """Emit one ``output(v, i)`` statement per return value."""
    if arity == 0:
        return []
    sb = t.sb
    widths = t.ret_widths
    if len(widths) != arity:
        raise AslError(f"helper snippet: {arity} return values but widths {widths}")
    out_widths = []
    for i in range(arity):
        acc = None
        for cond, values in reversed(t.returns):
            v = values[i]
            acc = (
                v
                if acc is None or cond is None
                else t._select(
                    cond, v, acc, signed=i < len(t.ret_ints) and t.ret_ints[i]
                )
            )
        if acc is None:
            raise AslError(f"helper snippet: return value {i} not bound")
        keep = i < len(t.ret_ints) and t.ret_ints[i]
        if shape is not None:
            w = acc.width if keep else widths[i]
            acc = (
                t._extract_low_lanes(acc, w, shape)
                if acc.width > w
                else t._zero_extend_lanes(acc, w, shape)
            )
            sb.seq.stmts.append(
                Statement(shape, [], [], StmtKind.OUTPUT, str(i), [acc.name])
            )
        else:
            if not keep:
                acc = (
                    sb.extract_low(acc, widths[i])
                    if acc.width > widths[i]
                    else _zero_extend(sb, acc, widths[i])
                )
            sb.output(acc, i)
        out_widths.append(acc.width)
    return out_widths


@dataclass
class FunctionFactory:
    """Instantiates arch.asl functions and accessors for the translator."""

    arch_builder: ArchBuilder
    funcs: dict
    enums: dict[str, int]
    used_ops: dict = field(default_factory=dict)
    sys_regs: dict = field(default_factory=dict)
    contract_envs: dict = field(default_factory=dict)
    accessors: dict = field(default_factory=dict)
    globals_: frozenset = frozenset()
    _env_cache: dict = field(default_factory=dict)
    _snip_cache: dict = field(default_factory=dict)
    _failed_keys: set = field(default_factory=set)
    _registered_bodies: dict = field(default_factory=dict)
    _constraint_count: int = 0

    def __post_init__(self):
        self.contract_envs = dict(self.contract_envs)

    def register_snippet(self, sb: SnippetBuilder, kind=None) -> str:
        """Register a built snippet, deduplicating identical bodies."""
        body = serialize_statement_seq(sb.seq.build())
        if body in self._registered_bodies:
            return self._registered_bodies[body]
        if kind == "constraint":
            name = f"constraint_decode_{self._constraint_count}"
            self._constraint_count += 1
            self.arch_builder.add_snippet(
                Snippet(name=name, attributes=sb.attributes, seq=sb.seq.build())
            )
        else:
            name = sb.name
            self.arch_builder.add_snippet(sb.build())
        self._registered_bodies[body] = name
        return name

    def _widths_of(
        self,
        params: list[A.Param],
        args: list[A.Param],
        ret_ty,
        pvals: list[int],
        is_setter: bool = False,
    ):
        """(input widths, output widths, return types) with {}-params bound."""
        consts = {p.name: v for p, v in zip(params, pvals)}
        inputs = [type_width(p.ty, consts, self.enums) for p in args]
        ret_types = (
            []
            if ret_ty is None or is_setter
            else (ret_ty.items if isinstance(ret_ty, A.TTuple) else [ret_ty])
        )

        return (
            inputs,
            [type_width(ty, consts, self.enums) for ty in ret_types],
            ret_types,
        )

    def env(self, name: str, pvals: list[int], nargs: int = 0) -> EnvironmentFunction:
        """The width-instantiated environment function for ``name``"""
        key = _fn_key(name, pvals)
        func = self._env_cache.get(key)
        if func is not None:
            return func
        fn = self.funcs.get(name)
        if fn is not None:
            inputs, outputs, _ = self._widths_of(
                fn.params, fn.args, fn.return_type, pvals
            )
            touches_pc = any(
                isinstance(n, (A.Var, A.LVar)) and n.name == "_PC"
                for n in av.iter_nodes(fn.body)
            )
            accessor_kind = None
        else:
            acc = self._accessor_for(name, nargs)
            if acc is None:
                raise AslUnsupportedError(f"env function {name} without decl")
            inputs, outputs, _ = self._widths_of(
                acc.params, acc.args, acc.setter_arg_ty, pvals
            )
            touches_pc = False
            accessor_kind = "readonly" if acc.is_readonly else "getter"
        attrs = [arch_model.PC_ATTR] if touches_pc else []
        if accessor_kind is not None:
            attrs.append(Attribute("accessor", accessor_kind))
        func = EnvironmentFunction(
            name=key, attributes=attrs, inputs=inputs, outputs=outputs
        )
        self._env_cache[key] = func
        self.arch_builder.add_env_func(func)
        return func

    def build_snippet(
        self,
        name: str,
        pvals: list[int],
        nargs: int = 0,
        shape: Optional[Shape] = None,
        arg_widths: Optional[list[int]] = None,
        vec_args: Optional[list[bool]] = None,
    ) -> tuple[str, list[int], list[int]]:
        """Build (once) the width/shape-instantiated snippet for ``name``"""
        key = _fn_key(name, pvals)
        if shape is not None:
            key += f"_s{shape.lanes_base}"
            if shape.lanes_mult is not None:
                key += f"x{shape.lanes_mult}"
        if arg_widths is not None:
            key += "_w" + "x".join(str(w) for w in arg_widths)
        cached = self._snip_cache.get(key)
        if cached is not None:
            return cached
        if key in self._failed_keys:
            raise AslUnsupportedError(f"{key} is not translatable (env)")
        building = getattr(self, "_building", None)
        if building is None:
            building = self._building = []
        if key in building:
            raise AslUnsupportedError(
                f"recursive snippet call {key} via {' -> '.join(building)}"
            )
        building.append(key)
        snap = self._build_snapshot()
        try:
            if name in self.funcs:
                fn = self.funcs[name]
                if fn.override in ("impdef", "implementation"):
                    raise AslUnsupportedError(f"{name} is impdef")
                in_widths, _, _ = self._widths_of(
                    fn.params, fn.args, fn.return_type, pvals
                )
                snip, out_widths = self._build_snippet(
                    key, name, pvals, shape, arg_widths, vec_args
                )
            else:
                acc = self._accessor_for(name, nargs)
                if acc is None:
                    raise AslUnsupportedError(f"snippet {name} without decl")
                if acc.getter is None:
                    raise AslUnsupportedError(f"accessor {name} without getter")
                in_widths, _, _ = self._widths_of(
                    acc.params, acc.args, acc.setter_arg_ty, pvals
                )
                snip, out_widths = self._build_accessor_snippet(
                    key, name, acc, pvals, is_setter=False
                )
            result = (snip, out_widths, in_widths)
            self._snip_cache[key] = result
            return result
        except AslUnsupportedError:
            self._rollback(snap)
            self._failed_keys.add(key)
            raise
        finally:
            building.pop()

    def _build_snapshot(self):
        """Capture registration state; a failing build must leave no
        partially registered env functions/snippets/ops behind."""
        return (
            len(self.arch_builder.environment_functions),
            len(self.arch_builder.snippets),
            dict(self.used_ops),
            dict(self._env_cache),
            dict(self._snip_cache),
            dict(self._registered_bodies),
        )

    def _rollback(self, snap):
        n_env, n_snip, ops, env_cache, snip_cache, body_cache = snap
        self.arch_builder.environment_functions[:] = (
            self.arch_builder.environment_functions[:n_env]
        )
        self.arch_builder.snippets[:] = self.arch_builder.snippets[:n_snip]
        self.used_ops.clear()
        self.used_ops.update(ops)
        self._env_cache.clear()
        self._env_cache.update(env_cache)
        self._snip_cache.clear()
        self._snip_cache.update(snip_cache)
        self._registered_bodies.clear()
        self._registered_bodies.update(body_cache)

    def _accessor_for(self, name: str, nargs: int):
        for acc in self.accessors.get(name, []):
            if len(acc.args) == nargs:
                return acc
        return None

    def setter_snippet(
        self, name: str, pvals: list[int], nargs: int = 0
    ) -> tuple[str, list[int], list[int]]:
        """Build the width-instantiated SETTER snippet."""
        key = _fn_key(f"{name}_set", pvals)
        cached = self._snip_cache.get(key)
        if cached is not None:
            return cached
        if key in self._failed_keys:
            raise AslUnsupportedError(f"{key} is not translatable (env)")
        building = getattr(self, "_building", None)
        if building is None:
            building = self._building = []
        if key in building:
            raise AslUnsupportedError(
                f"recursive snippet call {key} via {' -> '.join(building)}"
            )
        building.append(key)
        snap = self._build_snapshot()
        try:
            acc = self._accessor_for(name, nargs)
            if acc is None or not acc.setter:
                raise AslUnsupportedError(f"setter {name} without decl")
            in_widths, _, _ = self._widths_of(
                acc.params, acc.args, acc.setter_arg_ty, pvals
            )
            consts = {p.name: v for p, v in zip(acc.params, pvals)}
            in_widths.append(type_width(acc.setter_arg_ty, consts, self.enums))
            snip, out_widths = self._build_accessor_snippet(
                key, name, acc, pvals, is_setter=True
            )
            result = (snip, out_widths, in_widths)
            self._snip_cache[key] = result
            return result
        except AslUnsupportedError:
            self._rollback(snap)
            self._failed_keys.add(key)
            raise
        finally:
            building.pop()

    def _translator(self, sb: SnippetBuilder, consts: dict) -> Translator:
        """A body translator bound to this factory's shared context."""
        return Translator(
            sb=sb,
            consts=consts,
            env_funcs=self.contract_envs,
            enums=self.enums,
            sys_regs=self.sys_regs,
            factory=self,
            globals_=self.globals_,
            allow_arbitrary=False,
        )

    def _build_body_snippet(
        self,
        key: str,
        sb: SnippetBuilder,
        params: list[A.Param],
        body_stmts: list,
        ret_types: list,
        consts: dict,
        shape: Optional[Shape] = None,
        arg_widths: Optional[list[int]] = None,
        vec_args: Optional[list[bool]] = None,
    ) -> tuple[str, list[int]]:
        """Shared core of _build_snippet/_build_accessor_snippet."""
        t = self._translator(sb, consts)
        t.ret_widths = [t._type_width(ty) for ty in ret_types]
        # integer returns keep their computed width (unbounded);
        # bitvector returns are narrowed/extended to the declared width
        t.ret_ints = [not isinstance(ty, A.TBits) for ty in ret_types]
        if shape is not None:
            # per-lane instantiation: the body runs in the caller's vector
            # context (inputs arrive per lane)
            t._vector = {
                "lanes": shape.lanes_base,
                "mult": shape.lanes_mult,
                "esize": None,
                "var": None,
            }
        _bind_params(t, params, shape, arg_widths, vec_args)
        t.t_stmts(body_stmts)
        out_widths = _emit_returns(t, len(ret_types), shape)
        name = self.register_snippet(sb)
        self.used_ops.update(sb.operations_map)
        return name, out_widths

    def _build_accessor_snippet(
        self,
        key: str,
        name: str,
        acc: A.AccessorDecl,
        pvals: list[int],
        is_setter: bool = False,
    ) -> tuple[str, list[int]]:
        """Build a snippet from an accessor GETTER / SETTER body."""
        kind = "setter" if is_setter else ("readonly" if acc.is_readonly else "getter")
        sb = SnippetBuilder(name=key, attributes=[Attribute("accessor", kind)])
        consts = {p.name: v for p, v in zip(acc.params, pvals)}
        _, _, ret_types = self._widths_of(
            acc.params, acc.args, acc.setter_arg_ty, pvals, is_setter=is_setter
        )
        if is_setter:
            formals = list(acc.args) + [
                A.Param(name=acc.setter_arg, ty=acc.setter_arg_ty)
            ]
            body = acc.setter or []
        else:
            formals = acc.args
            body = acc.getter or []

        return self._build_body_snippet(key, sb, formals, body, ret_types, consts)

    def _build_snippet(
        self,
        key: str,
        name: str,
        pvals: list[int],
        shape: Optional[Shape] = None,
        arg_widths: Optional[list[int]] = None,
        vec_args: Optional[list[bool]] = None,
    ) -> tuple[str, list[int]]:
        """Build a snippet from an arch.asl function body."""
        fn = self.funcs[name]
        sb = SnippetBuilder(name=key)
        consts = {p.name: v for p, v in zip(fn.params, pvals)}
        _, _, ret_types = self._widths_of(fn.params, fn.args, fn.return_type, pvals)

        return self._build_body_snippet(
            key,
            sb,
            fn.args,
            fn.body,
            ret_types,
            consts,
            shape=shape,
            arg_widths=arg_widths,
            vec_args=vec_args,
        )
