"""Native ADL contract and stdio interoperability checks."""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from interpreter import Machine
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


def _compose(session: AdlSession, base: str) -> str:
    result = session.adl_compose(base, _fragments(), include_text=True)
    assert result["status"] == "passed", result["diagnostics"]
    native = result["architecture"]
    assert native["digest"] == hashlib.sha256(native["text"].encode()).hexdigest()
    assert session.adl_load(native["text"])["status"] == "passed"
    return native["handle"]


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


def test_fixed_pair_compose_encode_execute_and_fresh_state():
    session = AdlSession()
    base = _load(session)
    assert len(session.adl_inspect(base)["encodings"]) == 1
    for fragment, reservation in ((ADD, R_ADD), (SEL, R_SEL)):
        result = session.adl_validate(base, fragment, reservation)
        assert result["status"] == "passed", result["diagnostics"]
        assert result["base_digest"] == hashlib.sha256(BASE.encode()).hexdigest()
        assert (
            result["fragment_digest"] == hashlib.sha256(fragment.encode()).hexdigest()
        )
    combined = _compose(session, base)
    add = session.adl_encode(combined, "XUADD64", {"Rm": 2, "Rn": 1, "Rd": 0})
    sel = session.adl_encode(combined, "XBSEL64", {"Ra": 3, "Rm": 2, "Rn": 0, "Rd": 4})
    assert add["status"] == sel["status"] == "passed"
    initial = {
        "registers": {
            "X": {
                "x1": "0xffffffffffffffff",
                "x2": "0x1",
                "x3": "0xffffffffffffffff",
                "sp": "0x1234",
            }
        },
        "pc": "0xfffffffffffffff8",
    }
    result = session.adl_execute(
        combined, [add["word"], sel["word"]], initial, trace_mode="full"
    )
    assert result["status"] == "passed", result["diagnostics"]
    first, second = result["trace_state"]
    assert first["instruction"] == "XUADD64"
    assert first["state"]["registers"]["X"][0] == "0xffffffffffffffff"
    assert first["state"]["pc"] == "0xfffffffffffffffc"
    assert second["instruction"] == "XBSEL64"
    assert second["state"]["registers"]["X"][4] == "0xffffffffffffffff"
    assert second["state"]["registers"]["X"][31] == "0x1234"
    assert second["state"]["pc"] == "0x0"
    again = session.adl_execute(combined, [add["word"]], {}, trace_mode="full")
    assert again["status"] == "passed"
    assert again["trace_state"][0]["state"]["registers"]["X"][0] == "0x0"


def test_alias_sources_xzr_and_destination_sp():
    session = AdlSession()
    combined = _compose(session, _load(session))
    # Rd aliases both sources; all reads use the old value.
    word = session.adl_encode(combined, "XUADD64", {"Rm": 0, "Rn": 0, "Rd": 0})["word"]
    trace = session.adl_execute(
        combined, [word], {"registers": {"X": {"x0": "0x7"}}}, trace_mode="full"
    )["trace_state"]
    assert trace[0]["state"]["registers"]["X"][0] == "0xe"
    # Register 31 reads as zero and drops writes while SP storage survives.
    word = session.adl_encode(combined, "XUADD64", {"Rm": 31, "Rn": 0, "Rd": 31})[
        "word"
    ]
    result = session.adl_execute(
        combined,
        [word],
        {"registers": {"X": {"x0": "0x5", "sp": "0xabc"}}},
        trace_mode="full",
    )
    assert result["trace_state"][0]["state"]["registers"]["X"][31] == "0xabc"
    word = session.adl_encode(
        combined, "XBSEL64", {"Ra": 31, "Rm": 0, "Rn": 1, "Rd": 0}
    )["word"]
    result = session.adl_execute(
        combined,
        [word],
        {"registers": {"X": {"x0": "0xa", "x1": "0xf", "sp": "0xabc"}}},
        trace_mode="full",
    )
    assert result["trace_state"][0]["state"]["registers"]["X"][0] == "0xa"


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


