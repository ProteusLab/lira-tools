"""Read-only definition, reference, and call-site queries over native LIRA."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from io import StringIO
from typing import Any

from lira.arch import Arch
from lira.arch_ser_yaml import to_serializable
from lira.ir import StatementSeq
from ruamel.yaml import YAML

from . import documentation
from .native_adl import KINDS

CALL_KINDS = {
    "op": "operation",
    "fold": "operation",
    "scan": "operation",
    "fop": "float_operation",
    "env": "environment",
    "cond_env": "environment",
}
STATEMENT_REFERENCES = {
    **CALL_KINDS,
    "read": "register_file",
    "write": "register_file",
    "alias": "snippet",
}
Ref = tuple[str, str]
MAX_PAGE = 200
QUERY_FIELDS = frozenset(
    {
        "attributes",
        "signatures",
        "signature_diagnostics",
        "definition",
        "operands",
        "encoding",
        "registers",
        "execution",
        "documentation",
    }
)


class ExplorationError(ValueError):
    def __init__(
        self,
        code: str,
        location: str,
        message: str,
        *,
        unsupported: bool = False,
        diagnostics: list[dict[str, str]] | None = None,
    ):
        super().__init__(message)
        self.unsupported = unsupported
        self.diagnostics = diagnostics or [
            {"code": code, "location": location, "message": message}
        ]


def reference(raw: Any, location: str = "target") -> Ref:
    if (
        not isinstance(raw, dict)
        or set(raw) != {"kind", "name"}
        or not isinstance(raw.get("kind"), str)
        or raw["kind"] not in KINDS
        or not isinstance(raw.get("name"), str)
        or not raw["name"]
    ):
        raise ExplorationError(
            "argument",
            location,
            "expected {kind: a discoverable entity kind, name: a nonempty string}",
        )
    return raw["kind"], raw["name"]


def ref_wire(ref: Ref) -> dict[str, str]:
    return {"kind": ref[0], "name": ref[1]}


def page(items: list[Any], offset: int, limit: int) -> dict[str, Any]:
    if type(offset) is not int or offset < 0:
        raise ExplorationError("argument", "offset", "offset must be nonnegative")
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ExplorationError("argument", "limit", f"limit must be 1..{MAX_PAGE}")
    return {
        "items": items[offset : offset + limit],
        "total": len(items),
        "offset": offset,
        "next_offset": offset + limit if offset + limit < len(items) else None,
    }


def infer_signature(seq: StatementSeq, location: str) -> tuple[list[int], list[int]]:
    """Infer positional ports without inventing widths for unused input slots."""
    inputs: dict[int, int] = {}
    outputs: dict[int, int] = {}
    values: dict[str, int] = {}
    try:
        for st in seq.stmts:
            if st.kind == "input":
                ix = int(st.specifier)
                if ix < 0 or len(st.outputs_types) != 1:
                    raise ValueError("invalid input declaration")
                width = st.outputs_types[0]
                if ix in inputs and inputs[ix] != width:
                    raise ValueError("conflicting input widths")
                inputs[ix] = width
            if st.kind == "output":
                ix = int(st.specifier)
                if ix < 0 or ix in outputs or len(st.inputs) != 1:
                    raise ValueError("invalid or duplicate output declaration")
                outputs[ix] = values[st.inputs[0]]
            values.update(zip(st.outputs, st.outputs_types))
        if set(inputs) != set(range(len(inputs))) or set(outputs) != set(
            range(len(outputs))
        ):
            raise ValueError("port indices have gaps; use a declared caller signature")
        return [inputs[i] for i in range(len(inputs))], [
            outputs[i] for i in range(len(outputs))
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ExplorationError(
            "signature", location, f"cannot infer helper signature: {exc}"
        ) from exc


@dataclass(frozen=True)
class Edge:
    source: Ref
    target: Ref
    location: str
    relation: str

    def wire(self) -> dict[str, Any]:
        return {
            "source": ref_wire(self.source),
            "target": ref_wire(self.target),
            "location": self.location,
            "relation": self.relation,
        }


class ArchitectureIndex:
    """Index each immutable artifact once; queries never execute native code."""

    def __init__(self, arch: Arch):
        self.arch = arch
        self.entities = {
            (kind, item.name): item
            for kind, field in KINDS.items()
            for item in getattr(arch, field)
        }
        self.outgoing: dict[Ref, list[Edge]] = defaultdict(list)
        self.incoming: dict[Ref, list[Edge]] = defaultdict(list)
        self.snippet_contexts: dict[Ref, list[dict[str, Any]]] = defaultdict(list)
        for ref, entity in self.entities.items():
            if ref[0] == "instruction":
                self._sequence(ref, entity.semantic, "semantic")
                enc = entity.encoding
                self._encoding(
                    ref, enc.encode, "encode", entity.operand_sizes, [enc.encoded_size]
                )
                self._encoding(
                    ref,
                    enc.constraint_encode,
                    "constraint_encode",
                    entity.operand_sizes,
                    [1],
                )
                self._encoding(
                    ref,
                    enc.constraint_decode,
                    "constraint_decode",
                    [enc.encoded_size],
                    [1],
                )
                for n, name in enumerate(enc.decode):
                    outputs = (
                        [entity.operand_sizes[n]]
                        if n < len(entity.operand_sizes)
                        else None
                    )
                    self._encoding(
                        ref, name, f"decode[{n}]", [enc.encoded_size], outputs
                    )
            elif ref[0] == "snippet":
                self._sequence(ref, entity.seq, "seq")
            elif ref[0] == "operation":
                for field in ("semantic_func", "semantic_func_128", "semantic_table"):
                    name = getattr(entity, field)
                    if name:
                        target = (
                            "table" if field == "semantic_table" else "snippet",
                            name,
                        )
                        self._edge(
                            ref, target, f"operation.{entity.name}.{field}", field
                        )
                        if field == "semantic_func":
                            self._context(
                                target,
                                entity.inputs,
                                entity.outputs,
                                f"operation.{entity.name}.{field}",
                            )
            elif ref[0] == "register_file":
                for attr in entity.attributes:
                    match = re.fullmatch(r"alias\.(\w+)@\d+\+\d+", attr)
                    if match:
                        self._edge(
                            ref,
                            ("register_file", match[1]),
                            f"register_file.{entity.name}.attributes",
                            "alias",
                        )
            elif ref[0] == "float_operation":
                for rf in arch.register_files:
                    for role in ("control", "status"):
                        if any(f"fpu.{role}" in reg.attributes for reg in rf.regs):
                            self._edge(
                                ref,
                                ("register_file", rf.name),
                                f"float_operation.{entity.name}.implicit_{role}",
                                f"implicit_{role}",
                            )

    def _edge(self, source: Ref, target: Ref, location: str, relation: str) -> None:
        edge = Edge(source, target, location, relation)
        self.outgoing[source].append(edge)
        self.incoming[target].append(edge)

    def _context(
        self, target: Ref, inputs: list[int], outputs: list[int], location: str
    ) -> None:
        self.snippet_contexts[target].append(
            {
                "inputs": list(inputs),
                "outputs": list(outputs),
                "source": "call_site",
                "location": location,
            }
        )

    def _encoding(
        self,
        ref: Ref,
        name: str,
        role: str,
        inputs: list[int],
        outputs: list[int] | None,
    ) -> None:
        if name:
            target = ("snippet", name)
            location = f"instruction.{ref[1]}.encoding.{role}"
            self._edge(ref, target, location, role)
            if outputs is not None:
                self._context(target, inputs, outputs, location)

    def _sequence(self, ref: Ref, seq: StatementSeq, field: str) -> None:
        for n, st in enumerate(seq.stmts):
            kind = STATEMENT_REFERENCES.get(st.kind)
            if kind:
                self._edge(
                    ref,
                    (kind, st.specifier),
                    f"{ref[0]}.{ref[1]}.{field}.statement[{n}]",
                    st.kind,
                )

    def get(self, ref: Ref, location: str = "target") -> Any:
        if ref not in self.entities:
            hint = "discover existing names with adl_query(kind=..., name_contains=...)"
            if ref[0] == "snippet" and ref[1].startswith(("encode_", "decode_field_")):
                hint = documentation.ENCODING_WORKFLOW
            raise ExplorationError(
                "reference",
                location,
                f"unknown {ref[0]} {ref[1]}. {hint}",
            )
        return self.entities[ref]

    def signatures(self, ref: Ref) -> list[dict[str, Any]]:
        entity = self.get(ref)
        if ref[0] == "instruction":
            return [
                {
                    "inputs": list(entity.operand_sizes),
                    "outputs": [],
                    "source": "declared",
                    "location": f"instruction.{ref[1]}.operand_sizes",
                }
            ]
        if ref[0] in ("operation", "float_operation", "environment"):
            return [
                {
                    "inputs": list(entity.inputs),
                    "outputs": list(entity.outputs),
                    "source": "declared",
                    "location": f"{ref[0]}.{ref[1]}",
                }
            ]
        if ref[0] == "snippet":
            contexts = self.snippet_contexts.get(ref, [])
            if contexts:
                signatures = {}
                for context in contexts:
                    key = (tuple(context["inputs"]), tuple(context["outputs"]))
                    if key not in signatures:
                        signatures[key] = {
                            **context,
                            "inputs": list(context["inputs"]),
                            "outputs": list(context["outputs"]),
                            "call_sites": 0,
                        }
                    signatures[key]["call_sites"] += 1
                return list(signatures.values())
            inputs, outputs = infer_signature(entity.seq, f"snippet.{ref[1]}.seq")
            return [
                {
                    "inputs": inputs,
                    "outputs": outputs,
                    "source": "body",
                    "location": f"snippet.{ref[1]}.seq",
                }
            ]
        return []

    def related(
        self, root: Ref, direction: str, transitive: bool
    ) -> list[dict[str, Any]]:
        if direction not in ("dependencies", "callers"):
            raise ExplorationError(
                "argument", "direction", "direction must be dependencies or callers"
            )
        graph = self.outgoing if direction == "dependencies" else self.incoming
        distances = {root: 0}
        via: dict[Ref, list[Edge]] = defaultdict(list)
        pending = deque([root])
        while pending:
            source = pending.popleft()
            if not transitive and source != root:
                continue
            for edge in graph.get(source, []):
                target = edge.target if direction == "dependencies" else edge.source
                if target == root:
                    continue
                via[target].append(edge)
                if target not in distances:
                    distances[target] = distances[source] + 1
                    pending.append(target)
        return [
            {
                **ref_wire(ref),
                "exists": ref in self.entities,
                "distance": distances[ref],
                "via": [edge.wire() for edge in via[ref]],
            }
            for ref in sorted(via)
        ]

    def query(
        self,
        kind: str,
        *,
        name: str | None = None,
        name_contains: str | None = None,
        attributes: list[str] | None = None,
        inputs: list[int] | None = None,
        outputs: list[int] | None = None,
        uses: Ref | None = None,
        transitive: bool = True,
        include_definition: bool = False,
        refs: list[Ref] | None = None,
        fields: list[str] | None = None,
        expand_dependencies: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        if not isinstance(kind, str) or kind not in KINDS:
            raise ExplorationError("argument", "kind", "unknown definition kind")
        for label, value in (("name", name), ("name_contains", name_contains)):
            if value is not None and (not isinstance(value, str) or not value):
                raise ExplorationError(
                    "argument", label, f"{label} must be a nonempty string"
                )
        if attributes is not None and (
            not isinstance(attributes, list)
            or any(not isinstance(a, str) or not a for a in attributes)
        ):
            raise ExplorationError(
                "argument",
                "attributes",
                "attributes must be a list of nonempty strings",
            )
        for label, widths in (("inputs", inputs), ("outputs", outputs)):
            if widths is not None and (
                not isinstance(widths, list)
                or any(type(w) is not int or w < 1 for w in widths)
            ):
                raise ExplorationError(
                    "argument", label, "signature widths must be positive integers"
                )
        for label, value in (
            ("transitive", transitive),
            ("include_definition", include_definition),
        ):
            if type(value) is not bool:
                raise ExplorationError("argument", label, f"{label} must be a boolean")
        if fields is not None and (
            not isinstance(fields, list)
            or any(not isinstance(f, str) or f not in QUERY_FIELDS for f in fields)
        ):
            raise ExplorationError(
                "argument",
                "fields",
                "Unknown selected field. "
                + documentation.QUERY_SEMANTICS
                + " Available fields: "
                + ", ".join(sorted(QUERY_FIELDS)),
            )
        if type(expand_dependencies) is not bool:
            raise ExplorationError(
                "argument",
                "expand_dependencies",
                "expand_dependencies must be a boolean",
            )
        selected_refs = None
        if refs is not None:
            if any(
                value is not None
                for value in (name, name_contains, attributes, inputs, outputs, uses)
            ):
                raise ExplorationError(
                    "argument",
                    "refs",
                    "use either batch refs or name/attribute/signature/uses filters",
                )
            if not 1 <= len(refs) <= MAX_PAGE:
                raise ExplorationError(
                    "argument", "refs", "refs must contain 1..200 exact references"
                )
            selected_refs = set(refs)
            for ref in refs:
                self.get(ref, "refs")
            if expand_dependencies:
                for ref in refs:
                    selected_refs.update(
                        (item["kind"], item["name"])
                        for item in self.related(ref, "dependencies", True)
                        if item["exists"]
                    )
        # Validate paging even when there are no matches.
        page([], offset, limit)
        users = (
            None
            if uses is None
            else {
                (item["kind"], item["name"])
                for item in self.related(uses, "callers", transitive)
            }
        )
        matches = []
        for ref in sorted(self.entities):
            entity = self.entities[ref]
            attrs = list(getattr(entity, "attributes", []))
            if selected_refs is not None:
                if ref not in selected_refs:
                    continue
            elif ref[0] != kind:
                continue
            if name is not None and ref[1] != name:
                continue
            if (
                name_contains is not None
                and name_contains.casefold() not in ref[1].casefold()
            ):
                continue
            if attributes and not set(attributes) <= set(attrs):
                continue
            if users is not None and ref not in users:
                continue
            diagnostics = []
            try:
                signatures = self.signatures(ref)
            except ExplorationError as exc:
                signatures = []
                diagnostics = exc.diagnostics
            if (inputs is not None or outputs is not None) and not any(
                (inputs is None or sig["inputs"] == inputs)
                and (outputs is None or sig["outputs"] == outputs)
                for sig in signatures
            ):
                continue
            matches.append(
                {
                    **ref_wire(ref),
                    "attributes": attrs,
                    "signatures": signatures,
                    "signature_diagnostics": diagnostics,
                }
            )
        if expand_dependencies and refs is None:
            roots = [(item["kind"], item["name"]) for item in matches]
            closure = set(roots)
            for root in roots:
                closure.update(
                    (item["kind"], item["name"])
                    for item in self.related(root, "dependencies", True)
                    if item["exists"]
                )
            # Reuse exact-reference retrieval; filters selected the roots only.
            if not closure:
                return page([], offset, limit)
            # Closure may exceed the input batch limit; paginate the sorted
            # closure before asking for its selected definitions.
            selected = page(sorted(closure), offset, limit)
            result = (
                self.query(
                    kind,
                    refs=selected["items"],
                    fields=fields,
                    include_definition=include_definition,
                    limit=MAX_PAGE,
                )
                if selected["items"]
                else {"items": []}
            )
            return {**selected, "items": result["items"]}
        result = page(matches, offset, limit)
        wanted = (
            set(fields)
            if fields is not None
            else {"attributes", "signatures", "signature_diagnostics"}
        )
        if include_definition:
            wanted.add("definition")
        for item in result["items"]:
            ref = (item["kind"], item["name"])
            entity = self.entities[ref]
            if "documentation" in wanted:
                item["documentation"] = documentation.entity_documentation(
                    ref[0], entity
                )
            if "definition" in wanted:
                yaml = YAML()
                yaml.default_flow_style = False
                text = StringIO()
                yaml.dump(to_serializable(entity), text)
                item["definition"] = text.getvalue()
            if ref[0] == "instruction":
                if "operands" in wanted:
                    interpretations = documentation.operand_interpretations(entity)
                    item["operands"] = [
                        {
                            "name": name,
                            "width": width,
                            "minimum": 0,
                            "maximum": (1 << width) - 1,
                            "interpretation": interpretations.get(name),
                        }
                        for name, width in zip(
                            entity.operand_names, entity.operand_sizes
                        )
                    ]
                if "encoding" in wanted:
                    item["encoding"] = to_serializable(entity.encoding)
                if "execution" in wanted:
                    from .native_adl import execution_diagnostics

                    diagnostics = execution_diagnostics(self.arch, entity)
                    item["execution"] = {
                        "supported": not diagnostics,
                        "diagnostics": diagnostics,
                    }
            if ref[0] == "register_file" and "registers" in wanted:
                item["registers"] = {
                    "width": entity.reg_size.lanes_base,
                    "scalable": entity.reg_size.lanes_mult is not None,
                    "names": [reg.name for reg in entity.regs],
                }
            for key in list(item):
                if key not in ("kind", "name") and key not in wanted:
                    del item[key]
        return result

    def explain_call(
        self, caller: Ref, callee: Ref, offset: int = 0, limit: int = 50
    ) -> dict[str, Any]:
        entity = self.get(caller, "caller")
        if caller[0] not in ("instruction", "snippet"):
            raise ExplorationError(
                "argument", "caller.kind", "caller must be an instruction or snippet"
            )
        if callee[0] not in ("operation", "float_operation", "environment"):
            raise ExplorationError(
                "argument",
                "callee.kind",
                "callee must be an operation, float_operation or environment",
            )
        seq = entity.semantic if caller[0] == "instruction" else entity.seq
        field = "semantic" if caller[0] == "instruction" else "seq"
        values: dict[str, dict[str, Any]] = {}
        calls = []
        for n, st in enumerate(seq.stmts):
            location = f"{caller[0]}.{caller[1]}.{field}.statement[{n}]"
            if (CALL_KINDS.get(st.kind), st.specifier) == callee:
                names = st.inputs
                condition = None
                if st.kind == "cond_env":
                    # The native layout is condition, arguments, fallback outputs.
                    # It remains inspectable when the environment is undeclared.
                    arity = max(0, len(st.inputs) - 1 - len(st.outputs))
                    names = st.inputs[1 : 1 + arity]
                    condition = st.inputs[0] if st.inputs else None
                calls.append(
                    {
                        "location": location,
                        "statement": n,
                        "statement_kind": st.kind,
                        "shape": to_serializable(st.shape),
                        "condition": condition,
                        "arguments": [
                            {
                                "position": i,
                                "value": name,
                                **values.get(
                                    name,
                                    {"width": None, "origin": {"kind": "undefined"}},
                                ),
                            }
                            for i, name in enumerate(names)
                        ],
                        "results": [
                            {"position": i, "value": name, "width": width}
                            for i, (name, width) in enumerate(
                                zip(st.outputs, st.outputs_types)
                            )
                        ],
                    }
                )
            origin: dict[str, Any] = {
                "kind": "computed",
                "statement": n,
                "inputs": list(st.inputs),
            }
            if st.kind == "input":
                try:
                    ix = int(st.specifier)
                    origin = {"kind": "input", "index": ix, "statement": n}
                    if caller[0] == "instruction" and 0 <= ix < len(
                        entity.operand_names
                    ):
                        origin.update(kind="operand", name=entity.operand_names[ix])
                except ValueError:
                    origin = {"kind": "undefined", "statement": n}
            elif st.kind == "const":
                origin = {"kind": "constant", "constant": st.specifier, "statement": n}
            elif st.kind == "dyn_const":
                origin = {
                    "kind": "dynamic_constant",
                    "name": st.specifier,
                    "statement": n,
                }
            for name, width in zip(st.outputs, st.outputs_types):
                values[name] = {"width": width, "origin": origin}
        return page(calls, offset, limit)
