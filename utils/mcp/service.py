"""Session-local ADL tool service and versioned MCP response policy."""

from __future__ import annotations

import hashlib
import gzip
import json
import secrets
from dataclasses import dataclass
from importlib.resources import files
from typing import Any

from lira.arch import Arch

from utils.adl import documentation
from utils.adl.native_adl import (
    KINDS,
    MAX_TEXT,
    Reservation,
    compose_text,
    combined_arch,
    issue,
    parse_arch,
    parse_fragment,
    validation_report,
)
from utils.adl.native_schema import NativeSchemaError, fragment_schema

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


@dataclass(frozen=True)
class Artifact:
    text: str
    arch: Arch
    digest: str


class AdlSession:
    """Own bounded immutable architecture artifacts for one connection.

    Instantiate once per MCP connection/process. All read methods create fresh
    machines and never mutate an artifact.
    """

    def __init__(self) -> None:
        self._artifacts: dict[str, Artifact] = {}
        self._retained_bytes = 0

    def close(self) -> None:
        self._artifacts.clear()
        self._retained_bytes = 0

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
            return {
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
                "max_text_bytes": MAX_TEXT,
                "max_response_bytes": MAX_RESPONSE_BYTES,
                "max_artifacts": MAX_ARTIFACTS,
                "max_retained_bytes": MAX_RETAINED_BYTES,
                "max_fragments": MAX_FRAGMENTS,
            },
            guidance={
                "workflow": "Use adl_describe to choose a pinned base and adl_open to retain it. Read individual documentation topics as needed. Submit an instruction fragment with adl_compose. Use adl_validate for a separate report.",
                "output": "Use adl_export for a downloadable YAML resource, or include_text=true to request raw text within the response limit.",
                "session": "Handles belong to this process. Identical text reuses a handle; adl_artifacts/adl_release manage capacity. Custom encodings are experimental relative to the base, not official Arm allocations.",
                "fragment": "One instruction per fragment; instructions, snippets and operations only. Retrieve schema.fragment and example.XUADD64. Encoding is derived; expected_encoding is an optional assertion. Legacy reservation is accepted.",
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
