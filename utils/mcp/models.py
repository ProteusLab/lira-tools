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
    with_config,
)
from typing_extensions import TypedDict

from utils.adl.native_adl import MAX_TEXT

from .retrieval import MIN_RESPONSE_BUDGET
from .service import MAX_FRAGMENTS


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


EntityKind = Literal[
    "instruction",
    "operation",
    "snippet",
    "float_operation",
    "register_file",
    "environment",
    "table",
    "system_register",
]
Name = Annotated[str, Field(strict=True, min_length=1)]
PositiveWidth = Annotated[int, Field(strict=True, ge=1)]
PageOffset = Annotated[int, Field(strict=True, ge=0)]
PageLimit = Annotated[int, Field(strict=True, ge=1, le=200)]
ResponseBudget = Annotated[
    int,
    Field(
        strict=True,
        ge=MIN_RESPONSE_BUDGET,
        le=256 * 1024,
        description="Byte budget for the serialized MCP result including text and structured content. Items remain complete; oversized items use exact JSON resources.",
    ),
]
Cursor = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        description="Opaque continuation from the same tool and architecture. Resume with architecture, cursor and optional max_bytes only.",
    ),
]


class EntityRef(Model):
    kind: EntityKind
    name: Name


class SequenceRef(EntityRef):
    kind: Literal["instruction", "snippet"]


class CallableRef(EntityRef):
    kind: Literal["operation", "float_operation", "environment"]


class HelperRef(EntityRef):
    kind: Literal["operation", "snippet"]


NumberText = Annotated[
    str,
    Field(
        strict=True,
        pattern=r"^(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|0|[1-9][0-9]*)$",
    ),
]
Scalar = Annotated[int, Field(strict=True, ge=0)] | NumberText
Hex = Annotated[str, Field(pattern=r"^0x[0-9a-f]+$")]
Handle = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        description="Opaque architecture handle returned by adl_open, adl_load or adl_compose in this server process.",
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
Word = Annotated[int, Field(strict=True, ge=0, le=0xFFFFFFFF)] | NumberText
Words = Annotated[
    list[Word],
    Field(
        min_length=1,
        max_length=64,
        description="Unsigned 32-bit words as integers or hexadecimal strings, in supplied order.",
        examples=[["0x00200000"]],
    ),
]
TraceMode = Literal["none", "changes", "full"]


class ReservationInput(Model):
    width: Literal[32, "32"] = Field(
        description="Encoded instruction width; only 32 is supported."
    )
    mask: Scalar = Field(
        description="Nonzero 32-bit mask of fixed bits.", examples=["0xffe0fc00"]
    )
    value: Scalar = Field(
        description="Fixed bit values; no bits may be set outside mask.",
        examples=["0x00200000"],
    )


class FragmentInput(Model):
    fragment: YamlText
    expected_encoding: ReservationInput | None = None
    reservation: ReservationInput | None = Field(
        default=None,
        description="Compatibility alias for expected_encoding; do not supply both.",
    )
    instruction: Annotated[str, Field(strict=True, min_length=1)] | None = Field(
        default=None,
        description="Optional assertion of the instruction name defined by this fragment.",
    )


class OperandField(Model):
    name: Name
    lsb: Annotated[int, Field(strict=True, ge=0, le=31)]
    width: Annotated[int, Field(strict=True, ge=1, le=32)]


@with_config(ConfigDict(extra="forbid"))
class MachineState(TypedDict, total=False):
    pc: Scalar
    registers: dict[str, dict[str, Scalar]]


class CaseStep(Model):
    instruction: Name
    operands: dict[str, Scalar]


class ExpectedStep(Model):
    instruction: Name
    changes: MachineState = Field(
        description="Exact differences from the preceding state. Supply new values for each changed register and pc. Use {} when nothing changes."
    )


class CaseInput(Model):
    id: Name
    steps: Annotated[list[CaseStep], Field(min_length=1, max_length=64)]
    initial_state: MachineState = Field(
        description="Starting values for pc and named registers. Omitted values start at zero."
    )
    expected_trace: Annotated[list[ExpectedStep], Field(min_length=1, max_length=64)]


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


class FullState(Model):
    registers: dict[str, list[Hex]]
    pc: Hex


class StateChanges(Model):
    registers: dict[str, dict[str, Hex]]
    pc: Hex | None = None


class DecodedWord(Model):
    step: int = Field(description="Zero-based index in the supplied words.")
    instruction: str
    operands: dict[str, Hex]
    word: Hex


class FullTraceStep(DecodedWord):
    state: FullState


class ChangedTraceStep(DecodedWord):
    changes: StateChanges


TraceStep = FullTraceStep | ChangedTraceStep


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


