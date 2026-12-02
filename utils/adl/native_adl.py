"""Validation and deterministic composition of native LIRA YAML fragments."""

from __future__ import annotations

import re
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from io import StringIO
from typing import Any

from lira.arch import Arch, Instruction, Operation, Snippet
from lira.arch_ser_yaml import from_serializable, to_serializable
from lira.ir import StatementSeq
from lira.ir_ops import TypeCheckError, from_operation
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from interpreter import Machine
from .native_schema import (
    NativeSchemaError,
    check_arch_structure,
    check_fragment_structure,
)

SUPPORTED_OPS = frozenset(
    {
        "not",
        "neg",
        "popcnt",
        "clz",
        "ctz",
        "reverse",
        "add",
        "sub",
        "mul",
        "and",
        "orr",
        "xor",
        "lsl",
        "lsr",
        "asr",
        "ror",
        "rol",
        "eq",
        "ne",
        "slt",
        "sle",
        "sgt",
        "sge",
        "ult",
        "ule",
        "ugt",
        "uge",
        "add_overflow",
        "sub_overflow",
        "div_u",
        "div_s",
        "rem_u",
        "rem_s",
        "select",
        "extend_zero",
        "extend_sign",
        "extract_low",
    }
)
KINDS = {
    "instruction": "instructions",
    "operation": "operations",
    "snippet": "snippets",
    "float_operation": "float_operations",
    "register_file": "register_files",
    "environment": "environment_functions",
    "table": "tables_int",
    "system_register": "system_registers",
}
MAX_TEXT = 8 * 1024 * 1024
MAX_FRAGMENT_STATEMENTS = 4096


