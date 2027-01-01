from __future__ import annotations

from typing import Optional

from lira.arch import EnvironmentFunction, Instruction, InstructionEncoding
from lira.ir_builder import ArchBuilder, SnippetBuilder

from asl2lira import arch_model
from asl2lira.ast import nodes as A
from asl2lira.ast import visitor as av
from asl2lira.ast.enums import AslValKind
from asl2lira.errors import AslUnsupportedError

from asl2lira.translate.const_fold import _type_width_static, eval_const
from asl2lira.translate.helpers import (
    FLAG_NAMES,
    FORCE_SUFFIX_FIELDS,
    WIDTH_NAMES,
    _BITCALLS,
)
from asl2lira.translate.translator import FunctionFactory, Translator

# ---------------------------------------------------------------------------
# variants


def _expr_field(expr: A.Expr) -> Optional[str]:
    if isinstance(expr, A.Var):
        return expr.name
    if isinstance(expr, A.Slice) and len(expr.slices) == 1:
        return _expr_field(expr.e)
    if isinstance(expr, A.Call) and expr.name in ("UInt", "SInt") and expr.args:
        return _expr_field(expr.args[0])
    return None


def _stmt_lhs(s):
    if isinstance(s, A.Decl):
        return (s.names if isinstance(s.names, list) else [s.names])[0]
    if isinstance(s, A.Assign) and isinstance(s.lv, A.LVar):
        return s.lv.name
    return None


def _stmt_init(s):
    if isinstance(s, A.Decl):
        return s.init
    if isinstance(s, A.Assign) and isinstance(s.lv, A.LVar):
        return s.e
    return None


def _opts_all_values(opts, fw, f):
    if f in fw:
        opts[f] = [(v, (1 << fw[f]) - 1) for v in range(1 << fw[f])]


def _bitcall(x, fw, local_map, visited=None):
    if visited is None:
        visited = set()
    if isinstance(x, A.Call) and x.name in _BITCALLS and x.args:
        a = x.args[0]
        if isinstance(a, A.Var):
            if a.name in fw:
                return x.name, a.name, 0, fw[a.name]
            if a.name in local_map:
                if a.name in visited:
                    return None
                return _bitcall(local_map[a.name], fw, local_map, visited | {a.name})
        if (
            isinstance(a, A.Slice)
            and isinstance(a.e, A.Var)
            and a.e.name in fw
            and len(a.slices) == 1
        ):
            s = a.slices[0]
            if isinstance(s, A.SliceRange):
                lo, hi = s.lo, s.hi
                lo = eval_const(lo, {}) if not isinstance(lo, int) else lo
                hi = eval_const(hi, {}) if not isinstance(hi, int) else hi
                if lo is None or hi is None:
                    return None
                lo, hi = min(lo, hi), max(lo, hi)
                return x.name, a.e.name, lo, hi - lo + 1
        return None
    for c in av.iter_exprs(x):
        if c is x:
            continue
        r = _bitcall(c, fw, local_map, visited)
        if r is not None:
            return r
    return None


def _fields_of(x, fw, local_map, visited=None):
    """Field names the expr depends on (resolving local chains)."""
    if visited is None:
        visited = set()
    out = set()
    f = _expr_field(x)
    if f is not None:
        if f in fw:
            out.add(f)
        elif f in local_map:
            if f in visited:
                return out
            out |= _fields_of(local_map[f], fw, local_map, visited | {f})
        return out
    for c in av.iter_exprs(x):
        if c is x:
            continue
        out |= _fields_of(c, fw, local_map, visited)
    return out


def _opts_from_width_init(e, fw, local_map, opts):
    bc = _bitcall(e, fw, local_map)
    if bc is not None:
        name, f, off, subw = bc
        if f in fw and f not in opts and name != "HighestSetBit":
            # HighestSetBitNZ/LowestSetBit(NZ):
            # bit k+off set, bits above clear, lower bits free
            opts[f] = [
                (1 << (k + off), ((1 << (k + 1)) - 1) << off) for k in range(subw)
            ]
    else:
        for f in sorted(_fields_of(e, fw, local_map)):
            if f in fw and f not in opts:
                _opts_all_values(opts, fw, f)