class ValidationFailure(Failure):
    base_digest: str | None = None
    fragment_digest: str | None = None
    source_revision: str | None = None
    reservation: ReservationInput | None = None
    encoding: ReservationInput | None = None
    model_validity: CheckResult | None = None
    encoding_checks: EncodingCheck | None = None
    execution_support: ExecutionSupport | None = None


class DecodeFailure(Failure):
    decoded: list[DecodedWord] | None = None
    failed_step: int | None = None


class ExecutionFailure(Failure):
    trace_state: list[TraceStep] | None = None
    final_state: FullState | StateChanges | None = None
    completed_steps: int | None = None
    failed_step: int | None = None


class Success(Envelope):
    status: Literal["passed"]


class Capabilities(Model):
    encoded_widths: list[int]
    scalar_integer: bool
    max_steps: int
    max_text_bytes: int
    max_response_bytes: int
    max_artifacts: int
    max_retained_bytes: int
    max_fragments: int
    max_inspect_limit: int
    trace_modes: list[TraceMode]
    decode_without_execution: bool
    definition_kinds: list[EntityKind]
    helper_evaluation: bool
    max_native_statements: int
    supported_statements: list[str]
    unsupported: list[str]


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


class RegisterFileInfo(Model):
    name: str
    width: int
    count: int
    scalable: bool
    registers: list[str]
    attributes: list[str]


class OperandInterpretation(Model):
    kind: Literal["register", "pc_relative_offset"]
    signed: bool | None = None
    scale: int | None = None
    pc_basis: Literal["instruction_address"] | None = None
    register_file: str | None = None
    register_31: Literal["zero", "sp"] | None = None


class OperandInfo(Model):
    name: str
    width: int
    minimum: int
    maximum: int
    interpretation: OperandInterpretation | None = Field(
        default=None,
        description="Documented semantic interpretation; null means unavailable. Raw operands remain unsigned encoding fields.",
    )


class ConstraintInfo(Model):
    name: str
    text: str


class Constraints(Model):
    encode: ConstraintInfo | None
    decode: ConstraintInfo | None


class ExecutionSupport(Model):
    supported: bool = Field(
        description="Static check of semantics and reachable helpers; runtime operand validity is checked during execution."
    )
    diagnostics: list[Diagnostic]


class InstructionInfo(Model):
    instruction: str
    width: int
    mask: int
    value: int
    operands: list[OperandInfo]
    constraints: Constraints
    execution: ExecutionSupport


class InspectSuccess(Success):
    base_digest: str
    state: list[RegisterFileInfo]
    encodings: list[InstructionInfo]
    supported_operations: list[str]
    total: int
    offset: int
    next_offset: int | None


class Signature(Model):
    inputs: list[int]
    outputs: list[int]


class SignatureInfo(Signature):
    source: Literal["declared", "call_site", "body"]
    location: str
    call_sites: int | None = Field(
        default=None,
        description="Number of native caller contexts sharing this signature; location identifies the first.",
    )


QueryField = Literal[
    "attributes",
    "signatures",
    "signature_diagnostics",
    "definition",
    "operands",
    "encoding",
    "registers",
    "execution",
    "documentation",
]


class NativeEncoding(Model):
    encoded_size: int
    const_mask: int
    const_encoding_part: int
    encode: str
    decode: list[str]
    constraint_encode: str
    constraint_decode: str


class RegisterSelection(Model):
    width: int
    scalable: bool
    names: list[str]


class EntityDocumentation(Model):
    available: bool
    summary: str | None = None
    input_roles: list[str] | None = None
    role_source: Literal["declared", "unknown"]
    effects: list[str] | None = None
    topics: list[str]


class DefinitionInfo(EntityRef):
    attributes: list[str] | None = None
    signatures: list[SignatureInfo] | None = None
    signature_diagnostics: list[Diagnostic] | None = None
    definition: str | None = Field(
        default=None,
        description="Complete native YAML for this entity, included only on request.",
    )
    operands: list[OperandInfo] | None = None
    encoding: NativeEncoding | None = None
    registers: RegisterSelection | None = None
    execution: ExecutionSupport | None = None
    documentation: EntityDocumentation | None = None


class Omission(Model):
    reason: Literal["page_budget", "page_limit"]
    message: str


class PagedSuccess(Success):
    base_digest: str
    total: int
    offset: int
    next_offset: int | None
    next_cursor: str | None = None
    omissions: list[Omission] | None = None


class ArchitectureSummary(Model):
    name: str
    instructions: int
    operations: int
    snippets: int
    register_files: dict[str, int] = Field(
        description="Register file names mapped to the number of registers in each file."
    )


class QuerySuccess(PagedSuccess):
    summary: ArchitectureSummary | None = Field(
        default=None, description='Architecture counts returned by view="summary".'
    )
    items: list[DefinitionInfo]


class ReferenceEdge(Model):
    source: EntityRef
    target: EntityRef
    location: str
    relation: str


