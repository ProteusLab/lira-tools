#!/usr/bin/env python3

# Convert the Arm MRA ASL description (mra_tools/arch) into the LIRA IR.
#
# The lowering is the 1:1 conversion of the Arm pseudocode:
#   - the __decode sections become the LIRA decode snippets computing the
#     operand values (the derived lets), with the UNDEF guards collected into
#     the constraint_decode snippet alongside the fixed-bit mask;
#   - the __execute sections become the instruction semantics;
#   - the shared functions (AddWithCarry, DecodeShift, ...) become the LIRA
#     snippets invoked through the operations with the semantic_func links.

import argparse
import re
from pathlib import Path

from lira import arch
from lira.arch import SnippetKind, SystemRegister, SystemRegisterField
from lira.arch_ser_yaml import write_arch
from lira.ir import Shape
from lira.ir_builder import ArchBuilder, SnippetBuilder
from lira.ir_ser_txt import serialize_statement_seq

from utils.asl2lira import asl, lower, mra

# The instructions converted into the LIRA IR: the scalar families matched by
# the variant-name suffix, and the SVE vector bases (the exact names, expanded
# per the esize below). Everything else in the decode table is processed but
# not emitted — the new families are added to these tables.
SCALAR_FAMILIES = (
    "_addsub_imm",
    "_addsub_shift",
    "_log_shift",
)
VECTOR_BASES = ("add_z_zz_",)

# The esize values the SVE (and later the other SIMD) size fields select:
# the size 00/01/10/11 -> the B/H/S/D element widths.
SVE_ESIZE_SUFFIXES = {0: "B", 1: "H", 2: "S", 3: "D"}

BUILTIN_NAMES = (
    "AddWithCarry",
    "DecodeShift",
    "ShiftReg",
)

# The system registers loaded into the arch (the others are parsed but not
# emitted until the semantics needs them).
SUPPORTED_SYSREGS = ("NZCV",)


def build_register_files() -> list[arch.RegisterFile]:
    x_regs = [arch.Register(f"x{i}", Shape(lanes_base=64)) for i in range(31)]
    x_regs.append(arch.Register("sp", Shape(lanes_base=64)))
    x = arch.RegisterFile(
        name="x",
        attributes=[],
        reg_size=Shape(lanes_base=64),
        regs=x_regs,
    )
    z = arch.RegisterFile(
        name="Z",
        attributes=[],
        reg_size=Shape(lanes_base=1, lanes_mult="VL"),
        regs=[
            arch.Register(f"z{i}", Shape(lanes_base=1, lanes_mult="VL"))
            for i in range(32)
        ],
    )
    return [x, z]


def build_system_registers(text: str) -> dict[str, SystemRegister]:
    """The supported system registers (regs.asl): the scalar __register
    declarations with their named fields."""
    decls = mra.parse_registers(text)
    out: dict[str, SystemRegister] = {}
    for name in SUPPORTED_SYSREGS:
        decl = decls.get(name)
        if decl is None:
            raise ValueError(f"system register '{name}' not found in regs.asl")
        if decl.array is not None:
            raise ValueError(f"system register '{name}' is an array")
        out[name] = SystemRegister(
            name=name,
            attributes=[],
            size=decl.size,
            fields=[
                SystemRegisterField(
                    name=field.name,
                    attributes=[],
                    lsb=field.lsb,
                    msb=field.msb,
                )
                for field in decl.fields
                if field.name is not None
            ],
        )
    return out


class SnippetStore:
    """The deduplicated snippet registry (the body-serialization cache)."""

    def __init__(self) -> None:
        self._counters: dict[SnippetKind, int] = {}
        self._cache: dict[str, str] = {}
        self.snippets: list = []

    def add(self, snippet, kind: SnippetKind) -> str:
        key = serialize_statement_seq(snippet.seq)
        if key in self._cache:
            return self._cache[key]
        index = self._counters.get(kind, 0)
        self._counters[kind] = index + 1
        name = f"{kind.value}_{index}"
        self._cache[key] = name
        snippet.name = name
        self.snippets.append(snippet)
        return name


def _is_undef_guard(stmt) -> bool:
    return (
        isinstance(stmt, asl.IfStmt)
        and len(stmt.then) == 1
        and not stmt.else_
        and isinstance(stmt.then[0], asl.CallStmt)
        and isinstance(stmt.then[0].call, asl.Var)
        and stmt.then[0].call.name == "UNDEFINED"
    )