def _width_field_options(decode_stmts, enc):
    """Options of the width-driving fields: {field: [(value, mask), ...]}."""
    fw = {f.name: f.width for f in enc.fields}

    # locals: name -> defining init expr
    # For chains like:
    #   size = LowestSetBit(imm5);
    #   esize = 8 << UInt(size);
    local_map = {}
    for s in decode_stmts:
        lhs = _stmt_lhs(s)
        e = _stmt_init(s)
        if lhs is not None and e is not None:
            local_map.setdefault(lhs, e)

    def flat(stmts):
        for s in stmts:
            yield s
            if isinstance(s, A.If):
                yield from flat(s.then)
                yield from flat(s.else_ or [])
            elif isinstance(s, A.Case):
                for alt in s.alts:
                    yield from flat(alt.stmts)

    opts: dict[str, list[tuple[int, int]]] = {}
    for s in flat(decode_stmts):
        lhs = _stmt_lhs(s)
        e = _stmt_init(s)
        if lhs is not None and e is not None and lhs in WIDTH_NAMES:
            _opts_from_width_init(e, fw, local_map, opts)
    return opts


_FOLD_NAMES = WIDTH_NAMES | FLAG_NAMES | {"memop", "tsize", "op"}


def _fold_decode(stmts, consts, enums, widths, masks):
    """Fold decode statements into consts."""
    for s in stmts:
        if isinstance(s, (A.Decl, A.Assign)):
            lhs = _stmt_lhs(s)
            e = _stmt_init(s)
            if lhs is None or e is None or lhs not in _FOLD_NAMES:
                continue
            v = eval_const(e, consts, enums, widths, masks)
            if v is not None:
                consts[lhs] = v
        elif isinstance(s, A.If):
            c = eval_const(s.cond, consts, enums, widths, masks)
            if c is None:
                continue
            branch = s.then if c else (s.else_ or [])
            if _fold_decode(branch, consts, enums, widths, masks) is None:
                return None
        elif isinstance(s, A.CallStmt) and s.name == "EndOfDecode" and s.args:
            a = s.args[0]
            if isinstance(a, A.Var) and a.name == "Decode_UNDEF":
                return None  # statically-taken UNDEFINED path
    return consts


def _enum_combos(opts):
    """Cartesian product over field options -> [(consts, masks)]."""
    fields = sorted(opts.keys())
    if not fields:
        return [({}, {})]
    out = []

    def rec(i, consts, masks):
        if i == len(fields):
            out.append((consts, masks))
            return
        f = fields[i]
        for v, m in opts[f]:
            rec(i + 1, {**consts, f: v}, {**masks, f: m})

    rec(0, {}, {})
    return out


def _variant_suffix(consts: dict[str, int], masks: dict[str, int]) -> str:
    suffix = ""
    esize = consts.get("esize")
    datasize = consts.get("datasize")
    if esize is not None and datasize is not None:
        suffix = f"_e{esize}_w{datasize}"
    elif datasize is not None:
        suffix = f"_w{datasize}"
    elif esize is not None:
        suffix = f"_e{esize}"
    for f in sorted(FORCE_SUFFIX_FIELDS & set(masks)):
        suffix += f"_{f}{consts[f]}"
    return suffix


def _leaf_constraint_bits(leaf) -> tuple[int, int]:
    """(const_part, mask) over the raw word from a tree leaf's path predicates."""
    part = 0
    mask = 0
    for op, value, m, width, lsb, _name in leaf.constraints:
        full = (1 << width) - 1
        mask |= m << lsb
        if op == "EQ" and m == full:
            part |= value << lsb
    return part, mask


