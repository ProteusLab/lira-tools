"""MCP stdio framing and input validation regressions."""

import json
import sys
from pathlib import Path

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import JSONRPCRequest

BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_stdio_recovers_recorded_writer_queries_from_public_guidance():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "utils.mcp.server"]
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as client,
    ):
        welcome = await client.initialize()
        assert "adl_prepare_encoding" in welcome.instructions
        listing = {item.name: item for item in (await client.list_tools()).tools}
        query = listing["adl_query"]
        refs = query.input_schema["properties"]["refs"]
        assert (
            "kind and name"
            in next(v for v in refs["anyOf"] if "items" in v)["description"]
        )
        assert "semantic" in query.description and "execution" in query.description
        assert "encoder/decoder" in listing["adl_prepare_encoding"].description
        assert "complete native YAML" in listing["adl_compose"].description
        loaded = await client.call_tool("adl_load", {"text": BASE})
        base = loaded.structured_content["architecture"]["handle"]

        async def lookup(**kwargs):
            result = await client.call_tool(
                "adl_query", {"architecture": base, **kwargs}
            )
            return result.structured_content

        bad_field = await lookup(
            kind="instruction",
            name_contains="UADD",
            fields=["encoding", "semantic"],
            limit=10,
        )
        diagnostic = bad_field["diagnostics"][0]
        assert diagnostic["location"] == "fields[1]"
        assert "fields=['definition']" in diagnostic["message"]
        assert (
            await lookup(
                kind="instruction",
                name_contains="UADD",
                fields=["encoding", "definition"],
                limit=10,
            )
        )["status"] == "passed"

        bad_ref = await lookup(kind="operation", refs=[{"name": "sub_64"}])
        diagnostic = bad_ref["diagnostics"][0]
        assert diagnostic["location"] == "refs[0].kind"
        assert '{"kind":"operation","name":"sub_64"}' in diagnostic["message"]
        encoder = "encode_5w5_10w5_15w6_0w5"
        ref = {"kind": "snippet", "name": encoder}
        missing = await lookup(refs=[ref], fields=["signatures"])
        assert "adl_prepare_encoding" in missing["diagnostics"][0]["message"]
        draft = await client.call_tool(
            "adl_prepare_encoding",
            {
                "base": base,
                "instruction": "SUBSH_ASR",
                "fixed_bits": {
                    "mask": "0xFFE00000",
                    "value": "0x00400000",
                    "width": 32,
                },
                "operands": [
                    {"lsb": 5, "name": "a", "width": 5},
                    {"lsb": 10, "name": "b", "width": 5},
                    {"lsb": 15, "name": "k", "width": 6},
                    {"lsb": 0, "name": "dst", "width": 5},
                ],
            },
        )
        fragment = draft.structured_content["fragment"]
        assert f"- name: {encoder}" in fragment
        composed = await client.call_tool(
            "adl_compose", {"base": base, "fragments": [{"fragment": fragment}]}
        )
        assert composed.structured_content["status"] == "passed", composed
        candidate = composed.structured_content["architecture"]["handle"]
        result = await client.call_tool(
            "adl_query", {"architecture": candidate, "refs": [ref]}
        )
        assert result.structured_content["items"][0]["name"] == encoder


