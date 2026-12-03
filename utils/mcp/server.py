"""Optional SDK 2 stdio transport for the native ADL service."""

from __future__ import annotations

import asyncio
import re
import sys
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from utils.adl import documentation

from . import models
from .service import BACKEND_VERSION, MAX_FRAGMENTS, MAX_TEXT, AdlError, AdlSession

# Allow a fully escaped maximum-size YAML input and a batch of raw fragments.
MAX_STDIO_LINE_BYTES = max(6, MAX_FRAGMENTS) * MAX_TEXT + 16 * 1024


def _validation_diagnostics(error: ValidationError, arguments: dict) -> list[dict]:
    """Remove union-branch implementation names and rejected values from errors."""
    diagnostics = {}
    numeric = {"greater_than_equal", "greater_than", "less_than_equal", "less_than"}
    for detail in error.errors(
        include_url=False, include_context=False, include_input=False
    ):
        node, path = arguments, ""
        components = detail["loc"]
        for index, component in enumerate(components):
            if (
                isinstance(component, int)
                and isinstance(node, list)
                and 0 <= component < len(node)
            ):
                path += f"[{component}]"
                node = node[component]
            elif isinstance(node, dict) and component in node:
                path += ("." if path else "") + str(component)
                node = node[component]
            elif index == len(components) - 1 and detail["type"] in (
                "missing",
                "extra_forbidden",
            ):
                path += ("." if path else "") + str(component)
        path = path or "arguments"
        record = {
            "code": "value" if detail["type"] in numeric else "argument",
            "location": path,
            "message": detail["msg"],
        }
        if path not in diagnostics or detail["type"] in numeric:
            diagnostics[path] = record
    return [
        record
        for path, record in diagnostics.items()
        if not any(
            other != path
            and (other.startswith(path + ".") or other.startswith(path + "["))
            for other in diagnostics
        )
    ]


