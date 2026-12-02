"""Native ADL contract and stdio interoperability checks."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from utils.mcp import AdlSession

ROOT = Path(__file__).resolve().parents[2] / "adl"
BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()
ADD = (ROOT / "examples/XUADD64.yaml").read_text()
SEL = (ROOT / "examples/XBSEL64.yaml").read_text()
R_ADD = {"width": 32, "mask": 0xFFE0FC00, "value": 0x00200000}
R_SEL = {"width": 32, "mask": 0xFFE08000, "value": 0x00400000}


def _load(session: AdlSession) -> str:
    result = session.adl_load(BASE, "lira-yaml-v1")
    assert result["status"] == "passed", result["diagnostics"]
    assert result["architecture"]["digest"] == hashlib.sha256(BASE.encode()).hexdigest()
    return result["architecture"]["handle"]


def _fragments():
    return [
        {"instruction": "XUADD64", "fragment": ADD, "reservation": R_ADD},
        {"instruction": "XBSEL64", "fragment": SEL, "reservation": R_SEL},
    ]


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


@pytest.mark.parametrize(
    "fragment,code",
    [
        ("not: [valid", "malformed"),
        (ADD.replace("add_64", "missing_operation"), "reference"),
        (ADD.replace("1 64 sum = op add_64", "1 32 sum = op add_64"), "width"),
        (
            ADD.replace("1 64 vn = read X rn;", "1 64 vn = env mem_read_64 rn;"),
            "reference",
        ),
        (
            ADD + "\noperations:\n  - name: unknown_64\n    attributes: []\n"
            "    inputs: [64]\n    outputs: [64]\n    semantic_base: unknown\n",
            "unsupported_operation",
        ),
    ],
)
def test_invalid_fragment_diagnostics_and_no_artifact(fragment, code):
    session = AdlSession()
    base = _load(session)
    before = len(session._artifacts)
    result = session.adl_validate(base, fragment, R_ADD)
    assert result["status"] == "failed"
    assert any(d["code"] == code for d in result["diagnostics"]), result
    assert len(session._artifacts) == before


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
            "adl_validate",
            "adl_compose",
            "adl_artifacts",
            "adl_release",
            "adl_export",
        }
        assert not listed["adl_load"].annotations.read_only_hint
        assert not listed["adl_compose"].annotations.read_only_hint
        load_success = listed["adl_load"].output_schema["$defs"]["LoadSuccess"]
        compose_success = listed["adl_compose"].output_schema["$defs"]["ComposeSuccess"]
        assert "validation" not in load_success["properties"]
        assert "validation" in compose_success["required"]
        loaded = await client.call_tool(
            "adl_load", {"text": BASE, "format": "lira-yaml-v1"}
        )
        assert not loaded.is_error and loaded.structured_content["status"] == "passed"
        base = loaded.structured_content["architecture"]["handle"]
        rejected = await client.call_tool(
            "adl_validate",
            {
                "base": base,
                "fragment": ADD.replace("add_64", "bad_op"),
                "reservation": R_ADD,
            },
        )
        assert (
            not rejected.is_error and rejected.structured_content["status"] == "failed"
        )
        good = await client.call_tool(
            "adl_validate", {"base": base, "fragment": ADD, "reservation": R_ADD}
        )
        assert not good.is_error and good.structured_content["status"] == "passed"
        composed = await client.call_tool(
            "adl_compose", {"base": base, "fragments": _fragments()}
        )
        assert (
            not composed.is_error and composed.structured_content["status"] == "passed"
        )
        assert [
            item["instruction"] for item in composed.structured_content["validation"]
        ] == ["XUADD64", "XBSEL64"]
        handle = composed.structured_content["architecture"]["handle"]