def test_collision_conflict_cycle_and_failed_compose_are_atomic():
    session = AdlSession()
    base = _load(session)
    old = session.adl_inspect(base)["encodings"][0]
    collision = {"width": old["width"], "mask": old["mask"], "value": old["value"]}
    candidate = ADD.replace("2097152", str(old["value"])).replace(
        "4292934656", str(old["mask"])
    )
    result = session.adl_validate(base, candidate, collision)
    assert any(d["code"] == "encoding_collision" for d in result["diagnostics"])
    same = session.adl_compose(
        base,
        [
            _fragments()[0],
            {"instruction": "XBSEL64", "fragment": SEL, "reservation": R_ADD},
        ],
    )
    assert same["status"] == "failed"
    assert len(session._artifacts) == 1
    conflict = (
        ADD
        + "\noperations:\n  - name: add_64\n    attributes: []\n    inputs: [64, 64]\n    outputs: [64]\n    semantic_base: sub\n"
    )
    result = session.adl_validate(base, conflict, R_ADD)
    assert any(d["code"] == "helper_conflict" for d in result["diagnostics"])
    cycle = (
        ADD + "\noperations:\n"
        "  - name: loop\n    attributes: []\n    inputs: [64]\n    outputs: [64]\n"
        "    semantic_func: loop_sn\n"
        "snippets:\n  - name: loop_sn\n    seq: |\n"
        "      1 64 x = input 0;\n      1 64 y = op loop x;\n"
        "      1 = output 0 y;\n"
    )
    result = session.adl_validate(base, cycle, R_ADD)
    assert any(d["code"] == "helper_cycle" for d in result["diagnostics"])


def test_native_encoding_constraints_reject_invalid_operands_and_words():
    fragment = ADD.replace(
        "constraint_decode: ''", "constraint_decode: nonzero_rm_word"
    ).replace("constraint_encode: ''", "constraint_encode: nonzero_rm_fields")
    fragment += """
operations:
  - name: not_1
    attributes: []
    inputs: [1]
    outputs: [1]
    semantic_base: not
snippets:
  - name: nonzero_rm_fields
    seq: |
      1 5 rm = input 0;
      1 5 zero = const 0;
      1 1 equal = op eq_5 rm zero;
      1 1 valid = op not_1 equal;
      1 = output 0 valid;
  - name: nonzero_rm_word
    seq: |
      1 32 word = input 0;
      1 32 shift = const 16;
      1 32 high = op lsr_32 word shift;
      1 5 rm = op extract_low_32_to_5 high;
      1 5 zero = const 0;
      1 1 equal = op eq_5 rm zero;
      1 1 valid = op not_1 equal;
      1 = output 0 valid;
"""
    session = AdlSession()
    base = _load(session)
    checked = session.adl_validate(base, fragment, R_ADD)
    assert checked["status"] == "passed", checked["diagnostics"]
    composed = session.adl_compose(
        base, [{"instruction": "XUADD64", "fragment": fragment, "reservation": R_ADD}]
    )
    assert composed["status"] == "passed", composed["diagnostics"]
    handle = composed["architecture"]["handle"]
    assert (
        session.adl_encode(handle, "XUADD64", {"Rm": 0, "Rn": 1, "Rd": 2})["status"]
        == "failed"
    )
    assert (
        session.adl_execute(handle, ["0x00200022"], {}, trace_mode="full")["status"]
        == "failed"
    )
    assert (
        session.adl_encode(handle, "XUADD64", {"Rm": 1, "Rn": 1, "Rd": 2})["status"]
        == "passed"
    )


