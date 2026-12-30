from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from lira.arch import SystemRegister, SystemRegisterField
from lira.arch_ser_yaml import write_arch
from lira.ir_builder import ArchBuilder

from asl2lira import arch_model
from asl2lira.ast import nodes as A
from asl2lira.ast import tree_walk as _tree_walk
from asl2lira.ast import visitor as _visitor
from asl2lira.ast.enums import AslGlobalStorageKind, AslLitKind
from asl2lira.asllib import parser as _parser
from asl2lira.errors import AslError
from asl2lira.translate.helpers import TRANSLATOR_ACCESSORS
from asl2lira.translate.translator import FunctionFactory
from asl2lira.translate.variants import translate_instruction


def _split(value: str) -> list[str]:
    return [s.strip() for s in value.split(",") if s.strip()]


def _count_stmts(stmts) -> int:
    n = 0
    for s in stmts:
        n += 1
        for attr in ("then", "else_", "body"):
            v = getattr(s, attr, None)
            if isinstance(v, list):
                n += _count_stmts(v)
        elsifs = getattr(s, "elsifs", None)
        if isinstance(elsifs, list):
            for _, b in elsifs:
                n += _count_stmts(b)
        alts = getattr(s, "alts", None)
        if isinstance(alts, list):
            for alt in alts:
                n += _count_stmts(alt.stmts)
        otherwise = getattr(s, "otherwise", None)
        if isinstance(otherwise, list):
            n += _count_stmts(otherwise)
    return n


def _print_stats(decls: list) -> None:
    counts: dict[str, int] = {}
    for d in decls:
        key = type(d).__name__
        counts[key] = counts.get(key, 0) + 1
    for key in sorted(counts):
        print(f"  {key}: {counts[key]}")
    for d in decls:
        if isinstance(d, A.Instruction):
            n_dec = sum(len(e.decode) for e in d.encodings)
            n_enc = len(d.encodings)
            print(
                f"  instr {d.name}: encodings={n_enc} "
                f"decode_stmts={n_dec} execute_stmts={_count_stmts(d.execute)}"
            )
        elif isinstance(d, A.FuncDecl):
            print(
                f"  func {d.name}: params={len(d.args)} "
                f"body_stmts={_count_stmts(d.body)}"
            )


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    ap = argparse.ArgumentParser(
        prog="asl2lira",
        description="Convert mra_tools ASL to LIRA IR.",
    )
    ap.add_argument(
        "--asl-path", required=True, help="directory with mra_tools .asl files"
    )
    ap.add_argument(
        "--files",
        default="arch.asl,arch_instrs.asl,arch_decode.asl,regs.asl",
        help="comma-separated .asl files to parse",
    )
    ap.add_argument(
        "--instrs",
        default="",
        help="comma-separated instruction names to keep " "(empty = all)",
    )
    ap.add_argument(
        "--funcs",
        default="",
        help="comma-separated function names to keep (empty = all)",
    )
    ap.add_argument("--stats", action="store_true", help="print parse statistics")
    ap.add_argument("--output", default=None, help="LIRA IR YAML output path")
    args = ap.parse_args(argv)

    instr_filter = set(_split(args.instrs))
    func_filter = set(_split(args.funcs))

    asl_root = Path(args.asl_path)
    all_decls: list = []
    for fname in _split(args.files):
        path = asl_root / fname
        logging.info("== %s", fname)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            tree = _parser.parse(text, source=path)
        except (AslError, OSError) as e:
            logging.error("asl2lira: %s: %s", fname, e)
            return 1
        decls = tree.decls
        if instr_filter:
            decls = [
                d
                for d in decls
                if not isinstance(d, A.Instruction) or d.name in instr_filter
            ]
        if func_filter:
            decls = [
                d
                for d in decls
                if not isinstance(d, A.FuncDecl) or d.name in func_filter
            ]
        all_decls.extend(decls)
        logging.info("parsed %d top-level decls", len(decls))
        if args.stats:
            _print_stats(decls)

    if args.output:
        try:
            _generate(all_decls, args.output)
        except AslError as e:
            logging.error("asl2lira: generation failed: %s", e)
            return 1
    return 0


def _collect_feats(nodes: list) -> set[str]:
    """FEAT_* names used by IsFeatureImplemented() in the translated unit."""
    feats: set[str] = set()
    for inst in nodes:
        for node in _visitor.iter_nodes(inst):
            if isinstance(node, A.Call) and node.name == "IsFeatureImplemented":
                for a in node.args:
                    if isinstance(a, A.Var) and a.name.startswith("FEAT_"):
                        feats.add(a.name)
    return feats


def _generate(decls: list, output: str) -> None:
    """Translate parsed ASL decls into a LIRA Arch and write YAML."""
    enums = _collect_enums(decls)

    builder = ArchBuilder(name="AArch64", pc=arch_model.PC_REG, attributes=[])
    for rf in arch_model.REGISTER_FILES:
        builder.add_register_file(rf)

    sys_regs = _collect_sys_regs(decls, builder)
    factory = _build_factory(decls, builder, enums, sys_regs)
    _translate_instructions(decls, builder, enums, factory, output)


