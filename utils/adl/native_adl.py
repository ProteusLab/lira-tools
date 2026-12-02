"""Parse native LIRA architecture and extension YAML."""

from __future__ import annotations

import re
from typing import Any

from lira.arch import Arch, Instruction, Operation, Snippet
from lira.arch_ser_yaml import from_serializable
from lira.ir_ops import TypeCheckError
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .native_schema import (
    NativeSchemaError,
    check_arch_structure,
    check_fragment_structure,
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