def test_decode_missing_ambiguous_bounds_and_isolation():
    session = AdlSession()
    base = _load(session)
    combined = _compose(session, base)
    assert (
        session.adl_execute(combined, ["0xffffffff"], {}, trace_mode="full")["status"]
        == "failed"
    )
    assert (
        session.adl_encode(combined, "XUADD64", {"Rm": 32, "Rn": 0, "Rd": 0})["status"]
        == "failed"
    )
    assert (
        session.adl_execute(combined, ["0x200000"] * 65, {}, trace_mode="full")[
            "status"
        ]
        == "failed"
    )
    assert (
        session.adl_execute(combined, ["0x200000"], {"memory": {}}, trace_mode="full")[
            "status"
        ]
        == "unsupported"
    )
    candidate = next(
        ins for ins in session._get(combined).arch.instructions if ins.name == "XUADD64"
    )
    other = AdlSession()
    assert other.adl_inspect(combined)["status"] == "failed"
    session.close()
    assert session.adl_inspect(base)["status"] == "failed"
    # Explicitly exercise the unique decoder on a malformed architecture.
    arch = session.adl_load(BASE)["architecture"]["handle"]
    native = session._get(arch).arch
    arch = replace(
        native, instructions=[candidate, replace(candidate, name="duplicate_encoding")]
    )
    machine = Machine(arch)
    with pytest.raises(ValueError, match="ambiguous decode"):
        machine.decode_word(0x200000)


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
            "adl_check_cases",
            "adl_prepare_encoding",
            "adl_describe",
            "adl_open",
            "adl_load",
            "adl_inspect",
            "adl_validate",
            "adl_compose",
            "adl_encode",
            "adl_execute",
            "adl_decode",
            "adl_artifacts",
            "adl_release",
            "adl_export",
            "adl_query",
            "adl_dependencies",
            "adl_explain_call",
            "adl_evaluate",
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
        assert listed["adl_prepare_encoding"].annotations.read_only_hint
        assert listed["adl_check_cases"].annotations.read_only_hint
        fixed_bits = {"width": 32, "mask": 0xFFFFFFFF, "value": 1}
        prepare_args = {
            "base": base,
            "instruction": "FIXED",
            "fixed_bits": fixed_bits,
            "operands": [],
        }
        collision = await client.call_tool(
            "adl_prepare_encoding", {**prepare_args, "peers": [fixed_bits]}
        )
        assert not collision.is_error
        assert collision.structured_content["status"] == "failed"
        diagnostic = collision.structured_content["diagnostics"][0]
        assert diagnostic["code"] == "encoding_collision"
        draft = await client.call_tool("adl_prepare_encoding", prepare_args)
        assert not draft.is_error and draft.structured_content["status"] == "passed"
        assert draft.structured_content["encoding"] == fixed_bits
        assert (
            draft.structured_content["base_digest"]
            == loaded.structured_content["architecture"]["digest"]
        )
        fixed = await client.call_tool(
            "adl_compose",
            {
                "base": base,
                "fragments": [{"fragment": draft.structured_content["fragment"]}],
            },
        )
        assert not fixed.is_error and fixed.structured_content["status"] == "passed"
        fixed_handle = fixed.structured_content["architecture"]["handle"]
        fixed_word = await client.call_tool(
            "adl_encode",
            {"architecture": fixed_handle, "instruction": "FIXED", "operands": {}},
        )
        assert not fixed_word.is_error
        assert fixed_word.structured_content["word"] == "0x00000001"
        case = {
            "id": "pc",
            "initial_state": {"pc": 4},
            "steps": [{"instruction": "FIXED", "operands": {}}],
            "expected_trace": [{"instruction": "FIXED", "changes": {"pc": 12}}],
        }
        checked = await client.call_tool(
            "adl_check_cases", {"architecture": fixed_handle, "cases": [case]}
        )
        assert not checked.is_error
        mismatch = checked.structured_content["cases"][0]["mismatch"]
        assert (mismatch["field"], mismatch["observed"], mismatch["expected"]) == (
            "pc",
            "0x8",
            "0xc",
        )
        case_schema = Draft202012Validator(listed["adl_check_cases"].input_schema)
        for fields, valid in [
            ({"changes": {"pc": 8}}, True),
            ({"state": {"pc": 8}}, False),
            ({"changes": {"PC": 8}}, False),
            ({"changes": {"X": {"x0": 1}}}, False),
            ({"changes": {"registers": {"X": [1]}}}, False),
            ({"state": {"pc": 8}, "changes": {"pc": 8}}, False),
            ({}, False),
        ]:
            case["expected_trace"] = [{"instruction": "FIXED", **fields}]
            args = {"architecture": fixed_handle, "cases": [case]}
            assert case_schema.is_valid(args) == valid
            result = await client.call_tool("adl_check_cases", args)
            if valid:
                assert (
                    not result.is_error
                    and result.structured_content["status"] == "passed"
                )
                row = result.structured_content["cases"][0]
                assert row["trace_state"] == [
                    {
                        "step": 0,
                        "word": "0x00000001",
                        "instruction": "FIXED",
                        "operands": {},
                        "changes": {"registers": {}, "pc": "0x8"},
                    }
                ]
            else:
                assert result.is_error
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
        encoded = await client.call_tool(
            "adl_encode",
            {
                "architecture": handle,
                "instruction": "XUADD64",
                "operands": {"Rm": 0, "Rn": 0, "Rd": 0},
            },
        )
        executed = await client.call_tool(
            "adl_execute",
            {
                "architecture": handle,
                "words": [encoded.structured_content["word"]],
                "initial_state": {"registers": {"X": {"x0": "0x2"}}},
                "trace_mode": "full",
            },
        )
        assert (
            not executed.is_error and executed.structured_content["status"] == "passed"
        )
        assert (
            executed.structured_content["trace_state"][0]["state"]["registers"]["X"][0]
            == "0x4"
        )