def _collect_enums(decls: list) -> dict[str, int]:
    """Enum indices: TEnum items, v1 constant globals, FEAT_* names."""
    enums: dict[str, int] = {}
    for d in decls:
        if isinstance(d, A.TypeDecl) and isinstance(d.ty, A.TEnum):
            for i, item in enumerate(d.ty.items):
                enums[item] = i
        # v1 `constant NAME : bits(n) = '...';` globals (EL0..EL3 etc.)
        elif (
            isinstance(d, A.GlobalStorage)
            and d.kind == AslGlobalStorageKind.CONSTANT
            and isinstance(d.init, A.Literal)
        ):
            lit = d.init
            if lit.kind == AslLitKind.BITS:
                enums[d.name] = int(lit.value, 2)
            elif lit.kind == AslLitKind.INT:
                enums[d.name] = int(lit.value.replace("_", ""), 0)
            elif lit.kind == AslLitKind.BOOL:
                enums[d.name] = 1 if lit.value in (True, "TRUE") else 0

    for feat in sorted(_collect_feats(decls)):
        if feat not in enums:
            enums[feat] = len(enums)
    return enums


def _collect_sys_regs(decls: list, builder: ArchBuilder) -> dict[str, SystemRegister]:
    """System-register context: {name -> SystemRegister}"""
    sys_regs: dict = {}
    for d in decls:
        # Array forms (`array [[lo..hi]] of __register ...`) are skipped
        # LIRA SystemRegister models only a single register.
        if not isinstance(d, A.RegisterDecl) or d.array_lo is not None:
            continue
        fields = []
        seen = set()
        for msb, lsb, name in d.fields:
            if name is None:
                continue
            key = (name, lsb, msb)
            if key in seen:
                continue
            seen.add(key)
            fields.append(
                SystemRegisterField(name=name, attributes=[], lsb=lsb, msb=msb)
            )
        sys_regs[d.name] = SystemRegister(
            name=d.name, attributes=[], size=d.size, fields=fields
        )

    pstate = next(
        (d for d in decls if isinstance(d, A.GlobalStorage) and d.name == "PSTATE"),
        None,
    )

    if pstate is None:
        raise AslError("arch.asl PSTATE collection declaration not found")

    pstate_fields = [
        (f.name, int(f.ty.width.value.replace("_", ""), 0)) for f in pstate.ty.fields
    ]
    sys_regs["PSTATE"] = arch_model.pack_fields("PSTATE", pstate_fields)
    for sr in sys_regs.values():
        builder.add_system_register(sr)

    return sys_regs


def _build_factory(
    decls: list, builder: ArchBuilder, enums: dict, sys_regs: dict
) -> FunctionFactory:
    """Register contract envs and collect the ASL function context."""
    for func in arch_model.CONTRACT_ENVS.values():
        builder.add_env_func(func)

    instructions = [d for d in decls if isinstance(d, A.Instruction)]
    if not instructions:
        raise AslError(
            "no instructions to translate " "(pass --instrs with arch_instrs.asl names)"
        )

    funcs = {d.name: d for d in decls if isinstance(d, A.FuncDecl)}

    accessors: dict[str, list] = {}
    for a in (d for d in decls if isinstance(d, A.AccessorDecl)):
        if a.name in TRANSLATOR_ACCESSORS:
            continue
        accessors.setdefault(a.name, []).append(a)

    globals_: set[str] = set()
    for d in decls:
        if isinstance(d, A.GlobalStorage) and d.kind != AslGlobalStorageKind.CONSTANT:
            globals_.add(d.name)
        elif isinstance(d, A.VarDecls):
            globals_.update(n for n in d.names if n is not None)

    return FunctionFactory(
        arch_builder=builder,
        funcs=funcs,
        enums=enums,
        sys_regs=sys_regs,
        contract_envs=arch_model.CONTRACT_ENVS,
        accessors=accessors,
        globals_=frozenset(globals_),
    )


def _translate_instructions(
    decls: list,
    builder: ArchBuilder,
    enums: dict,
    factory: FunctionFactory,
    output: str,
) -> None:
    """Emit one LIRA Instruction per decode variant; build and write."""
    instructions = [d for d in decls if isinstance(d, A.Instruction)]
    # decode tree: {__encoding name: [TreeLeaf, ...]} for the A64 tree
    tree_leaves: dict = {}
    for d in decls:
        if isinstance(d, A.DecodeTree) and d.name == "A64":
            tree_leaves = _tree_walk.leaves_by_encoding(d)
            break
    for inst in instructions:
        translate_instruction(
            inst,
            builder,
            enums,
            factory.contract_envs,
            factory,
            factory.used_ops,
            tree_leaves,
        )

    for op in factory.used_ops.values():
        builder.add_operation(op)

    arch = builder.build()
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    write_arch(arch, output)
    logging.info(
        "asl2lira: converted %d instruction(s) to %s", len(arch.instructions), output
    )


if __name__ == "__main__":
    sys.exit(main())