@dataclass(frozen=True)
class Reservation:
    width: int
    mask: int
    value: int

    @classmethod
    def parse(cls, raw: Any) -> Reservation:
        if not isinstance(raw, dict):
            raise TypeError("reservation must be an object")
        try:
            width, mask, value = (
                int(raw[k], 0) if isinstance(raw[k], str) else raw[k]
                for k in ("width", "mask", "value")
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("reservation requires width, mask, and value") from exc
        if any(type(x) is not int for x in (width, mask, value)) or width != 32:
            raise ValueError("only 32-bit integer reservations are supported")
        if not 0 < mask < 1 << width or not 0 <= value < 1 << width or value & ~mask:
            raise ValueError("reservation mask or fixed value is invalid")
        return cls(width, mask, value)

    def wire(self) -> dict[str, int]:
        return {"width": self.width, "mask": self.mask, "value": self.value}


def overlaps(a: Reservation, b: Reservation) -> bool:
    return a.width == b.width and ((a.value ^ b.value) & (a.mask & b.mask)) == 0


def issue(code: str, location: str, message: str) -> dict[str, str]:
    return {"code": code, "location": location, "message": message}


def execution_diagnostics(arch: Arch, ins: Instruction) -> list[dict[str, str]]:
    """Report unsupported constructs in semantics and reachable scalar helpers.

    This is a static capability check, not a proof that every operand can run.
    Encoding and decoding constraints are inspected separately by their tools.
    """
    operations = {op.name: op for op in arch.operations}
    snippets = {sn.name: sn for sn in arch.snippets}
    registers = {rf.name: rf for rf in arch.register_files}
    pending = [(f"instruction.{ins.name}.semantic", ins.semantic)]
    seen = set()
    diagnostics = []
    while pending:
        location, seq = pending.pop()
        if location in seen:
            continue
        seen.add(location)
        for index, st in enumerate(seq.stmts):
            where = f"{location}.statement[{index}]"
            if st.shape.lanes_mult is not None or st.shape.lanes_base != 1:
                diagnostics.append(
                    issue(
                        "unsupported_shape", where, "only scalar execution is supported"
                    )
                )
            elif st.kind in ("env", "cond_env"):
                if st.specifier not in ("pc_read", "pc_write"):
                    diagnostics.append(
                        issue(
                            "unsupported_effect",
                            where,
                            f"unavailable environment hook {st.specifier}",
                        )
                    )
            elif st.kind in ("read", "write"):
                rf = registers.get(st.specifier)
                if rf is None or rf.reg_size.lanes_mult is not None:
                    diagnostics.append(
                        issue(
                            "unsupported_effect",
                            where,
                            f"unavailable register file {st.specifier}",
                        )
                    )
            elif st.kind == "op":
                op = operations.get(st.specifier)
                if op is None:
                    diagnostics.append(
                        issue("reference", where, f"missing operation {st.specifier}")
                    )
                elif op.semantic_base:
                    if op.semantic_base not in SUPPORTED_OPS:
                        diagnostics.append(
                            issue(
                                "unsupported_operation",
                                where,
                                f"unsupported base {op.semantic_base}",
                            )
                        )
                elif op.semantic_func in snippets:
                    pending.append(
                        (f"snippet.{op.semantic_func}", snippets[op.semantic_func].seq)
                    )
                elif not op.semantic_table or not any(
                    t.name == op.semantic_table for t in arch.tables_int
                ):
                    diagnostics.append(
                        issue(
                            "unsupported_operation",
                            where,
                            f"unavailable helper for {op.name}",
                        )
                    )
            elif st.kind not in ("input", "output", "const"):
                diagnostics.append(
                    issue(
                        "unsupported_effect", where, f"unsupported statement {st.kind}"
                    )
                )
    return diagnostics


def _valid_names(names) -> bool:
    return (
        isinstance(names, list)
        and all(isinstance(name, str) and name for name in names)
        and len(set(names)) == len(names)
    )


def _check_aliases(arch: Arch) -> None:
    files = {rf.name: rf for rf in arch.register_files}
    owners = {}
    for rf in arch.register_files:
        for attribute in rf.attributes:
            if not isinstance(attribute, str):
                raise ValueError(f"invalid register file attribute on {rf.name}")
            if not attribute.startswith("alias."):
                continue
            match = re.fullmatch(r"alias\.(\w+)@0\+(\d+)", attribute)
            if not match or match[1] not in files:
                raise ValueError(f"invalid register alias on {rf.name}: {attribute}")
            view = files[match[1]]
            width = int(match[2])
            if (
                width != view.reg_size.lanes_base
                or width > rf.reg_size.lanes_base
                or view.reg_size.lanes_mult is not None
                or len(view.regs) != len(rf.regs)
                or view.name in owners
            ):
                raise ValueError(
                    f"incompatible register alias on {rf.name}: {attribute}"
                )
            owners[view.name] = rf.name
    checked = set()
    for view in owners:
        seen = set()
        name = view
        while name in owners and name not in checked:
            if name in seen:
                raise ValueError(f"cyclic register file alias: {name}")
            seen.add(name)
            name = owners[name]
        checked.update(seen)


def _yaml_data(text: str) -> dict[str, Any]:
    if not isinstance(text, str) or not text or len(text.encode("utf-8")) > MAX_TEXT:
        raise ValueError(f"YAML text must be 1 to {MAX_TEXT} UTF-8 bytes")
    try:
        data = YAML(typ="safe").load(text)
    except YAMLError as exc:
        raise ValueError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TypeError("YAML root must be a mapping")
    return data


def parse_arch(text: str) -> Arch:
    data = _yaml_data(text)
    check_arch_structure(data)
    try:
        arch = from_serializable(Arch, data)
    except (
        AssertionError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        TypeCheckError,
        ValueError,
    ) as exc:
        raise ValueError(f"invalid architecture: {exc or type(exc).__name__}") from exc
    for operation, declared in zip(arch.operations, data["operations"]):
        if (
            operation.inputs != declared["inputs"]
            or operation.outputs != declared["outputs"]
        ):
            raise ValueError(f"invalid operation signature: {operation.name}")
    for field in KINDS.values():
        values = getattr(arch, field)
        if not isinstance(values, list) or not _valid_names([v.name for v in values]):
            raise ValueError(f"duplicate or invalid {field} names")
    for rf in arch.register_files:
        if (
            type(rf.reg_size.lanes_base) is not int
            or not 1 <= rf.reg_size.lanes_base <= 4096
            or not 1 <= len(rf.regs) <= 64
            or not _valid_names([r.name for r in rf.regs])
            or rf.reg_size.lanes_mult not in (None, "VQ", "VQVQ")
        ):
            raise ValueError(f"invalid register file shape: {rf.name}")
    _check_aliases(arch)
    for ins in arch.instructions:
        if (
            not _valid_names(ins.operand_names)
            or not isinstance(ins.operand_sizes, list)
            or len(ins.operand_names) != len(ins.operand_sizes)
            or any(
                type(width) is not int or not 1 <= width <= 32
                for width in ins.operand_sizes
            )
        ):
            raise ValueError(f"invalid operand names or widths: {ins.name}")
        e = ins.encoding
        if (
            e.encoded_size != 32
            or type(e.const_mask) is not int
            or type(e.const_encoding_part) is not int
            or not 0 <= e.const_mask < 1 << 32
            or e.const_encoding_part < 0
            or e.const_encoding_part & ~e.const_mask
        ):
            raise ValueError(f"invalid encoding: {ins.name}")
    return arch


def _check_fragment_statement_count(data: dict) -> None:
    sequences = [one["semantic"] for one in data["instructions"]]
    sequences.extend(one["seq"] for one in data.get("snippets", []))
    count = 0
    for sequence in sequences:
        for segment in re.finditer(r"[^;]+", sequence):
            if segment[0].strip():
                count += 1
                if count > MAX_FRAGMENT_STATEMENTS:
                    raise ValueError("fragment has too many native statements")


def parse_fragment(
    text: str,
) -> tuple[list[Instruction], list[Snippet], list[Operation]]:
    data = _yaml_data(text)
    check_fragment_structure(data)
    _check_fragment_statement_count(data)
    parts = []
    for key, cls in (
        ("instructions", Instruction),
        ("snippets", Snippet),
        ("operations", Operation),
    ):
        values = data.get(key, [])
        if key == "operations":
            # Keep the declared widths until semantic validation can report mismatches.
            parsed = [Operation(**one) for one in values]
        else:
            parsed = []
            for index, one in enumerate(values):
                try:
                    parsed.append(from_serializable(cls, one))
                except (
                    AssertionError,
                    AttributeError,
                    IndexError,
                    KeyError,
                    TypeError,
                    ValueError,
                ) as exc:
                    field = "semantic" if key == "instructions" else "seq"
                    raise NativeSchemaError(
                        f"fragment.{key}[{index}].{field}",
                        f"Invalid native statements: {exc or type(exc).__name__}",
                    ) from exc
        if not _valid_names([one.name for one in parsed]):
            raise NativeSchemaError(
                f"fragment.{key}", "Names must be nonempty and distinct"
            )
        parts.append(parsed)
    if not _valid_names(parts[0][0].operand_names):
        raise NativeSchemaError(
            "fragment.instructions[0].operand_names",
            "Operand names must be nonempty and distinct",
        )
    return parts[0], parts[1], parts[2]


def _same(a: Any, b: Any) -> bool:
    return to_serializable(a) == to_serializable(b)


def _signature(
    seq: StatementSeq,
    inputs: list[int],
    outputs: list[int],
    arch: Arch,
    location: str,
    *,
    allow_enc_base: bool = False,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if not isinstance(seq, StatementSeq) or not isinstance(seq.stmts, list):
        return [issue("malformed", location, "expected native statement sequence")]
    opmap = {o.name: o for o in arch.operations}
    rfmap = {r.name: r for r in arch.register_files}
    envmap = {e.name: (e.inputs, e.outputs) for e in arch.environment_functions}
    envmap.update(pc_read=([], [64]), pc_write=([64], []))
    vals: dict[str, int] = {}
    written = False
    seen_outputs: set[int] = set()
    for n, st in enumerate(seq.stmts):
        where = f"{location}.statement[{n}]"
        try:
            if st.shape.lanes_base != 1 or st.shape.lanes_mult is not None:
                errors.append(
                    issue(
                        "unsupported_shape",
                        where,
                        "only scalar statements are supported",
                    )
                )
                continue
            if any(type(w) is not int or w < 1 or w > 128 for w in st.outputs_types):
                errors.append(issue("width", where, "output width must be 1..128"))
                continue
            if len(st.outputs) != len(st.outputs_types) or len(set(st.outputs)) != len(
                st.outputs
            ):
                errors.append(issue("operand", where, "output names and widths differ"))
                continue
            if any(name not in vals for name in st.inputs):
                errors.append(
                    issue("reference", where, "input references undefined value")
                )
                continue
            widths = [vals[name] for name in st.inputs]
            k = st.kind
            if k == "input":
                ix = int(st.specifier)
                expected = [inputs[ix]] if 0 <= ix < len(inputs) else None
                actual = st.outputs_types
            elif k == "output":
                ix = int(st.specifier)
                expected = [outputs[ix]] if 0 <= ix < len(outputs) else None
                actual = widths
                if ix in seen_outputs:
                    errors.append(issue("operand", where, "duplicate helper output"))
                seen_outputs.add(ix)
            elif k == "const":
                value = int(st.specifier)
                expected = (
                    st.outputs_types
                    if len(st.outputs_types) == 1
                    and 0 <= value < 1 << st.outputs_types[0]
                    else None
                )
                actual = st.outputs_types
            elif k == "dyn_const":
                expected = (
                    st.outputs_types
                    if allow_enc_base and st.specifier == "enc_base"
                    else None
                )
                actual = st.outputs_types
            elif k == "op":
                op = opmap.get(st.specifier)
                if op is None:
                    errors.append(
                        issue("reference", where, f"missing operation {st.specifier}")
                    )
                    continue
                expected, actual = op.inputs, widths
                if st.outputs_types != op.outputs:
                    errors.append(
                        issue("width", where, "operation output width differs")
                    )
            elif k in ("env", "cond_env"):
                signature = envmap.get(st.specifier)
                if signature is None:
                    errors.append(
                        issue(
                            "reference",
                            where,
                            f"missing environment function {st.specifier}",
                        )
                    )
                    continue
                args, results = signature
                expected = ([1] + args + results) if k == "cond_env" else args
                actual = widths
                if st.outputs_types != results:
                    errors.append(
                        issue("width", where, "environment output width differs")
                    )
            elif k == "fop":
                op = next(
                    (op for op in arch.float_operations if op.name == st.specifier),
                    None,
                )
                if op is None:
                    errors.append(
                        issue(
                            "reference",
                            where,
                            f"missing floating-point operation {st.specifier}",
                        )
                    )
                    continue
                expected, actual = op.inputs, widths
                if st.outputs_types != op.outputs:
                    errors.append(
                        issue("width", where, "floating-point output width differs")
                    )
            elif k in ("read", "write"):
                rf = rfmap.get(st.specifier)
                if rf is None:
                    errors.append(
                        issue(
                            "reference", where, f"missing register file {st.specifier}"
                        )
                    )
                    continue
                if rf.reg_size.lanes_mult is not None or rf.reg_size.lanes_base > 128:
                    errors.append(
                        issue(
                            "unsupported_effect",
                            where,
                            "scalable register file is unsupported",
                        )
                    )
                    continue
                reg_width = rf.reg_size.lanes_base
                index_width = max(1, (len(rf.regs) - 1).bit_length())
                if k == "read":
                    expected, actual = [index_width], widths
                    if st.outputs_types != [reg_width]:
                        errors.append(
                            issue("width", where, "register read width differs")
                        )
                    if written:
                        errors.append(
                            issue("operand", where, "reads must precede writes")
                        )
                else:
                    written = True
                    expected, actual = [index_width, reg_width], widths
            else:
                errors.append(
                    issue("unsupported_effect", where, f"unsupported statement {k}")
                )
                continue
            if k in ("input", "const", "dyn_const") and st.inputs:
                errors.append(issue("operand", where, f"{k} does not accept inputs"))
            if k in ("output", "write") and st.outputs:
                errors.append(issue("operand", where, f"{k} does not produce values"))
            if k == "dyn_const" and st.outputs_types != [32]:
                errors.append(issue("width", where, "enc_base must be 32 bits"))
            if expected is None or list(expected) != list(actual):
                errors.append(issue("width", where, "input count or width differs"))
            for name, width in zip(st.outputs, st.outputs_types):
                if name in vals:
                    errors.append(issue("operand", where, f"duplicate value {name}"))
                vals[name] = width
        except (AttributeError, IndexError, TypeError, ValueError) as exc:
            errors.append(issue("malformed", where, str(exc)))
    if seen_outputs != set(range(len(outputs))):
        errors.append(issue("operand", location, "missing or duplicate helper output"))
    return errors


def _encoding_effects(
    roots: list[str],
    graph: dict[str, set[str]],
    snippets: dict[str, Snippet],
    location: str,
) -> list[dict[str, str]]:
    pending = [f"snippet.{name}" for name in reversed(roots)]
    seen = set()
    errors = []
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        pending.extend(sorted(graph.get(node, ()), reverse=True))
        kind, name = node.split(".", 1)
        if kind == "snippet" and (sn := snippets.get(name)) is not None:
            for i, st in enumerate(sn.seq.stmts):
                if st.kind in ("read", "write", "env", "cond_env", "fop"):
                    errors.append(
                        issue(
                            "unsupported_effect",
                            f"{location}.{node}.statement[{i}]",
                            f"encoding helper cannot use {st.kind}",
                        )
                    )
    return errors


def validate_fragment(
    arch: Arch,
    parts: tuple[list[Instruction], list[Snippet], list[Operation]],
    reservation: Reservation,
    peers: list[Reservation] | None = None,
    instruction_name: str | None = None,
    *,
    encoding_evidence: dict | None = None,
    combined: Arch | None = None,
) -> list[dict[str, str]]:
    instructions, snippets, operations = parts
    errors: list[dict[str, str]] = []
    if (
        len(instructions) != 1
        or instruction_name
        and instructions[0].name != instruction_name
    ):
        errors.append(
            issue(
                "instruction",
                "instructions",
                "fragment must define its assigned single instruction",
            )
        )
    base_ins = {i.name: i for i in arch.instructions}
    base_sn = {s.name: s for s in arch.snippets}
    base_op = {o.name: o for o in arch.operations}
    for ins in instructions:
        if ins.name in base_ins:
            errors.append(
                issue(
                    "duplicate",
                    f"instruction.{ins.name}",
                    "cannot replace an existing instruction",
                )
            )
        e = ins.encoding
        if (e.encoded_size, e.const_mask, e.const_encoding_part) != (
            reservation.width,
            reservation.mask,
            reservation.value,
        ):
            errors.append(
                issue(
                    "reservation",
                    f"instruction.{ins.name}.encoding",
                    "encoding does not equal assigned reservation",
                )
            )
        if not _valid_names(ins.operand_names) or len(ins.operand_names) != len(
            ins.operand_sizes
        ):
            errors.append(
                issue(
                    "operand",
                    f"instruction.{ins.name}",
                    "operand names and widths differ or repeat",
                )
            )
        if any(type(w) is not int or w < 1 or w > 32 for w in ins.operand_sizes):
            errors.append(
                issue(
                    "width", f"instruction.{ins.name}", "operand widths must be 1..32"
                )
            )
            continue
        layout = []
        for name, width in zip(e.decode, ins.operand_sizes):
            match = re.fullmatch(r"decode_field_(\d+)_(\d+)", name)
            if match is None or int(match.group(2)) != width:
                errors.append(
                    issue(
                        "encoding_layout",
                        f"instruction.{ins.name}.encoding",
                        "decode must use matching native field snippets",
                    )
                )
                break
            layout.append((int(match.group(1)), width))
        if len(layout) == len(ins.operand_sizes):
            fields_mask = 0
            for offset, width in layout:
                if offset + width > 32:
                    errors.append(
                        issue(
                            "encoding_layout",
                            f"instruction.{ins.name}.encoding",
                            "field exceeds word width",
                        )
                    )
                    continue
                bits = ((1 << width) - 1) << offset
                if fields_mask & bits:
                    errors.append(
                        issue(
                            "encoding_layout",
                            f"instruction.{ins.name}.encoding",
                            "fields overlap or exceed word width",
                        )
                    )
                fields_mask |= bits
            expected_encode = "encode_" + "_".join(
                f"{offset}w{width}" for offset, width in layout
            )
            if (bool(layout) and e.encode != expected_encode) or fields_mask != (
                (1 << 32) - 1
            ) & ~reservation.mask:
                errors.append(
                    issue(
                        "encoding_layout",
                        f"instruction.{ins.name}.encoding",
                        "encoder layout or variable bits disagree with reservation",
                    )
                )
        for old in arch.instructions:
            oe = old.encoding
            if overlaps(
                reservation,
                Reservation(oe.encoded_size, oe.const_mask, oe.const_encoding_part),
            ):
                errors.append(
                    issue(
                        "encoding_collision",
                        f"instruction.{ins.name}",
                        f"overlaps base instruction {old.name}",
                    )
                )
                break
    for i, peer in enumerate(peers or []):
        if overlaps(reservation, peer):
            errors.append(
                issue(
                    "encoding_collision",
                    "reservation",
                    f"overlaps peer reservation {i}",
                )
            )
    for sn in snippets:
        if sn.name in base_sn and not _same(sn, base_sn[sn.name]):
            errors.append(
                issue(
                    "helper_conflict",
                    f"snippet.{sn.name}",
                    "conflicts with base helper",
                )
            )
    for op in operations:
        if op.name in base_op and not _same(op, base_op[op.name]):
            errors.append(
                issue(
                    "helper_conflict",
                    f"operation.{op.name}",
                    "conflicts with base helper",
                )
            )
    if combined is None:
        combined = combined_arch(arch, parts)
    snmap = {s.name: s for s in combined.snippets}
    opmap = {o.name: o for o in combined.operations}
    # Follow helpers through the complete base as well as the submitted text.
    pending = [f"snippet.{sn.name}" for sn in snippets]
    pending.extend(f"operation.{op.name}" for op in operations)
    for ins in instructions:
        enc = ins.encoding
        pending.extend(
            f"snippet.{name}"
            for name in [
                enc.encode,
                enc.constraint_decode,
                enc.constraint_encode,
                *enc.decode,
            ]
            if name
        )
        pending.extend(
            f"operation.{st.specifier}" for st in ins.semantic.stmts if st.kind == "op"
        )
    graph: dict[str, set[str]] = {}
    reachable_ops = {}
    while pending:
        node = pending.pop()
        if node in graph:
            continue
        kind, name = node.split(".", 1)
        children = graph[node] = set()
        if kind == "operation" and (op := opmap.get(name)) is not None:
            reachable_ops[node] = op
            if op.semantic_func:
                children.add(f"snippet.{op.semantic_func}")
        if kind == "snippet" and (sn := snmap.get(name)) is not None:
            children.update(
                f"operation.{st.specifier}" for st in sn.seq.stmts if st.kind == "op"
            )
        pending.extend(children)

    for where, op in sorted(reachable_ops.items()):
        sources = [
            op.semantic_base,
            op.semantic_func,
            op.semantic_func_128,
            op.semantic_table,
        ]
        if sum(bool(x) for x in sources) != 1 or op.semantic_func_128:
            errors.append(
                issue(
                    "unsupported_operation",
                    where,
                    "operation must use one supported base or scalar helper",
                )
            )
        elif op.semantic_base and op.semantic_base not in SUPPORTED_OPS:
            errors.append(
                issue(
                    "unsupported_operation",
                    where,
                    f"unsupported base {op.semantic_base}",
                )
            )
        elif op.semantic_table:
            table = next(
                (t for t in combined.tables_int if t.name == op.semantic_table), None
            )
            if table is None:
                errors.append(
                    issue("reference", where, f"missing table {op.semantic_table}")
                )
            elif len(op.inputs) != 1 or len(op.outputs) != 1:
                errors.append(
                    issue("width", where, "integer table requires one input and output")
                )
            elif any(
                type(value) is not int
                or value < 0
                or value.bit_length() > op.outputs[0]
                for value in table.values
            ):
                errors.append(
                    issue(
                        "width",
                        where,
                        "integer table values must be unsigned integers fitting the output width",
                    )
                )
        elif op.semantic_base:
            try:
                canonical = from_operation(op)
                if canonical.inputs != op.inputs or canonical.outputs != op.outputs:
                    errors.append(
                        issue("width", where, "standard operation signature differs")
                    )
            except (
                AssertionError,
                IndexError,
                TypeError,
                ValueError,
                TypeCheckError,
            ) as exc:
                errors.append(issue("width", where, str(exc)))
        elif op.semantic_func and op.semantic_func not in snmap:
            errors.append(
                issue("reference", where, f"missing snippet {op.semantic_func}")
            )
        if op.semantic_func:
            sn = snmap.get(op.semantic_func)
            if sn is not None:
                errors.extend(
                    _signature(
                        sn.seq,
                        op.inputs,
                        op.outputs,
                        combined,
                        f"snippet.{op.semantic_func}",
                    )
                )
        if any(type(w) is not int or not 1 <= w <= 128 for w in op.inputs + op.outputs):
            errors.append(issue("width", where, "operation widths must be 1..128"))
    try:
        TopologicalSorter(
            {node: sorted(graph[node]) for node in sorted(graph)}
        ).prepare()
    except CycleError as exc:
        errors.append(issue("helper_cycle", exc.args[1][0], "helper dependency cycle"))
    for ins in instructions:
        where = f"instruction.{ins.name}"
        if all(isinstance(w, int) and 0 < w <= 32 for w in ins.operand_sizes):
            errors.extend(
                _signature(
                    ins.semantic,
                    ins.operand_sizes,
                    [],
                    combined,
                    where,
                )
            )
        enc = ins.encoding
        if len(enc.decode) != len(ins.operand_sizes):
            errors.append(
                issue(
                    "operand", f"{where}.encoding", "decode fields and operands differ"
                )
            )
        refs = [(enc.encode, ins.operand_sizes, [32], True)]
        refs += [
            (name, [32], [width], False)
            for name, width in zip(enc.decode, ins.operand_sizes)
        ]
        if enc.constraint_encode:
            refs.append((enc.constraint_encode, ins.operand_sizes, [1], False))
        if enc.constraint_decode:
            refs.append((enc.constraint_decode, [32], [1], False))
        errors.extend(
            _encoding_effects(
                [name for name, *_ in refs], graph, snmap, f"{where}.encoding"
            )
        )
        for name, input_widths, output_widths, dyn in refs:
            sn = snmap.get(name)
            if sn is None:
                errors.append(
                    issue("reference", f"{where}.encoding", f"missing snippet {name}")
                )
            else:
                errors.extend(
                    _signature(
                        sn.seq,
                        input_widths,
                        output_widths,
                        combined,
                        f"{where}.encoding.snippet.{name}",
                        allow_enc_base=dyn,
                    )
                )
    if errors:
        return errors
    # Exercise the native encoder and decoder at field boundaries. A failed
    # constraint must not produce an accepted word.
    try:
        machine = Machine(combined, max_statements=100000)
        for ins in instructions:
            offsets = [int(name.split("_")[2]) for name in ins.encoding.decode]
            samples = [
                [0] * len(ins.operand_sizes),
                [(1 << w) - 1 for w in ins.operand_sizes],
            ]
            for j, width in enumerate(ins.operand_sizes):
                for value in (1, (1 << width) - 1):
                    fields = [0] * len(ins.operand_sizes)
                    fields[j] = value
                    samples.append(fields)
            accepted = 0
            checked = 0
            for fields in samples:
                checked += 1
                valid = machine.valid_operands(ins, fields)
                word = machine.encode(ins, fields)
                if valid:
                    accepted += 1
                    expected_word = reservation.value
                    for value, offset in zip(fields, offsets):
                        expected_word |= value << offset
                    if (
                        word != expected_word
                        or not machine.valid_word(ins, word)
                        or machine.decode_operands(ins, word) != fields
                    ):
                        errors.append(
                            issue(
                                "encoding_roundtrip",
                                f"instruction.{ins.name}",
                                "encoder/decoder disagrees with the declared bit layout",
                            )
                        )
                        break
                elif (
                    machine.valid_word(ins, word)
                    and machine.decode_operands(ins, word) == fields
                ):
                    errors.append(
                        issue(
                            "encoding_constraint",
                            f"instruction.{ins.name}",
                            "rejected operands decode as accepted word",
                        )
                    )
                    break
            if encoding_evidence is not None:
                encoding_evidence["samples"] = checked
                encoding_evidence["accepted_samples"] = accepted
                if accepted == 0:
                    encoding_evidence["status"] = "inconclusive"
                    encoding_evidence["diagnostics"] = [
                        issue(
                            "encoding_inconclusive",
                            f"instruction.{ins.name}",
                            "No sampled operand satisfies the constraint; boundary sampling cannot establish an empty valid domain. Test an interior value with adl_encode.",
                        )
                    ]
    except (
        AssertionError,
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        NotImplementedError,
    ) as exc:
        errors.append(issue("encoding", "instruction", str(exc)))
    return errors


def combined_arch(arch: Arch, parts) -> Arch:
    instructions, snippets, operations = parts
    snames = {s.name for s in arch.snippets}
    onames = {o.name for o in arch.operations}
    return Arch(
        arch.name,
        arch.attributes,
        arch.register_files,
        arch.system_registers,
        arch.environment_functions,
        arch.tables_int,
        arch.operations + [o for o in operations if o.name not in onames],
        arch.snippets + [s for s in snippets if s.name not in snames],
        arch.instructions + instructions,
        arch.float_operations,
    )


def validation_report(
    arch: Arch,
    parts,
    reservation: Reservation,
    peers=None,
    instruction_name=None,
    *,
    combined: Arch | None = None,
) -> dict:
    evidence = {
        "status": "passed",
        "diagnostics": [],
        "samples": 0,
        "accepted_samples": 0,
    }
    if combined is None:
        combined = combined_arch(arch, parts)
    diagnostics = validate_fragment(
        arch,
        parts,
        reservation,
        peers,
        instruction_name,
        encoding_evidence=evidence,
        combined=combined,
    )
    encoding_codes = {
        "reservation",
        "encoding_layout",
        "encoding_collision",
        "encoding",
        "encoding_roundtrip",
        "encoding_constraint",
    }
    encoding = [
        d
        for d in diagnostics
        if d["code"] in encoding_codes or ".encoding" in d["location"]
    ]
    model = [d for d in diagnostics if d not in encoding]
    if encoding:
        evidence.update(status="failed", diagnostics=encoding)
    elif model:
        evidence.update(status="not_checked")
    execution = [d for ins in parts[0] for d in execution_diagnostics(combined, ins)]
    return {
        "diagnostics": diagnostics,
        "model_validity": {
            "status": "failed" if model else "passed",
            "diagnostics": model,
        },
        "encoding_checks": evidence,
        "execution_support": {"supported": not execution, "diagnostics": execution},
    }


def compose_text(arch: Arch, parts=()) -> str:
    """Serialize a composed architecture, optionally adding ordered fragment parts."""
    for fragment in parts:
        arch = combined_arch(arch, fragment)
    data = to_serializable(arch)
    if not data.get("float_operations"):
        data.pop("float_operations", None)
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    out = StringIO()
    yaml.dump(data, out)
    return out.getvalue()
