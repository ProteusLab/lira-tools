"""Bounded evaluation of scalar, state-free native helpers."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from lira.ir_ops import TypeCheckError, from_operation

from interpreter import Machine

from .exploration import ArchitectureIndex, ExplorationError, Ref
from .native_adl import MAX_FRAGMENT_STATEMENTS, SUPPORTED_OPS, _signature

MAX_VALUES = 128
MAX_STATEMENTS = 100000
MAX_HELPER_DEPTH = 64


def _widths(inputs: list[int], outputs: list[int], location: str) -> None:
    if (
        len(inputs) > MAX_VALUES
        or len(outputs) > MAX_VALUES
        or any(type(w) is not int or not 1 <= w <= 128 for w in inputs + outputs)
    ):
        raise ExplorationError(
            "unsupported_signature",
            location,
            "evaluation supports at most 128 scalar inputs/outputs of 1..128 bits",
            unsupported=True,
        )


def helper_signature(
    index: ArchitectureIndex, target: Ref, arity: int
) -> tuple[list[int], list[int]]:
    if target[0] not in ("operation", "snippet"):
        raise ExplorationError(
            "argument",
            "target.kind",
            "evaluation target must be an operation or snippet",
        )
    signatures = {
        (tuple(sig["inputs"]), tuple(sig["outputs"]))
        for sig in index.signatures(target)
        if len(sig["inputs"]) == arity
    }
    if len(signatures) != 1:
        message = (
            "inputs do not match a known helper signature"
            if not signatures
            else "helper has ambiguous caller signatures; evaluate its owning operation instead"
        )
        raise ExplorationError("signature", "inputs", message)
    inputs, outputs = next(iter(signatures))
    return list(inputs), list(outputs)


def evaluate_helper(
    index: ArchitectureIndex,
    target: Ref,
    inputs: list[int],
    enc_base: int | None = None,
) -> dict[str, Any]:
    """Preflight the full helper closure before creating an isolated machine.

    Even unused or conditional effects are rejected. Only arithmetic, scalar
    snippets, and integer tables are admitted; no state or environment is bound.
    """
    input_widths, output_widths = helper_signature(index, target, len(inputs))
    _widths(input_widths, output_widths, "target")
    for n, (value, width) in enumerate(zip(inputs, input_widths)):
        if type(value) is not int or not 0 <= value < 1 << width:
            raise ExplorationError(
                "value", f"inputs[{n}]", f"value must fit {width} unsigned bits"
            )
    if enc_base is not None and (
        type(enc_base) is not int or not 0 <= enc_base < 1 << 32
    ):
        raise ExplorationError(
            "value", "enc_base", "enc_base must fit 32 unsigned bits"
        )
    scalar_arch = replace(
        index.arch, register_files=[], environment_functions=[], instructions=[]
    )
    active: set[Ref] = set()
    checked: dict[tuple[Ref, tuple[int, ...], tuple[int, ...]], int] = {}

    def check(
        ref: Ref, expected_in: list[int], expected_out: list[int], depth: int
    ) -> int:
        location = f"{ref[0]}.{ref[1]}"
        _widths(expected_in, expected_out, location)
        key = (ref, tuple(expected_in), tuple(expected_out))
        if ref in active:
            raise ExplorationError("helper_cycle", location, "helper dependency cycle")
        # A shared body can be reached with less remaining depth on another path.
        if depth + checked.get(key, 0) > MAX_HELPER_DEPTH:
            raise ExplorationError(
                "helper_depth",
                location,
                f"helper call depth exceeds {MAX_HELPER_DEPTH}",
            )
        if key in checked:
            return checked[key]
        entity = index.get(ref, location)
        active.add(ref)
        nested_depth = 0
        if ref[0] == "operation":
            sources = [
                entity.semantic_base,
                entity.semantic_func,
                entity.semantic_func_128,
                entity.semantic_table,
            ]
            if sum(bool(source) for source in sources) != 1 or entity.semantic_func_128:
                raise ExplorationError(
                    "unsupported_operation",
                    location,
                    "operation requires one scalar base, snippet, or integer-table implementation",
                    unsupported=True,
                )
            if entity.semantic_base:
                if entity.semantic_base not in SUPPORTED_OPS:
                    raise ExplorationError(
                        "unsupported_operation",
                        location,
                        f"unsupported base {entity.semantic_base}",
                        unsupported=True,
                    )
                try:
                    canonical = from_operation(entity)
                    if (
                        canonical.inputs != expected_in
                        or canonical.outputs != expected_out
                    ):
                        raise ValueError("standard operation signature differs")
                except (
                    AssertionError,
                    IndexError,
                    TypeError,
                    ValueError,
                    TypeCheckError,
                ) as exc:
                    raise ExplorationError("signature", location, str(exc)) from exc
            elif entity.semantic_func:
                nested_depth = 1 + check(
                    ("snippet", entity.semantic_func),
                    entity.inputs,
                    entity.outputs,
                    depth + 1,
                )
            else:
                table = index.get(("table", entity.semantic_table), location)
                if (
                    len(expected_in) != 1
                    or len(expected_out) != 1
                    or any(
                        type(value) is not int or not 0 <= value < 1 << expected_out[0]
                        for value in table.values
                    )
                ):
                    raise ExplorationError(
                        "signature",
                        location,
                        "integer table requires one input/output and values fitting the output width",
                    )
        else:
            seq = entity.seq
            if len(seq.stmts) > MAX_FRAGMENT_STATEMENTS:
                raise ExplorationError(
                    "statement_limit", location, "helper has more than 4096 statements"
                )
            for n, st in enumerate(seq.stmts):
                where = f"{location}.seq.statement[{n}]"
                if st.shape.lanes_base != 1 or st.shape.lanes_mult is not None:
                    raise ExplorationError(
                        "unsupported_shape",
                        where,
                        "helper evaluation is scalar",
                        unsupported=True,
                    )
                if st.kind not in ("input", "output", "const", "dyn_const", "op"):
                    raise ExplorationError(
                        "unsupported_effect",
                        where,
                        f"state-free evaluation cannot use {st.kind}",
                        unsupported=True,
                    )
                if st.kind == "dyn_const":
                    if st.specifier != "enc_base":
                        raise ExplorationError(
                            "unsupported_constant",
                            where,
                            f"unavailable dynamic constant {st.specifier}",
                            unsupported=True,
                        )
                    if enc_base is None:
                        raise ExplorationError(
                            "constant",
                            "enc_base",
                            "provide enc_base to evaluate this encoding helper",
                        )
                    if (
                        len(st.outputs_types) != 1
                        or not 1 <= st.outputs_types[0] <= 128
                        or enc_base >= 1 << st.outputs_types[0]
                    ):
                        raise ExplorationError(
                            "value",
                            "enc_base",
                            "enc_base does not fit its native declaration",
                        )
                if st.kind == "op":
                    op_ref = ("operation", st.specifier)
                    operation = index.get(op_ref, where)
                    nested_depth = max(
                        nested_depth,
                        check(op_ref, operation.inputs, operation.outputs, depth),
                    )
            diagnostics = _signature(
                seq,
                expected_in,
                expected_out,
                scalar_arch,
                location + ".seq",
                allow_enc_base=True,
            )
            if diagnostics:
                raise ExplorationError(
                    "signature",
                    location,
                    "invalid helper body",
                    diagnostics=diagnostics,
                )
        active.remove(ref)
        checked[key] = nested_depth
        return nested_depth

    check(target, input_widths, output_widths, 0)
    machine = Machine(scalar_arch, max_statements=MAX_STATEMENTS)
    if enc_base is not None:
        machine.dyn["enc_base"] = enc_base
    try:
        entity = index.get(target)
        outputs = (
            machine.run_op(entity, inputs)
            if target[0] == "operation"
            else machine.run_scalar(entity.seq, inputs)
        )
        if len(outputs) != len(output_widths) or any(
            type(value) is not int or not 0 <= value < 1 << width
            for value, width in zip(outputs, output_widths)
        ):
            raise ValueError("helper outputs disagree with its signature")
    except (
        AssertionError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        NotImplementedError,
    ) as exc:
        raise ExplorationError("evaluation", "target", str(exc)) from exc
    return {
        "target": {"kind": target[0], "name": target[1]},
        "inputs": [hex(value) for value in inputs],
        "outputs": [hex(value) for value in outputs],
        "signature": {"inputs": input_widths, "outputs": output_widths},
        "statements_executed": MAX_STATEMENTS - machine.remaining_statements,
    }