def _fixed_mask(enc: mra.Encoding, variant: mra.Variant) -> tuple[int, int]:
    """The (value, mask) pair implied by the variant's fixed field bits."""
    part = 0
    mask = 0
    for field in enc.fields:
        pattern = variant.fixed.get(field.name)
        if pattern is None:
            continue
        value = int(pattern, 2)
        bits = len(pattern)
        part |= value << field.pos
        mask |= ((1 << bits) - 1) << field.pos
    return part, mask


def _field_scope(builder: SnippetBuilder, enc: mra.Encoding, variant: mra.Variant):
    """The scope parameters: the fixed fields as the constants, the variable
    fields as the extractions from the encoded word."""
    raw = builder.input(0, 32)
    params: dict[str, object] = {}
    for field in enc.fields:
        if field.name in variant.fixed:
            params[field.name] = int(variant.fixed[field.name], 2)
        else:
            params[field.name] = builder.extract(
                raw, builder.const(field.pos, 32), field.width
            )
    return params


def _constraint_snippet(
    ctx: lower.Context,
    store: SnippetStore,
    enc: mra.Encoding,
    variant: mra.Variant,
    guards: list,
) -> str:
    """The constraint_decode snippet: the fixed bits + the UNDEF guards."""
    builder = SnippetBuilder(name="constraint")
    conditions = []
    part, mask = _fixed_mask(enc, variant)
    if mask:
        raw = builder.input(0, 32)
        matched = builder.and_(raw, builder.const(mask, 32))
        conditions.append(builder.eq(matched, builder.const(part, 32)))
    else:
        raw = builder.input(0, 32)
    scope = lower.Scope(
        builder,
        ctx.builtins,
        ctx.reg_x,
        ctx.sysregs,
        params=_field_scope(builder, enc, variant),
        constants=ctx.constants,
    )
    for guard in guards:
        conditions.append(builder.not_(lower.lower_expr(ctx, scope, guard.cond)))
    valid = conditions[0] if conditions else builder.const(1, 1)
    for cond in conditions[1:]:
        valid = builder.and_(valid, cond)
    builder.output(valid, 0)
    return store.add(builder.build(), SnippetKind.CONSTRAINT)


_ESIZE_DECL_RE = re.compile(r"esize\s*=\s*8\s*<<\s*UInt\((\w+)\)")


def _esize_field(enc: mra.Encoding) -> str | None:
    """The field of the `integer esize = 8 << UInt(<field>)` decode let —
    the marker of the vector (per-esize) instructions."""
    match = _ESIZE_DECL_RE.search(enc.decode)
    return match.group(1) if match else None


def _is_supported(variant: mra.Variant) -> bool:
    return variant.name in VECTOR_BASES or any(
        variant.name.endswith(family) for family in SCALAR_FAMILIES
    )


def _size_allowed(
    ctx: lower.Context, enc: mra.Encoding, variant: mra.Variant
) -> bool:
    """The fixed esize value is legal: none of the decode guards folds to
    the constant True (e.g. `if size == '00' then UNDEFINED;` — the forbidden
    element sizes of the FNMAD-like instructions)."""
    decode_stmts = asl.parse_stmts(enc.decode)
    guards = [stmt for stmt in decode_stmts if _is_undef_guard(stmt)]
    probe = SnippetBuilder(name="probe")
    scope = lower.Scope(
        probe,
        ctx.builtins,
        ctx.reg_x,
        ctx.sysregs,
        params=_field_scope(probe, enc, variant),
        constants=ctx.constants,
    )
    for guard in guards:
        cond = lower._fold(ctx, scope, guard.cond)
        if isinstance(cond, int) and cond == 1:
            return False
    return True


def convert_variant(
    ctx: lower.Context,
    store: SnippetStore,
    builder: ArchBuilder,
    variant: mra.Variant,
    enc: mra.Encoding,
) -> None:
    if not _is_supported(variant):
        return
    esize_field = _esize_field(enc)
    if esize_field is None:
        _convert_variant_inner(ctx, store, builder, variant, enc)
        return
    # The vector form: the one encoding → one instruction per legal element
    # size (the esize field fixed; the forbidden values are dropped by the
    # decode guards, e.g. the B-size of the FNMAD-like instructions).
    field = next(f for f in enc.fields if f.name == esize_field)
    for size_value, suffix in SVE_ESIZE_SUFFIXES.items():
        if size_value >= (1 << field.width):
            continue
        sub = mra.Variant(
            name=f"{variant.name}{suffix}",
            encoding=variant.encoding,
            fixed={
                **variant.fixed,
                esize_field: f"{size_value:0{field.width}b}",
            },
        )
        if not _size_allowed(ctx, enc, sub):
            continue
        _convert_variant_inner(ctx, store, builder, sub, enc)