@pytest.mark.anyio
@pytest.mark.parametrize("slot_name", ["sp", "reserved_slot"])
async def test_stdio_distinguishes_state_slot_names_from_encoded_operands(slot_name):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "utils.mcp.server"]
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        tools = {item.name: item for item in (await client.list_tools()).tools}
        case_schema = tools["adl_check_cases"].input_schema["properties"]["cases"]
        guidance = case_schema["description"]
        assert "fields=['definition']" in guidance
        assert "matching base instruction" in guidance
        described = await client.call_tool("adl_describe", {})
        assert described.structured_content["guidance"]["state"].endswith(guidance)
        text = BASE.replace("- name: sp\n", f"- name: {slot_name}\n")
        base = (await client.call_tool("adl_load", {"text": text})).structured_content[
            "architecture"
        ]["handle"]
        fragment = (Path(__file__).parents[2] / "adl/examples/XUADD64.yaml").read_text()
        candidate = (
            await client.call_tool(
                "adl_compose",
                {
                    "base": base,
                    "fragments": [{"fragment": fragment}],
                },
            )
        ).structured_content["architecture"]["handle"]
        case = {
            "id": "zero_operand",
            "steps": [
                {"instruction": "XUADD64", "operands": {"Rm": 31, "Rn": 0, "Rd": 0}}
            ],
            "expected_trace": [{"instruction": "XUADD64", "changes": {"pc": 4}}],
        }

        async def check(state_key):
            result = await client.call_tool(
                "adl_check_cases",
                {
                    "architecture": candidate,
                    "cases": [
                        {
                            **case,
                            "initial_state": {"registers": {"X": {state_key: 123}}},
                        },
                    ],
                },
            )
            return result.structured_content

        rejected = await check("x31")
        assert rejected["status"] == "failed"
        diagnostic = rejected["cases"][0]["diagnostics"][0]
        assert diagnostic["location"].endswith("initial_state.registers.X.x31")
        assert f"Slot 31 of X is named '{slot_name}'" in diagnostic["message"]
        assert "operand can still encode the numeric value 31" in diagnostic["message"]
        assert diagnostic["message"].endswith(guidance)
        queried = (
            await client.call_tool(
                "adl_query",
                {
                    "architecture": candidate,
                    "kind": "instruction",
                    "name": "XUADD64",
                    "fields": ["definition"],
                },
            )
        ).structured_content
        assert queried["status"] == "passed"
        assert "1 64 am = op select_64 zm zero vm;" in queried["items"][0]["definition"]
        assert (await check(slot_name))["status"] == "passed"
        for key in ("x32", "z31"):
            diagnostic = (await check(key))["cases"][0]["diagnostics"][0]
            assert "fields=['registers']" in diagnostic["message"]
            assert "Slot " not in diagnostic["message"]

        # A numbered register mapped to a different index invalidates the hint.
        mixed = await client.call_tool(
            "adl_load", {"text": text.replace("- name: x1\n", "- name: x40\n")}
        )
        mixed_result = await client.call_tool(
            "adl_execute",
            {
                "architecture": mixed.structured_content["architecture"]["handle"],
                "words": [0],
                "initial_state": {"registers": {"X": {"x31": 1}}},
            },
        )
        diagnostic = mixed_result.structured_content["diagnostics"][0]
        assert diagnostic["location"] == "initial_state.registers.X.x31"
        assert "fields=['registers']" in diagnostic["message"]
        assert "Slot " not in diagnostic["message"]


@pytest.mark.anyio
async def test_stdio_accepts_large_ascii_escaped_yaml(monkeypatch):
    dump_json = JSONRPCRequest.model_dump_json

    def dump_ascii(request, **kwargs):
        return dump_json(request, ensure_ascii=True, **kwargs)

    monkeypatch.setattr(JSONRPCRequest, "model_dump_json", dump_ascii)
    # Each character occupies two UTF-8 bytes but six bytes when ASCII-escaped.
    text = BASE + "\n# " + "é" * (3 * 1024 * 1024)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "utils.mcp.server"]
    )
    with anyio.fail_after(10):
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            result = await client.call_tool("adl_load", {"text": text})
            assert not result.is_error, result
            assert result.structured_content["usage"]["retained_bytes"] == len(
                text.encode("utf-8")
            )


@pytest.mark.anyio
async def test_stdio_download_uses_utf8_and_include_text_requires_boolean():
    text = BASE + "\n# résumé\n"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "utils.mcp.server"],
        env={"PYTHONIOENCODING": "ascii"},
    )
    with anyio.fail_after(10):
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            result = await client.call_tool("adl_load", {"text": text})
            handle = result.structured_content["architecture"]["handle"]
            invalid = await client.call_tool(
                "adl_export", {"architecture": handle, "include_text": "true"}
            )
            assert invalid.is_error
            diagnostic = invalid.structured_content["diagnostics"][0]
            assert (diagnostic["code"], diagnostic["location"]) == (
                "argument",
                "include_text",
            )
            exported = await client.call_tool("adl_export", {"architecture": handle})
            uri = exported.structured_content["resource"]["uri"]
            assert (await client.read_resource(uri)).contents[0].text == text


@pytest.mark.anyio
async def test_stdio_resumes_after_rejecting_an_oversized_frame():
    # Exercise frame rejection without sending tens of megabytes.
    command = [
        sys.executable,
        "-c",
        "from utils.mcp import server; server.MAX_STDIO_LINE_BYTES = 4096; server.main()",
    ]
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "frame-regression", "version": "1"},
        },
    }
    with anyio.fail_after(10):
        async with await anyio.open_process(command) as process:
            output = BufferedByteReceiveStream(process.stdout)
            await process.stdin.send(
                b" " * (64 * 1024) + json.dumps(initialize).encode() + b"\n"
            )
            rejected = json.loads(await output.receive_until(b"\n", 4096))
            assert rejected["id"] is None
            assert rejected["error"]["code"] == -32700

            await process.stdin.send(b"\xff\n")
            invalid = json.loads(await output.receive_until(b"\n", 4096))
            assert invalid["id"] is None
            assert invalid["error"]["code"] == -32700

            initialize["id"] = 2
            await process.stdin.send(json.dumps(initialize).encode() + b"\n")
            response = json.loads(await output.receive_until(b"\n", 4096))
            assert response["id"] == 2
            assert response["result"]["serverInfo"]["name"] == "lira-adl"
