"""Session-local ADL tool service and versioned MCP response policy."""

from __future__ import annotations

import hashlib
import gzip
import json
import re
import secrets
from dataclasses import dataclass
from functools import cached_property
from importlib.resources import files
from typing import Any

from lira.arch import Arch, RegisterFile
from lira.arch_ser_yaml import to_serializable

from interpreter import Machine
from utils.adl import documentation
from utils.adl.encoding import encoding_fragment
from utils.adl.evaluation import MAX_VALUES, evaluate_helper
from utils.adl.exploration import (
    ArchitectureIndex,
    ExplorationError,
    page,
    ref_wire,
    reference,
)
from utils.adl.native_adl import (
    KINDS,
    MAX_TEXT,
    SUPPORTED_OPS,
    Reservation,
    compose_text,
    combined_arch,
    execution_diagnostics,
    issue,
    parse_arch,
    parse_fragment,
    validation_report,
)
from utils.adl.native_schema import NativeSchemaError, fragment_schema

from .retrieval import (
    MIN_RESPONSE_BUDGET,
    Continuation,
    RetrievalError,
    RetrievalStore,
    mcp_result_bytes,
)

BACKEND_VERSION = "lira-tools-0.1.0"
CONTRACT_VERSION = 1
MAX_RESPONSE_BYTES = 256 * 1024
BASE_ID = "aarch64"
BASE_DIGEST = "b223ede2269dd2b197b31b5c990a381403a53bf5498efd796e8e33cf264ba7ab"
SOURCE_REVISION = "df368c2ae3030b8545d9ce5f004c7c434eefb4e8"
MAX_ARTIFACTS = 8
MAX_FRAGMENTS = 8
MAX_RETAINED_BYTES = 64 * 1024 * 1024
MAX_STEPS = 64
MAX_INSPECT_LIMIT = 200


class AdlError(ValueError):
    """An expected failure with a stable code and request-relative location."""

    def __init__(self, code: str, location: str, message: str, *, unsupported=False):
        super().__init__(message)
        self.code, self.location, self.unsupported = code, location, unsupported


def _value(raw: Any, location: str, width: int | None = None) -> int:
    try:
        value = _number(raw, location)
    except (TypeError, ValueError) as exc:
        raise AdlError("value", location, str(exc)) from exc
    if width is not None and not 0 <= value < 1 << width:
        raise AdlError("value", location, f"value must fit {width} unsigned bits")
    return value


def _reservation(
    raw: Any,
    location: str,
    *,
    fields: tuple[str, str, str] = ("width", "mask", "value"),
) -> Reservation:
    if not isinstance(raw, dict):
        raise AdlError("reservation", location, "reservation must be an object")
    for key in fields:
        if key not in raw:
            raise AdlError("reservation", f"{location}.{key}", "required field")
    extra = set(raw).difference(fields)
    if extra:
        key = min(map(str, extra))
        raise AdlError("reservation", f"{location}.{key}", "unknown field")
    width_key, mask_key, value_key = fields
    width, mask, value = (_value(raw[key], f"{location}.{key}") for key in fields)
    if width != 32:
        raise AdlError(
            "reservation",
            f"{location}.{width_key}",
            "only 32-bit reservations are supported",
        )
    if not 0 < mask < 1 << 32:
        raise AdlError(
            "reservation",
            f"{location}.{mask_key}",
            "mask must be a nonzero 32-bit value",
        )
    if not 0 <= value < 1 << 32 or value & ~mask:
        raise AdlError(
            "reservation", f"{location}.{value_key}", "fixed value must fit the mask"
        )
    return Reservation(width, mask, value)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _unknown_register(file: RegisterFile, name: object) -> str:
    """Suggest a physical slot only when the file establishes that numbering."""
    message = f"unknown register {name}. State keys use declared register names. "
    lookup = f"Use adl_query(kind='register_file', name={file.name!r}, fields=['registers'])."
    match = (
        re.fullmatch(r"(.*\D)(0|[1-9][0-9]*)", name) if isinstance(name, str) else None
    )
    if not match:
        return message + lookup
    prefix, digits = match.groups()
    if len(digits) > len(str(len(file.regs))) or int(digits) >= len(file.regs):
        return message + lookup
    slot = int(digits)
    numbered = [
        (i, reg.name)
        for i, reg in enumerate(file.regs)
        if reg.name.startswith(prefix) and reg.name[len(prefix) :].isdecimal()
    ]
    if len(numbered) < 2 or any(label != f"{prefix}{i}" for i, label in numbered):
        return message + lookup
    return (
        f"{message}Slot {slot} of {file.name} is named {file.regs[slot].name!r}. "
        f"An instruction operand can still encode the numeric value {slot}. "
        + documentation.REGISTER_OPERANDS
    )


