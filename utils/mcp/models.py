"""Discoverable MCP schemas. Imported only by the optional MCP transport."""

from __future__ import annotations

import json
from typing import Annotated, Any, Generic, Literal, TypeVar

from mcp.types import CallToolResult, ResourceLink, TextContent
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    model_validator,
)

from utils.adl.native_adl import MAX_TEXT


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


Name = Annotated[str, Field(strict=True, min_length=1)]


Handle = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        description="Opaque architecture handle returned by adl_open or adl_load in this server process.",
    ),
]
YamlText = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=MAX_TEXT,
        description="Native LIRA YAML text, at most 8 MiB of UTF-8; a path is not accepted.",
    ),
]


class Diagnostic(Model):
    code: str
    location: str = Field(
        description="Request-relative field path or native YAML semantic location."
    )
    message: str


class Usage(Model):
    artifacts: int
    max_artifacts: int
    retained_bytes: int
    max_retained_bytes: int


class Identity(Model):
    handle: str
    digest: str = Field(description="SHA-256 of the exact UTF-8 YAML text.")
    text: str | None = None


class ArtifactInfo(Model):
    handle: str
    digest: str
    text_bytes: int


class Envelope(Model):
    contract_version: Literal[1]
    backend_version: str
    diagnostics: list[Diagnostic]


class Retrieval(Model):
    tool: str
    arguments: dict[str, Any]
    uri: str | None = None


class Failure(Envelope):
    output_bytes: int | None = None
    max_response_bytes: int | None = None
    retrieval: Retrieval | None = None
    status: Literal["failed", "unsupported"]
    diagnostics: Annotated[list[Diagnostic], Field(min_length=1)]


class CapacityFailure(Failure):
    usage: Usage | None = None


class Success(Envelope):
    status: Literal["passed"]


class Capabilities(Model):
    max_text_bytes: int
    max_response_bytes: int
    max_artifacts: int
    max_retained_bytes: int


class BaseInfo(Model):
    base_id: str
    digest: str
    source_revision: str


class DocumentationIdentity(Model):
    name: str
    digest: str


class PrimitiveInstance(Model):
    id: str
    name: str
    inputs: list[int]
    outputs: list[int]


class DocumentationEntry(Model):
    topic: str
    summary: str
    related_topics: list[str]


class DocumentationTopic(Model):
    topic: str
    documentation_version: int
    source_revision: str
    documentation_base_revision: str
    source_hashes: dict[str, str]
    media_type: str
    path: str
    text: str
    architecture: DocumentationIdentity | None = None
    instances: list[PrimitiveInstance] | None = None
    summary: str | None = None
    related_topics: list[str] | None = None
    entries: list[DocumentationEntry] | None = None
    adaptations: list[str] | None = None


class DescribeSuccess(Success):
    source_revision: str | None = None
    formats: list[str] | None = None
    capabilities: Capabilities | None = None
    guidance: dict[str, str] | None = None
    examples: dict[str, str] | None = None
    bases: list[BaseInfo] | None = None
    topics: list[str] | None = None
    documentation: DocumentationTopic | None = None

    @model_validator(mode="after")
    def check_variant(self):
        overview = (
            self.source_revision,
            self.formats,
            self.capabilities,
            self.guidance,
            self.examples,
            self.bases,
            self.topics,
        )
        if self.documentation is None and any(value is None for value in overview):
            raise ValueError(
                "overview requires metadata, capabilities, topics and guidance"
            )
        if self.documentation is not None and any(
            value is not None for value in overview
        ):
            raise ValueError(
                "topic response must contain only the selected documentation"
            )
        return self


class LoadSuccess(Success):
    architecture: Identity
    usage: Usage


class OpenSuccess(LoadSuccess):
    base_id: str
    source_revision: str
    summary: dict[str, str | int]


class ArtifactResource(Model):
    uri: str
    name: str
    mime_type: Literal["application/yaml"]
    size: int


class ExportSuccess(Success):
    architecture: Identity
    resource: ArtifactResource


class ArtifactsSuccess(Success):
    artifacts: list[ArtifactInfo]
    usage: Usage


class ReleaseSuccess(Success):
    released: bool
    usage: Usage


T = TypeVar("T", bound=Success)
F = TypeVar("F", bound=Failure)


class Outcome(
    RootModel[Annotated[T | F, Field(discriminator="status")]], Generic[T, F]
):
    model_config = ConfigDict(json_schema_extra={"type": "object"})


DescribeResponse = Annotated[CallToolResult, Outcome[DescribeSuccess, Failure]]
OpenResponse = Annotated[CallToolResult, Outcome[OpenSuccess, CapacityFailure]]
LoadResponse = Annotated[CallToolResult, Outcome[LoadSuccess, CapacityFailure]]
ExportResponse = Annotated[CallToolResult, Outcome[ExportSuccess, Failure]]
ArtifactsResponse = Annotated[CallToolResult, Outcome[ArtifactsSuccess, Failure]]
ReleaseResponse = Annotated[CallToolResult, Outcome[ReleaseSuccess, Failure]]


def result(
    payload: dict,
    success: type[Success],
    failure: type[Failure] = Failure,
    *,
    findings: bool = False,
) -> CallToolResult:
    """Validate every response, including invocation failures marked isError."""
    Outcome[success, failure].model_validate(payload)
    invocation_failure = any(
        d["code"] in ("handle", "artifact_limit", "argument", "response_size")
        for d in payload["diagnostics"]
    )
    content = [TextContent(type="text", text=json.dumps(payload))]
    if payload["status"] == "passed" and "resource" in payload:
        resource = payload["resource"]
        content.append(
            ResourceLink(
                type="resource_link",
                uri=resource["uri"],
                name=resource["name"],
                mime_type=resource["mime_type"],
                size=resource["size"],
            )
        )
    return CallToolResult(
        content=content,
        structured_content=payload,
        is_error=payload["status"] != "passed" and (not findings or invocation_failure),
    )