def translate_instruction(
    inst: A.Instruction,
    arch_builder: ArchBuilder,
    enums: dict[str, int],
    env_funcs: dict[str, EnvironmentFunction],
    factory: FunctionFactory,
    used_ops: dict,
    tree_leaves: dict,
) -> None:
    """Translate one __instruction block (all variants) into arch snippets."""
    if inst.execute is None:
        raise AslUnsupportedError(f"{inst.name}: no __execute")
    seen: set[str] = set()
    for enc in inst.encodings:
        leaves = tree_leaves.get(enc.name, [])
        if not leaves:
            continue  # encoding not reachable in the A64 decode tree
        decode_stmts = (enc.decode or []) + (inst.postdecode or [])
        widths = {f.name: f.width for f in enc.fields}
        for leaf in leaves:
            base_consts = dict(leaf.field_consts)
            base_masks = dict(leaf.field_masks)
            base_part, base_mask = _leaf_constraint_bits(leaf)
            opts = _width_field_options(decode_stmts, enc)
            # narrow enumeration by tree-fixed bits
            for f, options in list(opts.items()):
                if f in base_masks and base_masks[f] == (1 << widths[f]) - 1:
                    del opts[f]  # fully fixed by the tree
                    continue
                if f in base_masks:
                    opts[f] = [
                        (v, m)
                        for v, m in options
                        if (v & base_masks[f])
                        == (base_consts.get(f, 0) & base_masks[f])
                    ]
            for c2, m2 in _enum_combos(opts):
                consts = {**base_consts, **c2}
                masks = {**base_masks, **m2}
                # verify the tree path predicates against this combo
                if not _leaf_matches(leaf, consts):
                    continue
                folded = _fold_decode(
                    decode_stmts, dict(consts), enums, widths, dict(masks)
                )
                if folded is None:
                    continue  # statically UNDEFINED/SEE variant
                consts = folded
                suffix = _variant_suffix(consts, masks)
                part, mask = base_part, base_mask
                for f, m in masks.items():
                    if not any(x.name == f for x in enc.fields):
                        continue  # tree-only field (not an encoding field)
                    lsb, w = _field_info(enc, f)
                    part |= consts[f] << lsb
                    mask |= m << lsb
                name = enc.name + suffix
                if name in seen:
                    continue
                seen.add(name)
                _emit_variant(
                    inst,
                    enc,
                    leaf,
                    consts,
                    masks,
                    part,
                    mask,
                    suffix,
                    arch_builder,
                    enums,
                    env_funcs,
                    factory,
                    used_ops,
                )


def _leaf_matches(leaf, consts: dict[str, int]) -> bool:
    for op, value, m, _width, _lsb, fname in leaf.constraints:
        if fname is None:
            continue  # raw subject slice — handled via const part/mask
        fv = consts.get(fname)
        if fv is None:
            return False
        got = (fv & m) == value
        if (op == "EQ" and not got) or (op == "NE" and got):
            return False
    return True


def _field_info(enc: A.Encoding, name: str) -> tuple[int, int]:
    for f in enc.fields:
        if f.name == name:
            return f.msb, f.width  # msb is the LSB position (bit index)
    raise AslUnsupportedError(f"unknown field {name}")


def _skip_folded(stmts, consts: dict[str, int], enums: dict[str, int]) -> list:
    """Drop decode statements already resolved by variant folding."""
    out = []
    for s in stmts:
        if isinstance(s, A.Decl):
            names = s.names if isinstance(s.names, list) else [s.names]
            if s.init is None:
                if all(n in consts for n in names):
                    continue
                out.append(s)
            elif all(n in consts for n in names):
                continue
            else:
                out.append(s)
        elif isinstance(s, A.If):
            c = eval_const(s.cond, consts, enums)
            if c is not None:
                body = s.then if c else (s.else_ or [])
                out.extend(_skip_folded(body, consts, enums))
            else:
                out.append(s)
        else:
            out.append(s)
    return out