def _number(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{label} must be an integer or hexadecimal string")
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError as exc:
            raise ValueError(
                f"{label} must be an integer or hexadecimal string"
            ) from exc
    if type(value) is not int:
        raise ValueError(f"{label} must be an integer or hexadecimal string")
    return value


def _parse_candidate(text: str, prefix: str = ""):
    try:
        return parse_fragment(text)
    except NativeSchemaError as exc:
        raise AdlError("malformed", prefix + exc.location, str(exc)) from exc
    except (AssertionError, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise AdlError("malformed", prefix + "fragment", str(exc)) from exc


def _envelope(
    status: str = "passed",
    diagnostics: list[dict[str, str]] | None = None,
    **payload: Any,
) -> dict[str, Any]:
    """Build the complete response before applying transport size limits."""
    return {
        "status": status,
        "diagnostics": diagnostics or [],
        "contract_version": CONTRACT_VERSION,
        "backend_version": BACKEND_VERSION,
        **payload,
    }


def _valid_page_budget(max_bytes: object) -> bool:
    return (
        type(max_bytes) is int
        and MIN_RESPONSE_BUDGET <= max_bytes <= MAX_RESPONSE_BYTES
    )


@dataclass(frozen=True)
class Artifact:
    text: str
    arch: Arch
    digest: str

    @cached_property
    def index(self) -> ArchitectureIndex:
        return ArchitectureIndex(self.arch)


class AdlSession:
    """Own bounded immutable architecture artifacts for one connection.

    Instantiate once per MCP connection/process. All read methods create fresh
    machines and never mutate an artifact.
    """

    def __init__(self) -> None:
        self._artifacts: dict[str, Artifact] = {}
        self._retained_bytes = 0
        self._retrievals = RetrievalStore()

    def close(self) -> None:
        self._artifacts.clear()
        self._retained_bytes = 0
        self._retrievals.clear()

    def _reply(
        self,
        status: str = "passed",
        diagnostics: list[dict[str, str]] | None = None,
        _retrieval: dict[str, Any] | None = None,
        **payload: Any,
    ) -> dict[str, Any]:
        reply = _envelope(status, diagnostics, **payload)
        size = len(json.dumps(reply).encode("utf-8"))
        if size > MAX_RESPONSE_BYTES:
            identity = payload.get("architecture", {})
            handle = identity.get("handle") if isinstance(identity, dict) else None
            if handle is None:
                digest = payload.get("base_digest")
                handle = next(
                    (h for h, a in self._artifacts.items() if a.digest == digest), None
                )
            if handle is None and _retrieval is not None:
                handle = _retrieval["arguments"].get("architecture")
            retrieval = {
                "tool": "adl_describe",
                "arguments": {"topic": "operations.<primitive_id>"},
            }
            if handle:
                retrieval = {
                    "tool": "adl_export",
                    "arguments": {"architecture": handle},
                    "uri": self._resource(handle)["uri"],
                }
            failure = {
                "status": "failed",
                "contract_version": CONTRACT_VERSION,
                "backend_version": BACKEND_VERSION,
                "diagnostics": [
                    issue(
                        "response_size",
                        "response",
                        "Response exceeds the fixed limit; use selected fields, smaller pages, exact documentation topics, or the artifact resource. No YAML was truncated.",
                    )
                ],
                "output_bytes": size,
                "max_response_bytes": MAX_RESPONSE_BYTES,
                "retrieval": _retrieval or retrieval,
            }
            if (
                _retrieval is not None
                and len(json.dumps(failure).encode("utf-8")) > MAX_RESPONSE_BYTES
            ):
                failure["retrieval"] = retrieval
            return failure
        return reply

    def _failure(
        self,
        code: str,
        location: str,
        message: str,
        *,
        unsupported: bool = False,
        **payload: Any,
    ) -> dict[str, Any]:
        return self._reply(
            "unsupported" if unsupported else "failed",
            [issue(code, location, message)],
            **payload,
        )

    def _error(self, exc: AdlError, **payload: Any) -> dict[str, Any]:
        return self._failure(
            exc.code, exc.location, str(exc), unsupported=exc.unsupported, **payload
        )

    def _get(self, handle: str, location: str = "architecture") -> Artifact:
        if not isinstance(handle, str) or handle not in self._artifacts:
            raise AdlError(
                "handle",
                location,
                "unknown or expired architecture handle; load the architecture in this session",
            )
        return self._artifacts[handle]

    def _usage(self) -> dict[str, int]:
        return {
            "artifacts": len(self._artifacts),
            "max_artifacts": MAX_ARTIFACTS,
            "retained_bytes": self._retained_bytes,
            "max_retained_bytes": MAX_RETAINED_BYTES,
        }

    def _retain(self, text: str, arch: Arch) -> dict[str, str]:
        size = len(text.encode("utf-8"))
        digest = _digest(text)
        for handle, artifact in self._artifacts.items():
            if artifact.digest == digest and artifact.text == text:
                return {"handle": handle, "digest": digest}
        if (
            len(self._artifacts) >= MAX_ARTIFACTS
            or self._retained_bytes + size > MAX_RETAINED_BYTES
        ):
            raise AdlError(
                "artifact_limit",
                "session",
                "session artifact limit reached; use adl_artifacts and adl_release to free capacity",
            )
        handle = secrets.token_urlsafe(24)
        self._artifacts[handle] = Artifact(text, arch, digest)
        self._retained_bytes += size
        return {"handle": handle, "digest": digest}

    def adl_describe(
        self, topic: str | None = None, architecture: str | None = None
    ) -> dict[str, Any]:
        try:
            artifact = self._get(architecture) if architecture is not None else None
            if topic is not None:
                if not isinstance(topic, str) or not topic:
                    raise AdlError(
                        "argument", "topic", "topic must be a nonempty exact ID"
                    )
                if topic == "index":
                    entry = documentation.index(
                        [
                            "schema.fragment",
                            "example.XUADD64",
                            "example.XBSEL64",
                        ]
                    )
                    if artifact is not None:
                        entry["architecture"] = {
                            "name": artifact.arch.name,
                            "digest": artifact.digest,
                        }
                    return self._reply(documentation=entry)
                if topic in documentation.topics():
                    return self._reply(
                        documentation=documentation.describe(topic, artifact)
                    )
                if topic in ("example.XUADD64", "example.XBSEL64"):
                    name = topic.split(".")[1]
                    return self._reply(
                        documentation={
                            "topic": topic,
                            "documentation_version": 1,
                            "source_revision": SOURCE_REVISION,
                            "documentation_base_revision": SOURCE_REVISION,
                            "source_hashes": {},
                            "media_type": "application/yaml",
                            "path": f"utils/adl/examples/{name}.yaml",
                            "text": files("utils.adl")
                            .joinpath(f"examples/{name}.yaml")
                            .read_text("utf-8"),
                        }
                    )
                if topic == "schema.fragment":
                    return self._reply(
                        documentation={
                            "topic": topic,
                            "documentation_version": 1,
                            "source_revision": SOURCE_REVISION,
                            "documentation_base_revision": SOURCE_REVISION,
                            "source_hashes": {},
                            "media_type": "application/schema+json",
                            "path": "utils/adl/native_schema.py",
                            "text": json.dumps(fragment_schema()),
                        }
                    )
                raise AdlError(
                    "topic",
                    "topic",
                    f"unknown documentation topic {topic}; use adl_describe for exact topic IDs",
                )
        except AdlError as exc:
            return self._error(exc)
        return self._reply(
            source_revision=SOURCE_REVISION,
            formats=["lira-yaml-v1"],
            bases=[
                {
                    "base_id": BASE_ID,
                    "digest": BASE_DIGEST,
                    "source_revision": SOURCE_REVISION,
                }
            ],
            topics=[
                *documentation.topics(),
                "schema.fragment",
                "example.XUADD64",
                "example.XBSEL64",
                "index",
            ],
            capabilities={
                "encoded_widths": [32],
                "scalar_integer": True,
                "max_steps": MAX_STEPS,
                "max_text_bytes": MAX_TEXT,
                "max_response_bytes": MAX_RESPONSE_BYTES,
                "max_artifacts": MAX_ARTIFACTS,
                "max_retained_bytes": MAX_RETAINED_BYTES,
                "max_fragments": MAX_FRAGMENTS,
                "max_inspect_limit": MAX_INSPECT_LIMIT,
                "trace_modes": ["none", "changes", "full"],
                "decode_without_execution": True,
                "definition_kinds": list(KINDS),
                "helper_evaluation": True,
                "max_native_statements": 100000,
                "supported_statements": [
                    "input",
                    "output",
                    "const",
                    "dyn_const",
                    "read",
                    "write",
                    "op",
                    "env",
                    "cond_env",
                ],
                "unsupported": [
                    "memory execution",
                    "environment execution except PC",
                    "floating-point execution",
                    "vector execution",
                ],
            },
            guidance={
                "workflow": "Use a supplied base handle directly, or discover and open a pinned base. Query view=summary for the selected architecture. "
                + documentation.ENCODING_WORKFLOW
                + " Compare expected state with adl_check_cases.",
                "fragment": "One instruction per fragment; instructions, snippets and operations only. Retrieve schema.fragment and example.XUADD64. Encoding is derived; expected_encoding is an optional assertion. Legacy reservation is accepted.",
                "retrieval": documentation.QUERY_REFS
                + " "
                + documentation.QUERY_SEMANTICS
                + " Use adl_describe(topic='index') to navigate topics. adl_query supports documentation and expand_dependencies. Query, dependencies and explain_call accept max_bytes and opaque cursor continuation; each keeps complete items and offers exact JSON result resources. adl_inspect includes documented operand interpretations; null means unavailable.",
                "output": "Composition omits text and execution returns changes by default. Use adl_export for a downloadable YAML resource, or include_text=true for deliberate raw text within the fixed response limit. Oversized responses report their size and a retrieval path.",
                "execution": "Words execute in supplied order in a fresh machine. PC writes change state, not the next word. Only completed steps appear after failure. Execution support is independent of model validity; encoding sampling is evidence, not a proof.",
                "state": "initial_state and expected_trace[].changes use {registers: {X: {x0: '0x1'}}, pc: '0x0'}. Omitted initial values start at zero. Each step lists the new values of exactly the registers and pc that changed. Discover register names using query or inspect. "
                + documentation.REGISTER_OPERANDS,
                "session": "Handles belong to this process. Identical text reuses a handle; adl_artifacts/adl_release manage capacity. Custom encodings are experimental relative to the base, not official Arm allocations.",
            },
            examples={"XUADD64": "example.XUADD64", "XBSEL64": "example.XBSEL64"},
        )

    def adl_open(self, base_id: str, expected_digest: str) -> dict[str, Any]:
        """Select bundled immutable source without transferring architecture YAML."""
        if base_id != BASE_ID:
            return self._failure(
                "base_id", "base_id", f"unknown base; available base: {BASE_ID}"
            )
        if expected_digest != BASE_DIGEST:
            return self._failure(
                "digest",
                "expected_digest",
                f"base digest mismatch; expected {BASE_DIGEST}",
            )
        text = gzip.decompress(
            files("utils.adl").joinpath("resources/aarch64.yaml.gz").read_bytes()
        ).decode("utf-8")
        if _digest(text) != BASE_DIGEST:
            return self._failure(
                "digest", "base_id", "bundled base failed its integrity check"
            )
        result = self.adl_load(text)
        if result["status"] != "passed":
            return result
        artifact = self._get(result["architecture"]["handle"])
        return self._reply(
            **{k: v for k, v in result.items() if k in ("architecture", "usage")},
            base_id=base_id,
            source_revision=SOURCE_REVISION,
            summary={
                "name": artifact.arch.name,
                **{
                    field: len(getattr(artifact.arch, field))
                    for field in KINDS.values()
                },
            },
        )

    def adl_load(self, text: str, format: str = "lira-yaml-v1") -> dict[str, Any]:
        if format not in ("lira-yaml-v1", "yaml"):
            return self._failure(
                "format", "format", "unsupported architecture format", unsupported=True
            )
        try:
            arch = parse_arch(text)
            if arch.name != "AArch64" or not any(
                r.name == "X" and r.reg_size.lanes_base == 64 and len(r.regs) == 32
                for r in arch.register_files
            ):
                return self._failure(
                    "architecture",
                    "text",
                    "expected AArch64 with 32 64-bit X registers",
                )
            identity = self._retain(text, arch)
        except AdlError as exc:
            return self._error(exc, usage=self._usage())
        except (AssertionError, AttributeError, KeyError, TypeError, ValueError) as exc:
            return self._failure("malformed", "text", str(exc))
        return self._reply(architecture=identity, usage=self._usage())

    def adl_artifacts(self) -> dict[str, Any]:
        """List retained immutable artifacts and session capacity."""
        return self._reply(
            artifacts=[
                {
                    "handle": handle,
                    "digest": a.digest,
                    "text_bytes": len(a.text.encode("utf-8")),
                }
                for handle, a in self._artifacts.items()
            ],
            usage=self._usage(),
        )

    def adl_release(self, architecture: str) -> dict[str, Any]:
        """Idempotently release a handle; other artifacts remain independent."""
        if not isinstance(architecture, str) or not architecture:
            return self._failure(
                "argument", "architecture", "architecture must be a nonempty handle"
            )
        artifact = self._artifacts.pop(architecture, None)
        if artifact is not None:
            self._retained_bytes -= len(artifact.text.encode("utf-8"))
            self._retrievals.release(architecture)
        return self._reply(released=artifact is not None, usage=self._usage())

    def _resource(self, handle: str) -> dict[str, Any]:
        artifact = self._get(handle)
        return {
            "uri": f"adl://artifacts/{handle}/architecture.yaml",
            "name": "architecture.yaml",
            "mime_type": "application/yaml",
            "size": len(artifact.text.encode("utf-8")),
        }

    def artifact_text(self, architecture: str) -> str:
        """Explicit artifact read for the MCP resource transport."""
        return self._get(architecture).text

    def result_text(self, token: str) -> str:
        """Read one exact JSON result through the resource transport."""
        try:
            return self._retrievals.result_text(token)
        except RetrievalError as exc:
            raise AdlError("resource", exc.location, str(exc)) from exc

    def adl_export(
        self, architecture: str, include_text: bool = False
    ) -> dict[str, Any]:
        """Offer an artifact resource; raw text is an explicit, bounded request."""
        try:
            artifact = self._get(architecture)
            if type(include_text) is not bool:
                raise AdlError(
                    "argument", "include_text", "include_text must be a boolean"
                )
        except AdlError as exc:
            return self._error(exc)
        return self._reply(
            architecture={
                "handle": architecture,
                "digest": artifact.digest,
                **({"text": artifact.text} if include_text else {}),
            },
            resource=self._resource(architecture),
        )

    def adl_inspect(
        self,
        architecture: str,
        instruction: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        try:
            artifact = self._get(architecture)
            if type(offset) is not int or offset < 0:
                raise AdlError(
                    "argument", "offset", "offset must be a nonnegative integer"
                )
            if type(limit) is not int or not 1 <= limit <= MAX_INSPECT_LIMIT:
                raise AdlError(
                    "argument", "limit", f"limit must be 1..{MAX_INSPECT_LIMIT}"
                )
            if instruction is not None and (
                not isinstance(instruction, str) or not instruction
            ):
                raise AdlError(
                    "argument", "instruction", "instruction must be a nonempty name"
                )
            instructions = [
                i
                for i in artifact.arch.instructions
                if instruction is None or i.name == instruction
            ]
            if instruction is not None and not instructions:
                raise AdlError(
                    "instruction", "instruction", f"unknown instruction {instruction}"
                )
        except AdlError as exc:
            return self._error(exc)
        arch = artifact.arch
        snippets = {s.name: s for s in arch.snippets}

        def constraint(name: str) -> dict[str, str] | None:
            return (
                {"name": name, "text": str(to_serializable(snippets[name].seq))}
                if name in snippets
                else None
            )

        encodings = []
        for ins in instructions[offset : offset + limit]:
            diagnostics = execution_diagnostics(arch, ins)
            interpretations = documentation.operand_interpretations(ins)
            encodings.append(
                {
                    "instruction": ins.name,
                    "width": ins.encoding.encoded_size,
                    "mask": ins.encoding.const_mask,
                    "value": ins.encoding.const_encoding_part,
                    "operands": [
                        {
                            "name": name,
                            "width": width,
                            "minimum": 0,
                            "maximum": (1 << width) - 1,
                            "interpretation": interpretations.get(name),
                        }
                        for name, width in zip(ins.operand_names, ins.operand_sizes)
                    ],
                    "constraints": {
                        "encode": constraint(ins.encoding.constraint_encode),
                        "decode": constraint(ins.encoding.constraint_decode),
                    },
                    "execution": {
                        "supported": not diagnostics,
                        "diagnostics": diagnostics,
                    },
                }
            )
        return self._reply(
            base_digest=artifact.digest,
            state=[
                {
                    "name": rf.name,
                    "width": rf.reg_size.lanes_base,
                    "count": len(rf.regs),
                    "scalable": rf.reg_size.lanes_mult is not None,
                    "registers": [reg.name for reg in rf.regs],
                    "attributes": list(rf.attributes),
                }
                for rf in arch.register_files
            ],
            encodings=encodings,
            total=len(instructions),
            offset=offset,
            next_offset=offset + limit if offset + limit < len(instructions) else None,
            supported_operations=sorted(SUPPORTED_OPS),
        )

    def _exploration_failure(self, exc: ExplorationError) -> dict[str, Any]:
        return self._reply(
            "unsupported" if exc.unsupported else "failed", exc.diagnostics
        )

    def adl_query(
        self,
        architecture: str,
        kind: str = "instruction",
        *,
        name: str | None = None,
        name_contains: str | None = None,
        attributes: list[str] | None = None,
        inputs: list[int] | None = None,
        outputs: list[int] | None = None,
        uses: dict[str, Any] | None = None,
        transitive: bool = True,
        include_definition: bool = False,
        refs: list[dict[str, Any]] | None = None,
        fields: list[str] | None = None,
        expand_dependencies: bool = False,
        offset: int = 0,
        limit: int = 50,
        max_bytes: int | None = None,
        cursor: str | None = None,
        view: str = "entities",
    ) -> dict[str, Any]:
        """Search typed native entities without executing their definitions."""
        arguments = dict(
            kind=kind,
            name=name,
            name_contains=name_contains,
            attributes=attributes,
            inputs=inputs,
            outputs=outputs,
            uses=uses,
            transitive=transitive,
            include_definition=include_definition,
            refs=refs,
            fields=fields,
            expand_dependencies=expand_dependencies,
            limit=limit,
        )
        if view == "summary":
            if (
                kind != "instruction"
                or any(
                    v is not None
                    for v in (
                        name,
                        name_contains,
                        attributes,
                        inputs,
                        outputs,
                        uses,
                        refs,
                        fields,
                        cursor,
                        max_bytes,
                    )
                )
                or expand_dependencies is not False
                or include_definition is not False
                or type(offset) is not int
                or offset != 0
                or type(limit) is not int
                or limit != 50
                or transitive is not True
            ):
                return self._failure(
                    "argument", "view", "summary accepts only architecture and view"
                )
            try:
                artifact = self._get(architecture)
            except AdlError as exc:
                return self._error(exc)
            arch = artifact.arch
            summary = dict(
                name=arch.name,
                instructions=len(arch.instructions),
                operations=len(arch.operations),
                snippets=len(arch.snippets),
                register_files={rf.name: len(rf.regs) for rf in arch.register_files},
            )
            return self._reply(
                base_digest=artifact.digest,
                summary=summary,
                items=[],
                offset=0,
                total=0,
                next_offset=None,
            )
        if view != "entities":
            return self._failure("argument", "view", "unknown query view")
        return self._read_page(
            "adl_query", architecture, arguments, offset, max_bytes, cursor
        )

    def adl_dependencies(
        self,
        architecture: str,
        target: dict[str, Any] | None = None,
        *,
        direction: str = "dependencies",
        transitive: bool = True,
        offset: int = 0,
        limit: int = 50,
        max_bytes: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Trace definitions and their callers with native reference locations."""
        return self._read_page(
            "adl_dependencies",
            architecture,
            dict(
                target=target,
                direction=direction,
                transitive=transitive,
                limit=limit,
            ),
            offset,
            max_bytes,
            cursor,
        )

    def adl_explain_call(
        self,
        architecture: str,
        caller: dict[str, Any] | None = None,
        callee: dict[str, Any] | None = None,
        *,
        offset: int = 0,
        limit: int = 50,
        max_bytes: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Show argument origins at direct semantic call sites, without guessing roles."""
        return self._read_page(
            "adl_explain_call",
            architecture,
            dict(
                caller=caller,
                callee=callee,
                limit=limit,
            ),
            offset,
            max_bytes,
            cursor,
        )

    def _read_page(self, method, architecture, arguments, offset, max_bytes, cursor):
        """Execute immutable reads and optionally fit complete items to a byte budget."""
        defaults = {
            "adl_query": dict(
                kind="instruction",
                name=None,
                name_contains=None,
                attributes=None,
                inputs=None,
                outputs=None,
                uses=None,
                transitive=True,
                include_definition=False,
                refs=None,
                fields=None,
                expand_dependencies=False,
                limit=50,
            ),
            "adl_dependencies": dict(
                target=None, direction="dependencies", transitive=True, limit=50
            ),
            "adl_explain_call": dict(caller=None, callee=None, limit=50),
        }
        entry = None
        try:
            artifact = self._get(architecture)
            if type(offset) is not int or offset < 0:
                raise AdlError(
                    "argument", "offset", "offset must be a nonnegative integer"
                )
            if cursor is not None:
                if offset != 0 or any(
                    type(value) is not type(defaults[method][key])
                    or value != defaults[method][key]
                    for key, value in arguments.items()
                ):
                    raise AdlError(
                        "argument",
                        "cursor",
                        "Continue with architecture, cursor and optional max_bytes only; filters are retained",
                    )
                previous = self._retrievals.resume(
                    cursor, method, architecture, artifact.digest
                )
                arguments, offset = previous.arguments, previous.offset
                if max_bytes is None:
                    max_bytes = previous.max_bytes
            if max_bytes is not None and not _valid_page_budget(max_bytes):
                raise AdlError(
                    "argument",
                    "max_bytes",
                    f"max_bytes must be {MIN_RESPONSE_BUDGET}..{MAX_RESPONSE_BYTES}",
                )
            entry = Continuation(
                method,
                architecture,
                artifact.digest,
                arguments,
                offset,
                max_bytes if max_bytes is not None else MAX_RESPONSE_BYTES,
            )
            args = dict(arguments)
            if method == "adl_query":
                if args["refs"] is not None:
                    if not isinstance(args["refs"], list):
                        raise AdlError(
                            "argument",
                            "refs",
                            "refs must be a list of exact references",
                        )
                    args["refs"] = [
                        reference(ref, f"refs[{n}]")
                        for n, ref in enumerate(args["refs"])
                    ]
                if args["uses"] is not None:
                    args["uses"] = reference(args["uses"], "uses")
                payload = artifact.index.query(offset=offset, **args)
            elif method == "adl_dependencies":
                root = reference(args["target"])
                if type(args["transitive"]) is not bool:
                    raise ExplorationError(
                        "argument", "transitive", "transitive must be a boolean"
                    )
                if (
                    args["direction"] != "callers"
                    or root not in artifact.index.incoming
                ):
                    artifact.index.get(root)
                payload = dict(
                    target=ref_wire(root),
                    direction=args["direction"],
                    transitive=args["transitive"],
                    **page(
                        artifact.index.related(
                            root, args["direction"], args["transitive"]
                        ),
                        offset,
                        args["limit"],
                    ),
                )
            else:
                source, target = (
                    reference(args["caller"], "caller"),
                    reference(args["callee"], "callee"),
                )
                payload = dict(
                    caller=ref_wire(source),
                    callee=ref_wire(target),
                    callee_exists=target in artifact.index.entities,
                    **artifact.index.explain_call(
                        source, target, offset, args["limit"]
                    ),
                )
            payload = dict(base_digest=artifact.digest, **payload)
            return self._page_reply(payload, entry, max_bytes)
        except AdlError as exc:
            result = _envelope(
                "unsupported" if exc.unsupported else "failed",
                [issue(exc.code, exc.location, str(exc))],
            )
        except ExplorationError as exc:
            result = _envelope(
                "unsupported" if exc.unsupported else "failed", exc.diagnostics
            )
        except RetrievalError as exc:
            result = _envelope(
                "failed",
                [
                    issue(
                        "cursor" if exc.location == "cursor" else "response_size",
                        exc.location,
                        str(exc),
                    )
                ],
            )
        return self._page_error_reply(result, architecture, max_bytes, entry)

    def page_validation_failure(self, architecture, max_bytes, diagnostics):
        """Apply retrieval limits to transport validation failures."""
        return self._page_error_reply(
            _envelope("failed", diagnostics), architecture, max_bytes
        )

    def _page_error_reply(self, result, architecture, max_bytes, entry=None):
        budgeted = _valid_page_budget(max_bytes)
        budget = max_bytes if budgeted else MAX_RESPONSE_BYTES
        size = (
            mcp_result_bytes(result)
            if budgeted
            else len(json.dumps(result).encode("utf-8"))
        )
        if size <= budget:
            return result
        if isinstance(architecture, str) and architecture in self._artifacts:
            try:
                return self._page_too_large(result, architecture, budget, size, entry)
            except RetrievalError:
                pass
        return self._failure(
            "response_size",
            "response",
            "Diagnostics exceed the response budget; narrow the original request",
            output_bytes=size,
            max_response_bytes=budget,
        )

    def _page_reply(self, payload, entry, max_bytes):
        full = _envelope(**payload)
        if max_bytes is None:
            size = len(json.dumps(full).encode("utf-8"))
            if size <= MAX_RESPONSE_BYTES:
                return full
            return self._page_too_large(
                full, entry.architecture, MAX_RESPONSE_BYTES, size, entry
            )

        items = payload["items"]

        def candidate(count):
            next_offset = payload["offset"] + count
            more = next_offset < payload["total"]
            reason = "page_budget" if count < len(items) else "page_limit"
            return {
                **full,
                "items": items[:count],
                "next_offset": next_offset if more else None,
                "next_cursor": "0" * 32 if more else None,
                "omissions": (
                    [
                        {
                            "reason": reason,
                            "message": "Additional complete items are available through next_cursor.",
                        }
                    ]
                    if more
                    else []
                ),
            }

        result = candidate(len(items))
        size = mcp_result_bytes(result)
        if size > max_bytes:
            best = None
            for count in range(1, len(items)):
                proposed = candidate(count)
                if mcp_result_bytes(proposed) > max_bytes:
                    break
                best = proposed
            if best is None:
                return self._page_too_large(
                    full, entry.architecture, max_bytes, size, entry
                )
            result = best
        if result["next_cursor"] is not None:
            continuation = Continuation(
                entry.method,
                entry.architecture,
                entry.digest,
                entry.arguments,
                result["next_offset"],
                max_bytes,
            )
            try:
                result["next_cursor"] = self._retrievals.cursor(continuation)
            except RetrievalError:
                return self._page_too_large(
                    full, entry.architecture, max_bytes, mcp_result_bytes(result), entry
                )
        return result

    def _page_too_large(self, full, architecture, budget, output_bytes, entry):
        uri = self._retrievals.retain_result(architecture, full)
        retrieval = {"tool": "resources/read", "arguments": {"uri": uri}, "uri": uri}
        if entry is not None:
            try:
                retry = self._retrievals.cursor(entry)
            except RetrievalError:
                pass
            else:
                retrieval = {
                    "tool": entry.method,
                    "arguments": {
                        "architecture": architecture,
                        "cursor": retry,
                        "max_bytes": MAX_RESPONSE_BYTES,
                    },
                    "uri": uri,
                }
        return self._failure(
            "response_size",
            "response",
            "Complete result exceeds the response budget; read the exact JSON result resource or restart with smaller fields. No item was truncated.",
            output_bytes=output_bytes,
            max_response_bytes=budget,
            retrieval=retrieval,
        )

    def adl_evaluate(
        self,
        architecture: str,
        target: dict[str, Any],
        inputs: list[Any],
        *,
        enc_base: Any = None,
    ) -> dict[str, Any]:
        """Evaluate a loaded scalar operation/snippet with no machine-state bindings."""
        try:
            artifact = self._get(architecture)
            root = reference(target)
            if not isinstance(inputs, list) or len(inputs) > MAX_VALUES:
                raise AdlError(
                    "argument",
                    "inputs",
                    f"inputs must be a list of at most {MAX_VALUES} scalar values",
                )
            values = [_value(value, f"inputs[{n}]") for n, value in enumerate(inputs)]
            base = _value(enc_base, "enc_base", 32) if enc_base is not None else None
            payload = evaluate_helper(artifact.index, root, values, base)
        except AdlError as exc:
            return self._error(exc)
        except ExplorationError as exc:
            return self._exploration_failure(exc)
        return self._reply(base_digest=artifact.digest, **payload)

    @staticmethod
    def _encoding_assertion(
        parsed, expected_encoding, reservation, location=""
    ) -> Reservation:
        prefix = f"{location}." if location else ""
        if expected_encoding is not None and reservation is not None:
            raise AdlError(
                "argument",
                prefix + "expected_encoding",
                "supply expected_encoding or legacy reservation, not both",
            )
        encoding = parsed[0][0].encoding
        native_fields = ("encoded_size", "const_mask", "const_encoding_part")
        assigned = _reservation(
            {field: getattr(encoding, field) for field in native_fields},
            prefix + "fragment.instructions[0].encoding",
            fields=native_fields,
        )
        raw = expected_encoding if expected_encoding is not None else reservation
        if raw is not None:
            label = (
                "expected_encoding" if expected_encoding is not None else "reservation"
            )
            assertion = _reservation(raw, prefix + label)
            if assertion != assigned:
                raise AdlError(
                    "reservation",
                    prefix + label,
                    "encoding does not equal the fragment's derived encoding",
                )
        return assigned

    def adl_prepare_encoding(
        self,
        base: str,
        instruction: str,
        fixed_bits: dict[str, Any],
        operands: list[dict[str, Any]],
        peers: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Prepare a checked native layout without retaining a candidate."""
        try:
            artifact = self._get(base, "base")
            fixed = _reservation(fixed_bits, "fixed_bits")
            if not isinstance(instruction, str) or not instruction:
                raise AdlError("argument", "instruction", "expected a nonempty name")
            if not isinstance(operands, list) or len(operands) > 32:
                raise AdlError(
                    "argument", "operands", "expected at most 32 operand fields"
                )
            if peers is None:
                peers = []
            if not isinstance(peers, list) or len(peers) > 8:
                raise AdlError(
                    "argument", "peers", "expected at most eight peer reservations"
                )
            reservations = [_reservation(p, f"peers[{i}]") for i, p in enumerate(peers)]
            fragment = encoding_fragment(artifact.arch, instruction, fixed, operands)
            report = validation_report(
                artifact.arch, parse_fragment(fragment), fixed, reservations
            )
        except AdlError as exc:
            return self._error(exc)
        except (KeyError, ValueError, TypeError) as exc:
            diagnostics = [issue("encoding_layout", "operands", str(exc))]
        else:
            diagnostics = report["diagnostics"]
        result = (
            _envelope("failed", diagnostics)
            if diagnostics
            else _envelope(
                base_digest=artifact.digest, fragment=fragment, encoding=fixed.wire()
            )
        )
        size = len(json.dumps(result).encode("utf-8"))
        if size <= MAX_RESPONSE_BYTES:
            return result
        limits = {"output_bytes": size, "max_response_bytes": MAX_RESPONSE_BYTES}
        try:
            uri = self._retrievals.retain_result(base, result)
        except RetrievalError:
            return self._failure(
                "response_size",
                "response",
                "Preparation exceeds the response and resource limits. Use shorter names.",
                **limits,
            )
        return self._failure(
            "response_size",
            "response",
            "Preparation exceeds the response limit. Read the exact JSON result resource.",
            retrieval={"tool": "resources/read", "arguments": {"uri": uri}, "uri": uri},
            **limits,
        )

    def adl_validate(
        self,
        base: str,
        fragment: str,
        reservation: dict[str, Any] | None = None,
        *,
        expected_encoding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fragment_digest = None
        try:
            if isinstance(fragment, str):
                fragment_digest = _digest(fragment)
            artifact = self._get(base, "base")
        except AdlError as exc:
            return self._error(exc, fragment_digest=fragment_digest)
        except UnicodeEncodeError as exc:
            return self._failure("malformed", "fragment", str(exc))
        context = {
            "base_digest": artifact.digest,
            "fragment_digest": fragment_digest,
            "source_revision": SOURCE_REVISION,
        }
        try:
            parsed = _parse_candidate(fragment)
            assigned = self._encoding_assertion(parsed, expected_encoding, reservation)
            report = validation_report(artifact.arch, parsed, assigned)
        except AdlError as exc:
            return self._error(exc, **context)
        except (AssertionError, AttributeError, KeyError, TypeError, ValueError) as exc:
            return self._failure("malformed", "fragment", str(exc), **context)
        diagnostics = report.pop("diagnostics")
        return self._reply(
            "failed" if diagnostics else "passed",
            diagnostics,
            **context,
            reservation=assigned.wire(),
            encoding=assigned.wire(),
            **report,
        )

    def adl_compose(
        self,
        base: str,
        fragments: list[dict[str, Any]],
        include_text: bool = False,
    ) -> dict[str, Any]:
        location = "fragments"
        try:
            artifact = self._get(base, "base")
            if type(include_text) is not bool:
                raise AdlError(
                    "argument", "include_text", "include_text must be a boolean"
                )
            if (
                not isinstance(fragments, list)
                or not 1 <= len(fragments) <= MAX_FRAGMENTS
            ):
                raise AdlError(
                    "argument",
                    "fragments",
                    f"fragments must contain 1..{MAX_FRAGMENTS} ordered candidates",
                )
            arch = artifact.arch
            reports = []
            for index, item in enumerate(fragments):
                location = f"fragments[{index}]"
                if not isinstance(item, dict):
                    raise AdlError(
                        "argument", location, "fragment entry must be an object"
                    )
                extra = set(item) - {
                    "instruction",
                    "fragment",
                    "reservation",
                    "expected_encoding",
                }
                if extra:
                    raise AdlError(
                        "argument",
                        f"{location}.{min(map(str, extra))}",
                        "unknown field",
                    )
                if "fragment" not in item:
                    raise AdlError("argument", f"{location}.fragment", "required field")
                if "instruction" in item and (
                    not isinstance(item["instruction"], str) or not item["instruction"]
                ):
                    raise AdlError(
                        "argument",
                        f"{location}.instruction",
                        "instruction must be a nonempty name",
                    )
                parsed = _parse_candidate(item["fragment"], f"{location}.")
                instruction = parsed[0][0].name
                if "instruction" in item and item["instruction"] != instruction:
                    return self._failure(
                        "instruction",
                        f"{location}.instruction",
                        f"fragment defines {instruction}",
                    )
                assigned = self._encoding_assertion(
                    parsed,
                    item.get("expected_encoding"),
                    item.get("reservation"),
                    location,
                )
                location = f"fragments[{index}].fragment"
                candidate = combined_arch(arch, parsed)
                report = validation_report(
                    arch,
                    parsed,
                    assigned,
                    combined=candidate,
                )
                diagnostics = report["diagnostics"]
                if diagnostics:
                    return self._reply(
                        "failed",
                        [
                            {**d, "location": f"{location}.{d['location']}"}
                            for d in diagnostics
                        ],
                    )
                arch = candidate
                reports.append(
                    {
                        "instruction": instruction,
                        "encoding": assigned.wire(),
                        **{
                            key: value
                            for key, value in report.items()
                            if key != "diagnostics"
                        },
                    }
                )
            text = compose_text(arch)
            if len(text.encode("utf-8")) > MAX_TEXT:
                raise AdlError(
                    "artifact_limit",
                    "fragments",
                    f"composed architecture exceeds the {MAX_TEXT}-byte artifact limit",
                )
            identity = self._retain(text, arch)
        except AdlError as exc:
            return self._error(exc, usage=self._usage())
        except (AssertionError, AttributeError, KeyError, TypeError, ValueError) as exc:
            return self._failure("composition", location, str(exc))
        return self._reply(
            architecture={**identity, **({"text": text} if include_text else {})},
            usage=self._usage(),
            validation=reports,
        )

    def adl_encode(
        self, architecture: str, instruction: str, operands: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            artifact = self._get(architecture)
            ins = next(
                (one for one in artifact.arch.instructions if one.name == instruction),
                None,
            )
            if ins is None:
                raise AdlError(
                    "instruction",
                    "instruction",
                    f"unknown instruction {instruction}; use adl_inspect to list instructions",
                )
            if not isinstance(operands, dict) or set(operands) != set(
                ins.operand_names
            ):
                raise AdlError(
                    "operands",
                    "operands",
                    f"operands must name every raw encoding field exactly once: {', '.join(ins.operand_names)}",
                )
            values = [
                _value(operands[name], f"operands.{name}", width)
                for name, width in zip(ins.operand_names, ins.operand_sizes)
            ]
            machine = Machine(artifact.arch, max_statements=100000)
            if not machine.valid_operands(ins, values):
                raise ValueError("operands violate encoding constraint")
            word = machine.encode(ins, values)
            if (
                not 0 <= word < 1 << 32
                or not machine.valid_word(ins, word)
                or machine.decode_operands(ins, word) != values
            ):
                raise ValueError("native encoder/decoder disagrees")
        except AdlError as exc:
            return self._error(exc)
        except (AssertionError, KeyError, IndexError, TypeError, ValueError) as exc:
            return self._failure("encode", "operands", str(exc))
        except NotImplementedError as exc:
            return self._failure(
                "unsupported_operation", "instruction", str(exc), unsupported=True
            )
        return self._reply(word=f"0x{word:08x}")

    @staticmethod
    def _words(words: Any) -> list[int]:
        if not isinstance(words, list) or not 1 <= len(words) <= MAX_STEPS:
            raise AdlError(
                "argument", "words", f"words must contain 1..{MAX_STEPS} entries"
            )
        return [_value(raw, f"words[{step}]", 32) for step, raw in enumerate(words)]

    @staticmethod
    def _decoded(step, ins, values, word) -> dict[str, Any]:
        if len(values) != len(ins.operand_names):
            raise ValueError(
                f"{ins.name} decoder returned the wrong number of operands"
            )
        operands = {}
        for name, width, value in zip(ins.operand_names, ins.operand_sizes, values):
            if not 0 <= value < 1 << width:
                raise ValueError(
                    f"{ins.name} decoded operand {name} must fit {width} unsigned bits"
                )
            operands[name] = f"0x{value:x}"
        return {
            "step": step,
            "instruction": ins.name,
            "operands": operands,
            "word": f"0x{word:08x}",
        }

    def adl_decode(self, architecture: str, words: list[Any]) -> dict[str, Any]:
        """Decode raw fields without executing instruction semantics."""
        try:
            artifact = self._get(architecture)
            parsed_words = self._words(words)
        except AdlError as exc:
            return self._error(exc)
        machine = Machine(artifact.arch, max_statements=100000)
        decoded = []
        for step, word in enumerate(parsed_words):
            try:
                ins, values = machine.decode_word(word)
                decoded.append(self._decoded(step, ins, values, word))
            except (AssertionError, IndexError, TypeError, ValueError) as exc:
                return self._failure(
                    "decode",
                    f"words[{step}]",
                    str(exc),
                    decoded=decoded,
                    failed_step=step,
                )
            except (KeyError, NotImplementedError) as exc:
                return self._failure(
                    "unsupported_operation",
                    f"words[{step}]",
                    str(exc),
                    unsupported=True,
                    decoded=decoded,
                    failed_step=step,
                )
        return self._reply(decoded=decoded)

    def adl_execute(
        self,
        architecture: str,
        words: list[Any],
        initial_state: dict[str, Any] | None = None,
        trace_mode: str = "changes",
    ) -> dict[str, Any]:
        """Execute words with per-step states and a final snapshot or net changes."""
        try:
            artifact = self._get(architecture)
            parsed_words = self._words(words)
            if trace_mode not in ("none", "changes", "full"):
                raise AdlError(
                    "argument", "trace_mode", "trace_mode must be none, changes or full"
                )
            machine = Machine(artifact.arch, max_statements=100000)
            pc = self._load_state(
                machine, {} if initial_state is None else initial_state
            )
        except AdlError as exc:
            return self._error(exc)
        retrieval = {
            "tool": "adl_execute",
            "arguments": {
                "architecture": architecture,
                "words": words,
                "initial_state": initial_state,
                "trace_mode": "none",
            },
        }
        trace_state = []
        initial_snapshot = self._state(machine, pc)
        last_state = initial_snapshot
        for step, word in enumerate(parsed_words):
            try:
                entry, pc = self._step(machine, step, word, pc)
            except AdlError as exc:
                return self._error(
                    exc,
                    _retrieval=retrieval,
                    failed_step=step,
                    completed_steps=step,
                    trace_state=trace_state,
                    final_state=(
                        self._state_changes(artifact.arch, initial_snapshot, last_state)
                        if trace_mode == "changes"
                        else last_state
                    ),
                )
            state = self._state(machine, pc)
            if trace_mode != "none":
                if trace_mode == "full":
                    entry["state"] = state
                else:
                    entry["changes"] = self._state_changes(
                        artifact.arch, last_state, state
                    )
                trace_state.append(entry)
            last_state = state
        return self._reply(
            _retrieval=retrieval,
            trace_state=trace_state,
            final_state=(
                self._state_changes(artifact.arch, initial_snapshot, last_state)
                if trace_mode == "changes"
                else last_state
            ),
            completed_steps=len(parsed_words),
        )

    def _step(self, machine, step, word, pc):
        try:
            ins, values = machine.decode_word(word)
            entry = self._decoded(step, ins, values, word)
            support = execution_diagnostics(machine.arch, ins)
            if support:
                raise NotImplementedError("; ".join(d["message"] for d in support))
            branch = []
            machine.env["pc_read"] = lambda: [pc]
            machine.env["pc_write"] = branch.append
            machine.execute(ins, values)
        except (
            AssertionError,
            IndexError,
            TypeError,
            ValueError,
            KeyError,
            NotImplementedError,
        ) as exc:
            unsupported = isinstance(exc, (KeyError, NotImplementedError))
            raise AdlError(
                "unsupported_effect" if unsupported else "execute",
                f"words[{step}]",
                str(exc),
                unsupported=unsupported,
            ) from exc
        return entry, (branch[-1] if branch else pc + 4) % (1 << 64)

    def _run_case_step(self, architecture, machine, index, step, expectation, pc):
        step_path = f"steps[{index}]"
        expected_path = f"expected_trace[{index}]"
        if not isinstance(step, dict) or set(step) != {"instruction", "operands"}:
            raise AdlError("argument", step_path, "supply instruction and operands")
        if not isinstance(expectation, dict) or set(expectation) != {
            "instruction",
            "changes",
        }:
            raise AdlError("argument", expected_path, "supply instruction and changes")
        instruction = step["instruction"]
        if not isinstance(instruction, str) or not instruction:
            raise AdlError(
                "argument", f"{step_path}.instruction", "supply an instruction name"
            )
        if instruction != expectation["instruction"]:
            raise AdlError(
                "argument",
                f"{expected_path}.instruction",
                f"must match the requested instruction {instruction}",
            )
        wanted = self._parse_state(
            machine.arch,
            expectation["changes"],
            f"{expected_path}.changes",
            allow_scalable=True,
        )
        encoded = self.adl_encode(architecture, instruction, step["operands"])
        if encoded["status"] != "passed":
            diag = encoded["diagnostics"][0]
            raise AdlError(
                diag["code"],
                f"{step_path}.{diag['location']}",
                diag["message"],
                unsupported=encoded["status"] == "unsupported",
            )
        word = encoded["word"]
        try:
            decoded, pc = self._step(machine, index, int(word, 16), pc)
        except AdlError as exc:
            raise AdlError(
                exc.code,
                step_path,
                f"{instruction} ({word}): {exc}",
                unsupported=exc.unsupported,
            ) from exc
        return decoded, pc, wanted

    def _check_case(self, architecture, arch, case):
        machine = Machine(arch, max_statements=100000)
        trace_state = []
        try:
            pc = self._load_state(machine, case["initial_state"])
            previous = self._state(machine, pc)
            for index, (step, expectation) in enumerate(
                zip(case["steps"], case["expected_trace"], strict=True)
            ):
                decoded, pc, wanted = self._run_case_step(
                    architecture, machine, index, step, expectation, pc
                )
                current = self._state(machine, pc)
                changes = self._state_changes(arch, previous, current)
                trace_state.append({**decoded, "changes": changes})
                previous = current
                difference = self._case_difference(
                    arch, step, decoded, wanted, changes, current
                )
                if difference:
                    field, want, got = difference
                    return dict(
                        id=case["id"],
                        status="failed",
                        completed_steps=len(trace_state),
                        mismatch={
                            **decoded,
                            "field": field,
                            "expected": want,
                            "observed": got,
                        },
                    )
        except AdlError as exc:
            return dict(
                id=case["id"],
                status="unsupported" if exc.unsupported else "failed",
                completed_steps=len(trace_state),
                diagnostics=[issue(exc.code, exc.location, str(exc))],
            )
        return dict(
            id=case["id"],
            status="passed",
            completed_steps=len(trace_state),
            trace_state=trace_state,
        )

    def _case_difference(self, arch, step, decoded, wanted, changes, state):
        instruction = step["instruction"]
        if instruction != decoded["instruction"]:
            return "instruction", instruction, decoded["instruction"]
        for name, value in step["operands"].items():
            want = hex(_number(value, name))
            got = decoded["operands"][name]
            if want != got:
                return f"operands.{name}", want, got
        return self._change_difference(arch, wanted, changes, state)

    @staticmethod
    def _change_difference(arch, wanted, changes, state):
        """Compare every named change, including distinct views of aliased storage."""

        def compare(field, want, changed, current):
            if want is None:
                return None if changed is None else (field, "unchanged", changed)
            if hex(want) != current:
                return field, hex(want), current
            if changed is None:
                return field, hex(want), "unchanged"
            return None

        for rf in arch.register_files:
            expected = wanted["registers"].get(rf.name, {})
            observed = changes["registers"].get(rf.name, {})
            if not (expected or observed):
                continue
            for reg, current in zip(rf.regs, state["registers"][rf.name]):
                difference = compare(
                    f"registers.{rf.name}.{reg.name}",
                    expected.get(reg.name),
                    observed.get(reg.name),
                    current,
                )
                if difference:
                    return difference
        return compare("pc", wanted.get("pc"), changes.get("pc"), state["pc"])

    def adl_check_cases(
        self, architecture: str, cases: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Compare named instruction sequences with frozen per-step expectations."""
        ids = set()
        total = 0
        try:
            artifact = self._get(architecture)
            if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_STEPS:
                raise AdlError("argument", "cases", f"expected 1..{MAX_STEPS} cases")
            for i, case in enumerate(cases):
                path = f"cases[{i}]"
                if not isinstance(case, dict) or set(case) != {
                    "id",
                    "initial_state",
                    "steps",
                    "expected_trace",
                }:
                    raise AdlError(
                        "argument",
                        path,
                        "supply id, initial_state, steps and expected_trace",
                    )
                name, steps = case["id"], case["steps"]
                if not isinstance(name, str) or not name or name in ids:
                    raise AdlError("argument", f"{path}.id", "supply a unique case ID")
                if not isinstance(steps, list) or not steps:
                    raise AdlError(
                        "argument", f"{path}.steps", "supply a nonempty list of steps"
                    )
                expected = case["expected_trace"]
                if not isinstance(expected, list) or len(steps) != len(expected):
                    raise AdlError(
                        "argument",
                        f"{path}.expected_trace",
                        "supply one expectation per step",
                    )
                total += len(steps)
                if total > MAX_STEPS:
                    raise AdlError(
                        "argument",
                        f"{path}.steps",
                        f"the request exceeds {MAX_STEPS} total steps",
                    )
                ids.add(name)
        except AdlError as exc:
            return self._error(exc)
        rows = [self._check_case(architecture, artifact.arch, case) for case in cases]
        diagnostics = [
            issue("case", f"cases[{i}]", f"{row['id']}: {row['status']}")
            for i, row in enumerate(rows)
            if row["status"] != "passed"
        ]
        statuses = {row["status"] for row in rows}
        status = (
            "failed"
            if "failed" in statuses
            else "unsupported" if "unsupported" in statuses else "passed"
        )
        return self._reply(
            status, diagnostics, cases=rows, candidate_digest=artifact.digest
        )

    @staticmethod
    def _state_changes(
        arch: Arch, before: dict[str, Any], after: dict[str, Any]
    ) -> dict[str, Any]:
        changes: dict[str, Any] = {"registers": {}}
        for rf in arch.register_files:
            changed = {
                reg.name: value
                for reg, old, value in zip(
                    rf.regs,
                    before["registers"][rf.name],
                    after["registers"][rf.name],
                )
                if old != value
            }
            if changed:
                changes["registers"][rf.name] = changed
        if after["pc"] != before["pc"]:
            changes["pc"] = after["pc"]
        return changes

    @staticmethod
    def _parse_state(
        arch: Arch, state: Any, path: str, *, allow_scalable: bool = False
    ) -> dict[str, Any]:
        if not isinstance(state, dict):
            raise AdlError("state", path, "state must be an object")
        if "memory" in state:
            raise AdlError(
                "unsupported_effect",
                f"{path}.memory",
                "memory state is unavailable",
                unsupported=True,
            )
        extra = set(state) - {"registers", "pc"}
        if extra:
            raise AdlError(
                "state",
                f"{path}.{min(extra)}",
                "use pc and register files nested under registers",
            )
        registers = state.get("registers", {})
        if not isinstance(registers, dict):
            raise AdlError("state", f"{path}.registers", "registers must be an object")
        parsed = {"registers": {}}
        rfmap = {rf.name: rf for rf in arch.register_files}
        for name, values in registers.items():
            location = f"{path}.registers.{name}"
            if name not in rfmap:
                raise AdlError(
                    "state",
                    location,
                    f"unknown register file {name}; use adl_query with kind=register_file",
                )
            rf = rfmap[name]
            if rf.reg_size.lanes_mult is not None and not allow_scalable:
                raise AdlError(
                    "unsupported_effect",
                    location,
                    f"scalable state {name} is unavailable",
                    unsupported=True,
                )
            if not isinstance(values, dict):
                raise AdlError("state", location, "supply register values by name")
            regnames = {reg.name for reg in rf.regs}
            parsed["registers"][name] = {}
            for regname, raw in values.items():
                if regname not in regnames:
                    raise AdlError(
                        "state",
                        f"{location}.{regname}",
                        _unknown_register(rf, regname),
                    )
                value = _value(raw, f"{location}.{regname}", rf.reg_size.lanes_base)
                parsed["registers"][name][regname] = value
        if "pc" in state:
            parsed["pc"] = _value(state["pc"], f"{path}.pc", 64)
        return parsed

    def _load_state(self, machine: Machine, state: Any) -> int:
        values = self._parse_state(machine.arch, state, "initial_state")
        files = {rf.name: rf for rf in machine.arch.register_files}
        assignments: list[tuple[int, str, int, int, str]] = []
        for name, registers in values["registers"].items():
            rf = files[name]
            indices = {reg.name: i for i, reg in enumerate(rf.regs)}
            for regname, value in registers.items():
                path = f"initial_state.registers.{name}.{regname}"
                assignments.append(
                    (rf.reg_size.lanes_base, name, indices[regname], value, path)
                )
        # A low-bit view write clears the owner's high bits. Seed narrower views
        # first and then verify that every explicit value agrees with the result.
        assignments.sort()
        for _, name, index, value, _ in assignments:
            machine.regs[name][index] = value
        for _, name, index, value, register_path in assignments:
            if machine.regs[name][index] != value:
                raise AdlError(
                    "state", register_path, "register value conflicts with an alias"
                )
        return values.get("pc", 0)

    @staticmethod
    def _state(machine: Machine, pc: int) -> dict[str, Any]:
        return {
            "registers": {
                rf.name: [f"0x{v:x}" for v in machine.regs[rf.name]]
                for rf in machine.arch.register_files
            },
            "pc": f"0x{pc:x}",
        }