def make_server(local: AdlSession) -> Any:
    """Register the discoverable ADL tools without coupling the service to MCP."""
    from mcp.server.mcpserver import MCPServer
    from mcp.server.lowlevel.helper_types import ReadResourceContents
    from mcp.server.mcpserver.exceptions import (
        ResourceNotFoundError,
        ToolError,
        UnexpectedToolError,
    )
    from mcp.types import ToolAnnotations

    class ArtifactServer(MCPServer):
        async def call_tool(self, name, arguments, context=None):
            try:
                return await super().call_tool(name, arguments, context)
            except ToolError as exc:
                if isinstance(exc, UnexpectedToolError):
                    raise
                if isinstance(exc.__cause__, ValidationError):
                    diagnostics = _validation_diagnostics(exc.__cause__, arguments)
                    if name == "adl_query":
                        for diagnostic in diagnostics:
                            location = diagnostic["location"]
                            if re.fullmatch(r"refs\[\d+\]\.kind", location):
                                diagnostic["message"] += ". " + documentation.QUERY_REFS
                            elif re.fullmatch(r"fields\[\d+\]", location):
                                diagnostic["message"] += (
                                    ". " + documentation.QUERY_SEMANTICS
                                )
                elif self._tool_manager.get_tool(name) is None:
                    diagnostics = [
                        {
                            "code": "argument",
                            "location": "tool",
                            "message": f"Unknown tool {name}",
                        }
                    ]
                else:
                    raise
                if name in ("adl_query", "adl_dependencies", "adl_explain_call"):
                    supplied = arguments or {}
                    payload = local.page_validation_failure(
                        supplied.get("architecture"),
                        supplied.get("max_bytes"),
                        diagnostics,
                    )
                else:
                    payload = local._reply("failed", diagnostics)
                return models.result(payload, models.Success)

        async def read_resource(self, uri, context):
            # The SDK template adapter wraps even async results in a synchronous
            # closure and dispatches that closure to a worker thread. Retained
            # text is already in memory; serve it directly on the event loop.
            match = re.fullmatch(
                r"adl://artifacts/([A-Za-z0-9_-]+)/architecture\.yaml", str(uri)
            )
            if match:
                try:
                    text = local.artifact_text(match.group(1))
                except AdlError as exc:
                    raise ResourceNotFoundError(str(exc)) from exc
                return [
                    ReadResourceContents(content=text, mime_type="application/yaml")
                ]
            result = re.fullmatch(
                r"adl://results/([0-9a-f]{64})/result\.json", str(uri)
            )
            if result:
                try:
                    text = local.result_text(result.group(1))
                except AdlError as exc:
                    raise ResourceNotFoundError(str(exc)) from exc
                return [
                    ReadResourceContents(content=text, mime_type="application/json")
                ]
            return await super().read_resource(uri, context)

    server = ArtifactServer(
        "lira-adl",
        version=BACKEND_VERSION,
        instructions=(
            "Use the supplied workspace handle directly. Without a handle, discover a base with adl_describe and open it by digest. "
            "Read adl_query(view='summary') for the bound architecture. "
            f"{documentation.ENCODING_WORKFLOW} "
            "Read the relevant grammar, effects and operation topics on demand; "
            "retrieve operations.<primitive_id> for individual details. "
            f"{documentation.QUERY_REFS} {documentation.QUERY_SEMANTICS} "
            "Use expand_dependencies for referenced helpers. "
            "adl_compose validates atomically; separate validation is optional. Encoding is derived from each fragment; "
            "expected_encoding is an optional assertion. Model validity, encoding checks "
            "and execution support are independent. Composition omits text and execution uses trace_mode=changes by default. "
            "adl_export returns a downloadable resource; include_text=true deliberately requests bounded raw YAML. "
            "Use adl_dependencies for closures/callers, adl_explain_call for argument provenance, adl_evaluate for pure helpers. "
            "Use adl_describe(topic='index') for documentation navigation and query fields=['documentation'] for entity explanations. "
            "Query, dependencies and explain_call accept max_bytes and cursor; resume with architecture/cursor and optional max_bytes only. "
            "Handles belong to this process. Release discarded candidates to reclaim capacity. "
            "Use adl_check_cases for expected state comparisons after composition. "
            "adl_decode does not execute. adl_execute consumes words in supplied order; PC writes do not select the next word. "
            "Validation findings have isError=false; invocation and response-size failures have isError=true."
        ),
    )

    read = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
    effect = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

    @server.tool(annotations=read, structured_output=True)
    async def adl_describe(
        topic: models.Name | None = None, architecture: models.Handle | None = None
    ) -> models.DescribeResponse:
        """Read the compact overview or one exact operations, grammar, effects, schema or example topic."""
        return models.result(
            local.adl_describe(topic, architecture), models.DescribeSuccess
        )

    @server.tool(annotations=effect, structured_output=True)
    async def adl_open(
        base_id: models.Name,
        expected_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")],
    ) -> models.OpenResponse:
        """Select a server-held pinned base. Obtain its ID and SHA-256 from adl_describe."""
        return models.result(
            local.adl_open(base_id, expected_digest),
            models.OpenSuccess,
            models.CapacityFailure,
        )

    @server.resource(
        "adl://artifacts/{architecture}/architecture.yaml", mime_type="application/yaml"
    )
    async def architecture_yaml(architecture: str) -> str:
        """Download exact native YAML for a retained artifact; handles expire on release."""
        return local.artifact_text(architecture)

    @server.resource("adl://results/{result}/result.json", mime_type="application/json")
    async def retrieval_json(result: str) -> str:
        """Exact retrieval result; expires on session close, eviction or parent release."""
        return local.result_text(result)

    @server.tool(annotations=effect, structured_output=True)
    async def adl_load(
        text: models.YamlText,
        format: Literal["lira-yaml-v1", "yaml"] = "lira-yaml-v1",
    ) -> models.LoadResponse:
        """Load immutable AArch64 YAML in this process; identical text reuses its handle."""
        return models.result(
            local.adl_load(text, format),
            models.LoadSuccess,
            models.CapacityFailure,
            findings=True,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_artifacts() -> models.ArtifactsResponse:
        """List retained handles, exact-text digests, sizes and remaining session capacity."""
        return models.result(local.adl_artifacts(), models.ArtifactsSuccess)

    @server.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=True,
            openWorldHint=False,
        ),
        structured_output=True,
    )
    async def adl_release(architecture: models.Handle) -> models.ReleaseResponse:
        """Release one handle to free capacity; repeating release succeeds with released=false."""
        return models.result(local.adl_release(architecture), models.ReleaseSuccess)

    @server.tool(annotations=read, structured_output=True)
    async def adl_export(
        architecture: models.Handle,
        include_text: Annotated[bool, Field(strict=True)] = False,
    ) -> models.ExportResponse:
        """Get a downloadable exact YAML resource; optionally request raw text within the fixed response limit."""
        return models.result(
            local.adl_export(architecture, include_text), models.ExportSuccess
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_inspect(
        architecture: models.Handle,
        instruction: (
            Annotated[
                str,
                Field(
                    strict=True,
                    min_length=1,
                    description="Filter by exact instruction name.",
                ),
            ]
            | None
        ) = None,
        offset: Annotated[
            int,
            Field(
                strict=True,
                ge=0,
                description="Instruction offset; use next_offset to fetch another page.",
            ),
        ] = 0,
        limit: Annotated[
            int,
            Field(
                strict=True,
                ge=1,
                le=200,
                description="Maximum instructions returned per page.",
            ),
        ] = 100,
    ) -> models.InspectResponse:
        """Discover register names, operand widths, constraints, encodings and static execution support."""
        return models.result(
            local.adl_inspect(architecture, instruction, offset, limit),
            models.InspectSuccess,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_query(
        architecture: models.Handle,
        kind: models.EntityKind = "instruction",
        name: models.Name | None = None,
        name_contains: models.Name | None = None,
        attributes: list[models.Name] | None = None,
        inputs: list[models.PositiveWidth] | None = None,
        outputs: list[models.PositiveWidth] | None = None,
        uses: models.EntityRef | None = None,
        transitive: bool = True,
        include_definition: bool = False,
        refs: (
            Annotated[
                list[models.EntityRef],
                Field(
                    min_length=1, max_length=200, description=documentation.QUERY_REFS
                ),
            ]
            | None
        ) = None,
        fields: Annotated[
            list[models.QueryField], Field(description=documentation.QUERY_SEMANTICS)
        ]
        | None = None,
        expand_dependencies: bool = False,
        offset: models.PageOffset = 0,
        limit: models.PageLimit = 50,
        max_bytes: models.ResponseBudget | None = None,
        cursor: models.Cursor | None = None,
        view: Literal["entities", "summary"] = "entities",
    ) -> models.QueryResponse:
        """Use view="summary" with an architecture handle to get its digest and counts.

        The default entity view finds definitions by name, attributes, signature
        or helper use. Discover names with kind and name_contains. Each exact
        refs item includes kind and name. Select definition for native semantic
        YAML, execution for support diagnostics, or documentation for explanations.
        Use offset and limit for pagination or max_bytes to budget both MCP
        representations while keeping items complete. Resume with architecture,
        cursor and optional max_bytes. Oversized items have exact JSON resources.
        """
        return models.result(
            local.adl_query(
                architecture,
                kind,
                name=name,
                name_contains=name_contains,
                attributes=attributes,
                inputs=inputs,
                outputs=outputs,
                uses=uses.model_dump() if uses is not None else None,
                transitive=transitive,
                include_definition=include_definition,
                refs=[ref.model_dump() for ref in refs] if refs is not None else None,
                fields=fields,
                expand_dependencies=expand_dependencies,
                offset=offset,
                limit=limit,
                max_bytes=max_bytes,
                cursor=cursor,
                view=view,
            ),
            models.QuerySuccess,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_dependencies(
        architecture: models.Handle,
        target: models.EntityRef | None = None,
        direction: Literal["dependencies", "callers"] = "dependencies",
        transitive: bool = True,
        offset: models.PageOffset = 0,
        limit: models.PageLimit = 50,
        max_bytes: models.ResponseBudget | None = None,
        cursor: models.Cursor | None = None,
    ) -> models.DependenciesResponse:
        """Trace helper dependencies or reverse callers with reference locations and shortest distances. Includes encoding helpers, tables, registers, and implicit FPU bindings. Missing referenced definitions have exists=false. Traversal terminates on cycles; pagination applies to the sorted closure."""
        return models.result(
            local.adl_dependencies(
                architecture,
                target.model_dump() if target is not None else None,
                direction=direction,
                transitive=transitive,
                offset=offset,
                limit=limit,
                max_bytes=max_bytes,
                cursor=cursor,
            ),
            models.DependenciesSuccess,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_explain_call(
        architecture: models.Handle,
        caller: models.SequenceRef | None = None,
        callee: models.CallableRef | None = None,
        offset: models.PageOffset = 0,
        limit: models.PageLimit = 50,
        max_bytes: models.ResponseBudget | None = None,
        cursor: models.Cursor | None = None,
    ) -> models.ExplainCallResponse:
        """Explain direct semantic calls in an instruction or snippet. Return positional arguments, widths, immediate origins (raw operands, inputs, constants or computed values), results and native statement locations. Roles are call-site evidence, not global semantic argument names. Encoding snippet calls are discoverable through adl_dependencies."""
        return models.result(
            local.adl_explain_call(
                architecture,
                caller.model_dump() if caller is not None else None,
                callee.model_dump() if callee is not None else None,
                offset=offset,
                limit=limit,
                max_bytes=max_bytes,
                cursor=cursor,
            ),
            models.ExplainCallSuccess,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_evaluate(
        architecture: models.Handle,
        target: models.HelperRef,
        inputs: Annotated[list[models.Scalar], Field(max_length=128)],
        enc_base: models.Word | None = None,
    ) -> models.EvaluateResponse:
        """Evaluate a loaded operation or snippet with positional inputs and no machine-state bindings. Supports state-free scalar helpers of 1..128 bits, integer tables and enc_base for encoding snippets. Preflights the full helper closure and bounds execution to 100000 native statements and 64 helper calls. Discover signatures with adl_query; multi-output results preserve port order."""
        return models.result(
            local.adl_evaluate(
                architecture,
                target.model_dump(),
                inputs,
                enc_base=enc_base,
            ),
            models.EvaluateSuccess,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_prepare_encoding(
        base: models.Handle,
        instruction: models.Name,
        fixed_bits: models.ReservationInput,
        operands: Annotated[list[models.OperandField], Field(max_length=32)],
        peers: (
            Annotated[list[models.ReservationInput], Field(max_length=8)] | None
        ) = None,
    ) -> models.PrepareResponse:
        """Generate the native instruction template and any missing encoder/decoder snippets in fragment. Supply ordered operands with name, lsb and width. Fill in the empty semantic body and compose the whole fragment."""
        return models.result(
            local.adl_prepare_encoding(
                base,
                instruction,
                fixed_bits.model_dump(),
                [f.model_dump() for f in operands],
                [p.model_dump() for p in peers or []],
            ),
            models.PrepareSuccess,
            findings=True,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_validate(
        base: models.Handle,
        fragment: models.YamlText,
        reservation: models.ReservationInput | None = None,
        expected_encoding: models.ReservationInput | None = None,
    ) -> models.ValidateResponse:
        """Validate a native candidate without retaining it."""
        return models.result(
            local.adl_validate(
                base,
                fragment,
                reservation.model_dump() if reservation is not None else None,
                expected_encoding=(
                    expected_encoding.model_dump()
                    if expected_encoding is not None
                    else None
                ),
            ),
            models.ValidateSuccess,
            models.ValidationFailure,
            findings=True,
        )

    @server.tool(annotations=effect, structured_output=True)
    async def adl_compose(
        base: models.Handle,
        fragments: Annotated[
            list[models.FragmentInput],
            Field(
                min_length=1,
                max_length=MAX_FRAGMENTS,
                description="Ordered native candidates; validated atomically against the base and earlier entries.",
            ),
        ],
        include_text: Annotated[
            bool,
            Field(
                strict=True,
                description="Include composed YAML within the fixed response limit; default false. Download later with adl_export.",
            ),
        ] = False,
    ) -> models.ComposeResponse:
        """Validate ordered candidates and retain an immutable architecture after all candidates pass. Supply fragments=[{"fragment": "<complete native YAML>"}], including the generated snippets from adl_prepare_encoding."""
        return models.result(
            local.adl_compose(
                base,
                [item.model_dump(exclude_none=True) for item in fragments],
                include_text,
            ),
            models.ComposeSuccess,
            models.CapacityFailure,
            findings=True,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_check_cases(
        architecture: models.Handle,
        cases: Annotated[
            list[models.CaseInput],
            Field(
                min_length=1, max_length=64, description=documentation.REGISTER_OPERANDS
            ),
        ],
    ) -> models.CasesResponse:
        """Check up to 64 steps across independent cases. Supply expected_trace[].changes for exact per-step changes. Check special register operands against a matching base instruction with nonzero physical state. Return a decoded trace on success or the first mismatch per case."""
        return models.result(
            local.adl_check_cases(
                architecture, [case.model_dump(exclude_unset=True) for case in cases]
            ),
            models.CasesSuccess,
            models.CasesFailure,
            findings=True,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_encode(
        architecture: models.Handle,
        instruction: Annotated[
            str,
            Field(
                strict=True,
                min_length=1,
                description="Exact instruction name from adl_query.",
            ),
        ],
        operands: Annotated[
            dict[str, models.Scalar],
            Field(
                description="Every raw operand field exactly once. Discover names and unsigned widths with adl_query(fields=['operands']).",
                examples=[{"Rm": 2, "Rn": 1, "Rd": 0}],
            ),
        ],
    ) -> models.EncodeResponse:
        """Encode raw instruction fields to an unsigned 32-bit hexadecimal word."""
        return models.result(
            local.adl_encode(architecture, instruction, operands), models.EncodeSuccess
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_decode(
        architecture: models.Handle, words: models.Words
    ) -> models.DecodeResponse:
        """Decode up to 64 words to instruction names and raw fields without executing semantics."""
        return models.result(
            local.adl_decode(architecture, words),
            models.DecodeSuccess,
            models.DecodeFailure,
        )

    @server.tool(annotations=read, structured_output=True)
    async def adl_execute(
        architecture: models.Handle,
        words: models.Words,
        initial_state: Annotated[
            models.MachineState | None,
            Field(
                description="Starting values for pc and named registers. Omitted values start at zero."
            ),
        ] = None,
        trace_mode: models.TraceMode = "changes",
    ) -> models.ExecuteResponse:
        """Execute words in supplied order in a fresh zeroed machine. Return trace_state and final_state; changes mode returns per-step changes and a final net diff from the initial state. Full mode returns snapshots; none returns an empty trace_state and a full final_state. PC writes update state, not word order."""
        return models.result(
            local.adl_execute(
                architecture,
                words,
                initial_state,
                trace_mode,
            ),
            models.ExecuteSuccess,
            models.ExecutionFailure,
        )

    # The SDK builds the top-level request model from each decorated signature.
    # Apply the same unknown-field policy as the nested request models.
    for tool in server._tool_manager.list_tools():
        arguments = tool.fn_metadata.arg_model
        arguments.model_config["extra"] = "forbid"
        arguments.model_rebuild(force=True)
        tool.parameters = arguments.model_json_schema(by_alias=True)
    return server


class _Input:
    """Async pipe lines without a blocking worker-thread stdin reader."""

    def __init__(self, reader: asyncio.StreamReader, output: _Output):
        self.reader = reader
        self.output = output

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        discarding = False
        while True:
            try:
                line = await self.reader.readuntil(b"\n")
            except asyncio.LimitOverrunError as exc:
                if not discarding:
                    await self.output.parse_error(
                        f"JSON-RPC line exceeds {MAX_STDIO_LINE_BYTES} bytes"
                    )
                    discarding = True
                await self.reader.readexactly(exc.consumed)
                continue
            except asyncio.IncompleteReadError as exc:
                if discarding or not exc.partial:
                    raise StopAsyncIteration from None
                line = exc.partial
            if discarding:
                discarding = False
                continue
            try:
                return line.decode("utf-8")
            except UnicodeDecodeError:
                await self.output.parse_error("JSON-RPC line must be UTF-8")


class _Output:
    async def write(self, text: str) -> None:
        sys.stdout.buffer.write(text.encode("utf-8"))

    async def flush(self) -> None:
        sys.stdout.buffer.flush()

    async def parse_error(self, message: str) -> None:
        from mcp.types import PARSE_ERROR, ErrorData, JSONRPCError

        error = JSONRPCError(
            jsonrpc="2.0", id=None, error=ErrorData(code=PARSE_ERROR, message=message)
        )
        await self.write(
            error.model_dump_json(by_alias=True, exclude_unset=True) + "\n"
        )
        await self.flush()


async def _serve() -> None:
    from mcp.server.stdio import stdio_server

    local = AdlSession()
    server = make_server(local)
    reader = asyncio.StreamReader(limit=MAX_STDIO_LINE_BYTES)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    output = _Output()
    try:
        async with stdio_server(stdin=_Input(reader, output), stdout=output) as (
            read,
            write,
        ):
            lowlevel = server._lowlevel_server
            await lowlevel.run(read, write, lowlevel.create_initialization_options())
    finally:
        transport.close()
        local.close()


def main() -> None:
    """Run the optional local stdio MCP server."""
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