def _emit_variant(
    inst,
    enc,
    leaf,
    consts,
    masks,
    part,
    mask,
    suffix,
    arch_builder,
    enums,
    env_funcs,
    factory,
    used_ops,
):
    base = enc.name + suffix
    decode_stmts = (enc.decode or []) + (inst.postdecode or [])

    # collect operand names/widths from decode decls & assigns (in order)
    operand_names = []
    operand_sizes = []

    for s in decode_stmts:
        if isinstance(s, A.Decl):
            w = _type_width_static(s.ty, consts) if s.ty is not None else 32
            names = s.names if isinstance(s.names, list) else [s.names]
            for n in names:
                if n is None:
                    continue
                operand_names.append(n)
                operand_sizes.append(w)
        elif isinstance(s, A.Assign) and isinstance(s.lv, A.LVar):
            operand_names.append(s.lv.name)
            operand_sizes.append(32)

    # --- decode snippet (one per variant, N outputs = operands) --------------
    sb = SnippetBuilder(name=f"{base}_decode")
    t = Translator(
        sb=sb,
        consts=dict(consts),
        env_funcs=env_funcs,
        enums=enums,
        sys_regs=factory.sys_regs,
        factory=factory,
        globals_=factory.globals_,
        allow_arbitrary=True,
    )
    op_width = dict(zip(operand_names, operand_sizes))

    for k, v in consts.items():
        t.env[k] = sb.const(v, op_width.get(k, 32))

    raw = sb.input(0, 32)
    for f in enc.fields:
        if f.name in consts:
            continue
        t.env[f.name] = sb.extract(raw, sb.const(f.msb, 32), f.width)

    # tree-declared __field names (decode-tree slices like imm16);
    # leaf.fields values are (lsb, width) — same convention as __field
    for fname, (flsb, fwidth) in leaf.fields.items():
        if fname in t.env or fname in consts:
            continue
        t.env[fname] = sb.extract(raw, sb.const(flsb, 32), fwidth)

    t.t_stmts(_skip_folded(decode_stmts, consts, enums))
    for i, name in enumerate(operand_names):
        v = t.env.get(name)
        if v is None:
            raise AslUnsupportedError(f"decode operand {name} unbound", enc.pos)
        sb.output(v, i)

    decode_name = factory.register_snippet(sb)
    used_ops.update(sb.operations_map)
    decode_names = [decode_name]

    # --- semantic snippet -----------------------------------------------------
    sb = SnippetBuilder(name=f"{base}_semantic")
    t = Translator(
        sb=sb,
        consts=dict(consts),
        env_funcs=env_funcs,
        enums=enums,
        sys_regs=factory.sys_regs,
        factory=factory,
        globals_=factory.globals_,
        allow_arbitrary=True,
    )

    for i, (name, size) in enumerate(zip(operand_names, operand_sizes)):
        inp = sb.input(i, size)
        t.env[name] = sb.const(consts[name], size) if name in consts else inp
        t.value_types[name] = AslValKind.INT if size == 32 else AslValKind.BITS

    # vector context (SVE/NEON lane loops)
    if (
        inst.execute is not None
        and any(isinstance(s, A.For) for s in inst.execute)
        and consts.get("elements") != 1
    ):
        esize = consts.get("esize")
        if esize is None:
            raise AslUnsupportedError("vector loop without esize", enc.pos)

        lanes = consts.get("elements") or 128 // esize
        mult = None if consts.get("elements") is not None else arch_model.VL_MULT
        t._vector = {"lanes": lanes, "mult": mult, "esize": esize, "var": None}

    t.t_stmts(inst.execute)
    sem_name = factory.register_snippet(sb)
    used_ops.update(sb.operations_map)

    # --- constraint snippet ---------------------------------------------------
    csb = SnippetBuilder(name=f"{base}_constraint")
    raw = csb.input(0, 32)
    masked = csb.and_(raw, csb.dyn_const("const_mask", 32))
    result = csb.eq(masked, csb.dyn_const("const_encoding_part", 32))
    csb.output(result, 0)
    constraint_name = factory.register_snippet(csb, kind="constraint")
    used_ops.update(csb.operations_map)

    encoding = InstructionEncoding(
        encoded_size=32,
        const_encoding_part=part,
        const_mask=mask,
        decode=decode_names,
        encode="",
        constraint_decode=constraint_name,
        constraint_encode="",
    )

    instr = Instruction(
        name=base,
        attributes=[],
        operand_sizes=operand_sizes,
        operand_names=operand_names,
        encoding=encoding,
        syntaxes=[],
        semantic=sem_name,
    )

    arch_builder.add_instruction(instr)
