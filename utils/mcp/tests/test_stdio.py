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