def _convert_variant_inner(
    ctx: lower.Context,
    store: SnippetStore,
    builder: ArchBuilder,
    variant: mra.Variant,
    enc: mra.Encoding,
) -> None:

    decode_stmts = asl.parse_stmts(enc.decode)
    guards = [stmt for stmt in decode_stmts if _is_undef_guard(stmt)]
    body = [stmt for stmt in decode_stmts if not _is_undef_guard(stmt)]

    # The decode snippet: the derived operand values from the encoded word.
    decode_builder = SnippetBuilder(name="decode")
    scope_params = _field_scope(decode_builder, enc, variant)
    scope = lower.Scope(
        decode_builder,
        ctx.builtins,
        ctx.reg_x,
        ctx.sysregs,
        params=scope_params,
        constants=ctx.constants,
    )
    for stmt in body:
        lower.lower_stmt(ctx, scope, stmt)

    # The operands: the derived lets (the folded constants stay the constants).
    operands: list[str] = []
    operand_sizes: list[int] = []
    for name in scope.vars:
        if name in scope_params:
            continue
        value = scope.vars[name]
        if isinstance(value, lower.Value):
            operands.append(name)
            operand_sizes.append(value.width)
            decode_builder.output(value, len(operands) - 1)
    decode_name = store.add(decode_builder.build(), SnippetKind.DECODE)

    constraint_name = _constraint_snippet(ctx, store, enc, variant, guards)

    # The semantic: the __execute body over the operand inputs.
    sem_builder = SnippetBuilder(name=variant.name)
    sem_params: dict[str, object] = {
        name: sem_builder.input(i, size)
        for i, (name, size) in enumerate(zip(operands, operand_sizes))
    }
    for name, value in scope.vars.items():
        if name in scope_params or name in sem_params:
            continue
        if isinstance(value, int):
            sem_params[name] = value
    scope = lower.Scope(
        sem_builder,
        ctx.builtins,
        ctx.reg_x,
        ctx.sysregs,
        params=sem_params,
        constants=ctx.constants,
    )
    for stmt in asl.parse_stmts(enc.execute):
        lower.lower_stmt(ctx, scope, stmt)
    semantic = store.add(sem_builder.build(), SnippetKind.SEMANTIC)

    part, mask = _fixed_mask(enc, variant)
    encoding = arch.InstructionEncoding(
        encoded_size=32,
        const_encoding_part=part,
        const_mask=mask,
        decode=[decode_name],
        encode="",
        constraint_decode=constraint_name,
        constraint_encode="",
    )
    instruction = arch.Instruction(
        name=variant.name,
        attributes=[],
        operand_sizes=operand_sizes,
        operand_names=operands,
        encoding=encoding,
        syntaxes=[],
        semantic=semantic,
    )
    builder.add_instruction(instruction)


def build_arch(arch_dir: Path) -> arch.Arch:
    instrs_text = (arch_dir / "arch_instrs.asl").read_text()
    decode_text = (arch_dir / "arch_decode.asl").read_text()
    shared_text = (arch_dir / "arch.asl").read_text()
    regs_text = (arch_dir / "regs.asl").read_text()

    encodings = mra.parse_instrs(instrs_text)
    variants = mra.parse_table(decode_text)
    funcs = mra.parse_funcs(shared_text)

    reg_files = build_register_files()
    ctx = lower.Context(reg_files[0], reg_files[1])
    ctx.sysregs.update(build_system_registers(regs_text))
    ctx.constants.update(mra.parse_enums(shared_text))
    ctx.constants.update(mra.parse_constants(shared_text))
    for name in BUILTIN_NAMES:
        if name in funcs:
            ctx.define_builtin(asl.parse_func(funcs[name]))

    builder = ArchBuilder(
        name="a64",
        pc=arch.Register("pc", Shape(lanes_base=64)),
        attributes=[],
    )
    for rf in reg_files:
        builder.add_register_file(rf)
    for sr in ctx.sysregs.values():
        builder.add_system_register(sr)

    store = SnippetStore()
    for variant in variants:
        enc = encodings.get(variant.encoding)
        if enc is None:
            continue
        convert_variant(ctx, store, builder, variant, enc)

    for snippet in store.snippets:
        builder.add_snippet(snippet)
    for snippet in ctx.snippets:
        builder.add_snippet(snippet)
    for op in ctx.ops:
        builder.add_operation(op)
    for env in ctx.env_funcs:
        builder.add_env_func(env)

    return builder.build()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert the Arm MRA ASL description into the LIRA IR"
    )
    parser.add_argument(
        "arch_dir", type=Path, help="the mra_tools/arch directory"
    )
    parser.add_argument("output", type=Path, help="the output LIRA YAML")
    args = parser.parse_args()
    write_arch(build_arch(args.arch_dir), args.output)
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
