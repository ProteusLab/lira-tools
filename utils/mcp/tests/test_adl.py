"""Native ADL contract and stdio interoperability checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from utils.mcp import AdlSession

BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()


def test_describe_fixture():
    expected = json.loads(
        (Path(__file__).parent / "fixtures/describe.json").read_text()
    )
    assert AdlSession().adl_describe() == expected


def test_failed_load_has_no_partial_artifact():
    session = AdlSession()
    for text in (
        "garbage: [",
        BASE.replace("name: AArch64", "name: Other", 1),
        BASE + "\ninstructions: []\n",
        BASE.replace("operand_sizes:\n      - 1", "operand_sizes:\n      - -1"),
        BASE.replace("operand_sizes:\n      - 1", "operand_sizes:\n      - 1000000000"),
    ):
        assert session.adl_load(text)["status"] == "failed"
        assert len(session._artifacts) == 0


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_stdio_mcp_matches_native_and_domain_failure_is_not_tool_error():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "utils.mcp.server"]
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        listed = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(listed) == {
            "adl_describe",
            "adl_open",
            "adl_load",
            "adl_artifacts",
            "adl_release",
            "adl_export",
        }
        assert not listed["adl_load"].annotations.read_only_hint
        loaded = await client.call_tool(
            "adl_load", {"text": BASE, "format": "lira-yaml-v1"}
        )
        assert not loaded.is_error and loaded.structured_content["status"] == "passed"
        base = loaded.structured_content["architecture"]["handle"]
        exported = await client.call_tool("adl_export", {"architecture": base})
        assert exported.structured_content["architecture"]["handle"] == base
        uri = exported.structured_content["resource"]["uri"]
        assert (await client.read_resource(uri)).contents[0].text == BASE