class RelatedEntity(EntityRef):
    exists: bool
    distance: int
    via: list[ReferenceEdge]


class DependenciesSuccess(PagedSuccess):
    target: EntityRef
    direction: Literal["dependencies", "callers"]
    transitive: bool
    items: list[RelatedEntity]


class ShapeInfo(Model):
    lanes_base: int
    lanes_mult: str | None


class ValueOrigin(Model):
    kind: Literal[
        "operand", "input", "constant", "dynamic_constant", "computed", "undefined"
    ]
    name: str | None = None
    index: int | None = None
    constant: str | None = None
    statement: int | None = None
    inputs: list[str] | None = None


class CallArgument(Model):
    position: int
    value: str
    width: int | None
    origin: ValueOrigin


class CallResult(Model):
    position: int
    value: str
    width: int


class CallSite(Model):
    location: str
    statement: int
    statement_kind: str
    shape: ShapeInfo
    condition: str | None
    arguments: list[CallArgument]
    results: list[CallResult]


class ExplainCallSuccess(PagedSuccess):
    caller: SequenceRef
    callee: CallableRef
    callee_exists: bool
    items: list[CallSite]


class EvaluateSuccess(Success):
    base_digest: str
    target: HelperRef
    inputs: list[Hex]
    outputs: list[Hex]
    signature: Signature
    statements_executed: int


class CheckResult(Model):
    status: Literal["passed", "failed", "not_checked", "inconclusive"]
    diagnostics: list[Diagnostic]


class EncodingCheck(CheckResult):
    samples: int
    accepted_samples: int


class FragmentValidation(Model):
    instruction: str
    encoding: ReservationInput
    model_validity: CheckResult
    encoding_checks: EncodingCheck
    execution_support: ExecutionSupport


class ComposeSuccess(LoadSuccess):
    validation: Annotated[
        list[FragmentValidation], Field(min_length=1, max_length=MAX_FRAGMENTS)
    ]


class ValidateSuccess(Success):
    base_digest: str
    fragment_digest: str
    reservation: ReservationInput = Field(
        description="Compatibility alias for encoding."
    )
    encoding: ReservationInput
    source_revision: str
    model_validity: CheckResult
    encoding_checks: EncodingCheck
    execution_support: ExecutionSupport


class PrepareSuccess(Success):
    base_digest: str
    fragment: str
    encoding: ReservationInput


class Mismatch(DecodedWord):
    field: str
    observed: str
    expected: str


class CaseReport(Model):
    id: str
    status: Literal["passed", "failed", "unsupported"]
    completed_steps: int = Field(
        description="Number of executed steps, including the step with a state mismatch."
    )
    trace_state: list[ChangedTraceStep] | None = Field(
        default=None,
        description="Decoded instructions and observed per-step changes for a passing case.",
    )
    mismatch: Mismatch | None = None
    diagnostics: list[Diagnostic] | None = None


class CasesSuccess(Success):
    cases: list[CaseReport]
    candidate_digest: str


class CasesFailure(Failure):
    cases: list[CaseReport] | None = None
    candidate_digest: str | None = None


class EncodeSuccess(Success):
    word: Hex


class DecodeSuccess(Success):
    decoded: list[DecodedWord]


class ExecuteSuccess(Success):
    trace_state: list[TraceStep] = Field(
        description="Per-step full states, changes from the preceding state, or an empty list, selected by trace_mode."
    )
    final_state: FullState | StateChanges = Field(
        description="Net changes from the initial state in changes mode; otherwise the complete final state."
    )
    completed_steps: int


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
InspectResponse = Annotated[CallToolResult, Outcome[InspectSuccess, Failure]]
QueryResponse = Annotated[CallToolResult, Outcome[QuerySuccess, Failure]]
PrepareResponse = Annotated[CallToolResult, Outcome[PrepareSuccess, Failure]]
CasesResponse = Annotated[CallToolResult, Outcome[CasesSuccess, CasesFailure]]
DependenciesResponse = Annotated[CallToolResult, Outcome[DependenciesSuccess, Failure]]
ExplainCallResponse = Annotated[CallToolResult, Outcome[ExplainCallSuccess, Failure]]
EvaluateResponse = Annotated[CallToolResult, Outcome[EvaluateSuccess, Failure]]
ValidateResponse = Annotated[
    CallToolResult, Outcome[ValidateSuccess, ValidationFailure]
]
ComposeResponse = Annotated[CallToolResult, Outcome[ComposeSuccess, CapacityFailure]]
EncodeResponse = Annotated[CallToolResult, Outcome[EncodeSuccess, Failure]]
DecodeResponse = Annotated[CallToolResult, Outcome[DecodeSuccess, DecodeFailure]]
ExecuteResponse = Annotated[CallToolResult, Outcome[ExecuteSuccess, ExecutionFailure]]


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
