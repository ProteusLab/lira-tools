"""Behavioral coverage for discovery, lifecycle and recoverable MCP calls."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from io import StringIO
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from ruamel.yaml import YAML

from utils.mcp import AdlSession, service

ROOT = Path(__file__).resolve().parents[2] / "adl"
BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()
ADD = (ROOT / "examples/XUADD64.yaml").read_text()
SEL = (ROOT / "examples/XBSEL64.yaml").read_text()
RESERVATION = {"width": 32, "mask": 0xFFE0FC00, "value": 0x00200000}


@pytest.fixture
def architecture():
    session = AdlSession()
    base = session.adl_load(BASE)["architecture"]["handle"]
    composed = session.adl_compose(
        base,
        [
            {"fragment": ADD, "reservation": RESERVATION},
            {
                "fragment": SEL,
                "reservation": {"width": 32, "mask": 0xFFE08000, "value": 0x00400000},
            },
        ],
    )
    handle = composed["architecture"]["handle"]
    word = session.adl_encode(handle, "XUADD64", {"Rm": 0, "Rn": 0, "Rd": 0})["word"]
    yield session, base, handle, word
    session.close()


def test_artifact_capacity_deduplication_and_recovery(monkeypatch):
    session = AdlSession()
    first = session.adl_load(BASE)
    for _ in range(10):
        assert session.adl_load(BASE)["architecture"] == first["architecture"]
    assert session.adl_artifacts()["usage"]["artifacts"] == 1
    assert session.adl_artifacts()["usage"]["retained_bytes"] == len(BASE.encode())
    handles = [first["architecture"]["handle"]]
    for index in range(7):
        handles.append(
            session.adl_load(BASE + f"\n# {index}\n")["architecture"]["handle"]
        )
    rejected = session.adl_load(BASE + "\n# ninth\n")
    assert rejected["diagnostics"][0]["code"] == "artifact_limit"
    assert rejected["diagnostics"][0]["location"] == "session"
    assert rejected["usage"]["artifacts"] == 8
    # Deduplication also works at capacity.
    assert session.adl_load(BASE)["architecture"] == first["architecture"]
    released = session.adl_release(handles[0])
    assert released["released"] and released["usage"]["artifacts"] == 7
    assert not session.adl_release(handles[0])["released"]
    assert session.adl_load(BASE + "\n# ninth\n")["status"] == "passed"
    assert session.adl_export(handles[0])["diagnostics"][0]["code"] == "handle"
    session.close()
    monkeypatch.setattr(service, "MAX_RETAINED_BYTES", len(BASE.encode()) - 1)
    assert session.adl_load(BASE)["diagnostics"][0]["code"] == "artifact_limit"
    assert session.adl_artifacts()["usage"]["retained_bytes"] == 0


def test_compact_composition_export_and_independent_handles(architecture):
    session, base, combined, word = architecture
    compact = session.adl_compose(
        base, [{"fragment": ADD, "reservation": RESERVATION}], include_text=False
    )
    identity = compact["architecture"]
    assert "text" not in identity
    exported = session.adl_export(identity["handle"], include_text=True)["architecture"]
    assert exported["digest"] == identity["digest"]
    assert (
        session.adl_load(exported["text"])["architecture"]["handle"]
        == identity["handle"]
    )
    session.adl_release(base)
    assert session.adl_execute(combined, [word])["status"] == "passed"
    assert (
        session.adl_export(identity["handle"], include_text=True)["status"] == "passed"
    )


def test_inspect_operands_registers_filter_and_pagination(architecture):
    session, _, handle, _ = architecture
    first = session.adl_inspect(handle, limit=1)
    assert first["total"] == 3 and first["next_offset"] == 1
    second = session.adl_inspect(handle, offset=first["next_offset"], limit=1)
    assert second["encodings"][0]["instruction"] == "XUADD64"
    detail = session.adl_inspect(handle, instruction="XUADD64")
    assert detail["total"] == 1 and detail["next_offset"] is None
    assert detail["state"][0]["registers"] == [f"x{i}" for i in range(31)] + ["sp"]
    assert detail["encodings"][0]["operands"] == [
        {"name": name, "width": 5, "minimum": 0, "maximum": 31, "interpretation": None}
        for name in ("Rm", "Rn", "Rd")
    ]
    assert detail["encodings"][0]["execution"] == {"supported": True, "diagnostics": []}
    # The intentionally reduced base has missing semantic helpers.
    assert not first["encodings"][0]["execution"]["supported"]
    assert session.adl_inspect(handle, offset=10)["encodings"] == []
    for kwargs, location in [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"instruction": "missing"}, "instruction"),
    ]:
        assert (
            session.adl_inspect(handle, **kwargs)["diagnostics"][0]["location"]
            == location
        )


def test_inspect_native_constraint_text():
    fragment = (
        ADD.replace("constraint_encode: ''", "constraint_encode: always_valid")
        + "\nsnippets:\n  - name: always_valid\n    seq: |\n      1 1 ok = const 1;\n      1 = output 0 ok;\n"
    )
    session = AdlSession()
    base = session.adl_load(BASE)["architecture"]["handle"]
    composed = session.adl_compose(
        base, [{"fragment": fragment, "reservation": RESERVATION}]
    )
    assert composed["status"] == "passed", composed
    inspected = session.adl_inspect(
        composed["architecture"]["handle"], instruction="XUADD64"
    )
    constraint = inspected["encodings"][0]["constraints"]["encode"]
    assert constraint["name"] == "always_valid" and "const 1" in constraint["text"]


@pytest.mark.parametrize(
    "initial,location",
    [
        ({"registers": {}, "X": {"x0": "0x2"}}, "initial_state.X"),
        ({"X": {"x0": "0x2"}}, "initial_state.X"),
        ({"PC": 4}, "initial_state.PC"),
        ({"registers": {"X": [0] * 32}}, "initial_state.registers.X"),
        ({"pc": "0x1", "PC": "0x2"}, "initial_state.PC"),
        ({"registers": {"X": {"oops": 1}}}, "initial_state.registers.X.oops"),
        ({"registers": {"X": {"x0": -1}}}, "initial_state.registers.X.x0"),
        ({"registers": {"X": [0]}}, "initial_state.registers.X"),
        ({"registers": {}, "typo": 1}, "initial_state.typo"),
    ],
)
def test_state_errors_identify_the_field(architecture, initial, location):
    session, _, handle, word = architecture
    result = session.adl_execute(handle, [word], initial)
    assert result["status"] == "failed"
    assert result["diagnostics"][0]["location"] == location


def test_numeric_and_composition_errors_identify_the_field(architecture):
    session, base, handle, _ = architecture
    assert (
        session.adl_encode("expired", "XUADD64", {})["diagnostics"][0]["location"]
        == "architecture"
    )
    assert session.adl_compose("expired", [])["diagnostics"][0]["location"] == "base"
    assert (
        session.adl_encode(handle, "XUADD64", {"Rm": 32, "Rn": 0, "Rd": 0})[
            "diagnostics"
        ][0]["location"]
        == "operands.Rm"
    )
    unknown = session.adl_encode(handle, "UNKNOWN", {})["diagnostics"][0]
    assert unknown["location"] == "instruction" and "adl_inspect" in unknown["message"]
    assert (
        session.adl_decode(handle, [True])["diagnostics"][0]["location"] == "words[0]"
    )
    assert (
        session.adl_validate(base, ADD, {**RESERVATION, "value": 1})["diagnostics"][0][
            "location"
        ]
        == "reservation.value"
    )
    invalid = session.adl_compose(
        base,
        [
            {"fragment": ADD, "reservation": RESERVATION},
            {"fragment": SEL, "reservation": {"width": 32, "mask": 0, "value": 0}},
        ],
    )
    assert invalid["diagnostics"][0]["location"] == "fragments[1].reservation.mask"
    invalid = session.adl_compose(
        base,
        [{"fragment": ADD.replace("add_64", "missing"), "reservation": RESERVATION}],
    )
    assert all(
        d["location"].startswith("fragments[0].fragment.")
        for d in invalid["diagnostics"]
    )


def test_trace_modes_and_decode_without_execution(architecture):
    session, _, handle, word = architecture
    initial = {"registers": {"X": {"x0": "0x2"}}, "pc": "0x100"}
    full = session.adl_execute(handle, [word, word], initial, trace_mode="full")
    changes = session.adl_execute(handle, [word, word], initial, trace_mode="changes")
    quiet = session.adl_execute(handle, [word, word], initial, trace_mode="none")
    assert full["final_state"] == quiet["final_state"]
    assert changes["final_state"] == {
        "registers": {"X": {"x0": "0x8"}},
        "pc": "0x108",
    }
    assert quiet["trace_state"] == [] and quiet["completed_steps"] == 2
    assert changes["trace_state"][0]["changes"] == {
        "registers": {"X": {"x0": "0x4"}},
        "pc": "0x104",
    }
    assert changes["trace_state"][1]["changes"] == {
        "registers": {"X": {"x0": "0x8"}},
        "pc": "0x108",
    }
    assert set(changes["trace_state"][0]) == {
        "step",
        "instruction",
        "operands",
        "word",
        "changes",
    }
    decoded = session.adl_decode(handle, [word])
    assert decoded["decoded"][0]["instruction"] == "XUADD64"
    assert decoded["decoded"][0]["operands"] == {"Rm": "0x0", "Rn": "0x0", "Rd": "0x0"}
    failed = session.adl_decode(handle, [word, "0xffffffff"])
    assert failed["failed_step"] == 1 and len(failed["decoded"]) == 1
    assert failed["diagnostics"][0]["location"] == "words[1]"
    # Omitted state is zeroed and calls remain independent.
    assert (
        session.adl_execute(handle, [word], trace_mode="full")["final_state"][
            "registers"
        ]["X"][0]
        == "0x0"
    )


def test_initial_state_register_aliases_agree_regardless_of_input_order(architecture):
    session, _, handle, word = architecture
    yaml = YAML(typ="safe")
    data = yaml.load(
        session.adl_export(handle, include_text=True)["architecture"]["text"]
    )
    owner = data["register_files"][0]
    view = deepcopy(owner)
    view["name"] = "W"
    view["reg_size"]["lanes_base"] = 32
    for index, reg in enumerate(view["regs"]):
        reg["name"] = f"w{index}"
    owner["attributes"].append("alias.W@0+32")
    data["register_files"].append(view)
    text = StringIO()
    yaml.dump(data, text)
    aliased = session.adl_load(text.getvalue())["architecture"]["handle"]

    # XUADD64 doubles x0, exposing any high bits lost during state setup.
    registers = [("X", {"x0": "0x100000001"}), ("W", {"w0": 1})]
    for order in (registers, reversed(registers)):
        result = session.adl_execute(aliased, [word], {"registers": dict(order)})
        assert result["status"] == "passed", result
        assert result["final_state"]["registers"] == {
            "X": {"x0": "0x200000002"},
            "W": {"w0": "0x2"},
        }

    conflicting = {"registers": {"X": {"x0": "0x100000001"}, "W": {"w0": 2}}}
    result = session.adl_execute(aliased, [word], conflicting)
    assert result["status"] == "failed"
    assert result["diagnostics"][0]["location"] == "initial_state.registers.W.w0"


@pytest.mark.parametrize("invalid", ["missing_field", "out_of_range_field"])
def test_invalid_native_decoder_result_preserves_only_completed_steps(
    architecture, invalid
):
    session, _, handle, word = architecture
    yaml = YAML(typ="safe")
    data = yaml.load(
        session.adl_export(handle, include_text=True)["architecture"]["text"]
    )
    instruction = next(i for i in data["instructions"] if i["name"] == "XUADD64")
    decode = instruction["encoding"]["decode"]
    if invalid == "missing_field":
        decode.pop()
    else:
        decode[-1] = "oversized_field"
        data["snippets"].append(
            {"name": "oversized_field", "seq": "1 6 rd = const 32;\n1 = output 0 rd;"}
        )
    text = StringIO()
    yaml.dump(data, text)
    malformed = session.adl_load(text.getvalue())["architecture"]["handle"]
    select = session.adl_encode(
        handle, "XBSEL64", {"Ra": 0, "Rm": 0, "Rn": 0, "Rd": 0}
    )["word"]
    words = [select, word]

    decoded = session.adl_decode(malformed, words)
    assert decoded["status"] == "failed"
    assert decoded["failed_step"] == 1
    assert [entry["instruction"] for entry in decoded["decoded"]] == ["XBSEL64"]
    result = session.adl_execute(malformed, words)
    assert result["status"] == "failed"
    assert result["failed_step"] == result["completed_steps"] == 1
    assert [entry["instruction"] for entry in result["trace_state"]] == ["XBSEL64"]
    assert result["final_state"] == {"registers": {}, "pc": "0x4"}


def test_oversized_trace_retrieval_keeps_the_error_within_the_limit(
    architecture, monkeypatch
):
    session, _, handle, word = architecture
    exported = session.adl_export(handle)

    monkeypatch.setattr(service, "MAX_RESPONSE_BYTES", 2048)
    words = [word] * 8
    oversized = session.adl_execute(handle, words, trace_mode="full")
    assert oversized["retrieval"]["tool"] == "adl_execute"
    assert (
        session.adl_execute(**oversized["retrieval"]["arguments"])["status"] == "passed"
    )

    large_state = {"pc": "0x" + "0" * service.MAX_RESPONSE_BYTES}
    oversized = session.adl_execute(handle, words, large_state, trace_mode="full")
    assert oversized["diagnostics"][0]["code"] == "response_size"
    assert len(json.dumps(oversized).encode("utf-8")) <= service.MAX_RESPONSE_BYTES
    assert oversized["retrieval"]["uri"] == exported["resource"]["uri"]


def test_changes_final_state_is_net_diff_and_omits_restored_registers(architecture):
    session, _, handle, _ = architecture
    operands = [
        ("XUADD64", {"Rd": 0, "Rn": 1, "Rm": 2}),
        ("XBSEL64", {"Rd": 4, "Rn": 0, "Rm": 0, "Ra": 0}),
        ("XBSEL64", {"Rd": 0, "Rn": 31, "Rm": 31, "Ra": 31}),
    ]
    words = [session.adl_encode(handle, name, args)["word"] for name, args in operands]
    initial = {
        "registers": {"X": {"x1": "0x1", "x2": "0x2", "sp": "0xabc"}},
        "pc": "0xfffffffffffffffc",
    }
    result = session.adl_execute(handle, words, initial, trace_mode="changes")
    assert result["status"] == "passed"
    assert result["completed_steps"] == 3
    assert [entry["changes"] for entry in result["trace_state"]] == [
        {"registers": {"X": {"x0": "0x3"}}, "pc": "0x0"},
        {"registers": {"X": {"x4": "0x3"}}, "pc": "0x4"},
        {"registers": {"X": {"x0": "0x0"}}, "pc": "0x8"},
    ]
    assert result["final_state"] == {
        "registers": {"X": {"x4": "0x3"}},
        "pc": "0x8",
    }
    assert set(result) == {
        "status",
        "diagnostics",
        "contract_version",
        "backend_version",
        "trace_state",
        "final_state",
        "completed_steps",
    }


def _with_extra_semantics(session, handle, extra):
    yaml = YAML(typ="safe")
    data = yaml.load(
        session.adl_export(handle, include_text=True)["architecture"]["text"]
    )
    instruction = next(i for i in data["instructions"] if i["name"] == "XUADD64")
    instruction["semantic"] += extra
    text = StringIO()
    yaml.dump(data, text)
    return session.adl_load(text.getvalue())["architecture"]["handle"]


@pytest.mark.parametrize("trace_mode", ["none", "changes", "full"])
@pytest.mark.parametrize("completed", [0, 1])
def test_execution_failure_preserves_only_completed_steps(
    architecture, trace_mode, completed
):
    session, _, handle, word = architecture
    bad = _with_extra_semantics(session, handle, "\n1 64 bad = env unavailable;\n")
    sel = session.adl_encode(bad, "XBSEL64", {"Ra": 0, "Rm": 0, "Rn": 0, "Rd": 4})[
        "word"
    ]
    words = [sel, word] if completed else [word]
    result = session.adl_execute(
        bad, words, {"registers": {"X": {"x0": "0x1"}}}, trace_mode
    )
    assert result["status"] == "unsupported"
    assert result["failed_step"] == result["completed_steps"] == completed
    assert result["diagnostics"][0]["location"] == f"words[{completed}]"
    if trace_mode == "changes":
        expected = (
            {"registers": {"X": {"x4": "0x1"}}, "pc": "0x4"}
            if completed
            else {"registers": {}}
        )
        assert result["final_state"] == expected
        assert [entry["changes"] for entry in result["trace_state"]] == (
            [expected] if completed else []
        )
    else:
        assert result["final_state"]["registers"]["X"][0] == "0x1"
        assert result["final_state"]["registers"]["X"][4] == hex(completed)
        assert result["final_state"]["pc"] == hex(4 * completed)
    assert len(result["trace_state"]) == (0 if trace_mode == "none" else completed)
    # Decoding is still available when semantics use an unavailable effect.
    assert session.adl_decode(bad, [word])["status"] == "passed"
    assert not session.adl_inspect(bad, instruction="XUADD64")["encodings"][0][
        "execution"
    ]["supported"]


def test_case_execution_failure_identifies_the_step(architecture):
    session, _, handle, word = architecture
    bad = _with_extra_semantics(session, handle, "\n1 64 bad = env unavailable;\n")
    first = {
        "id": "unavailable-effect",
        "initial_state": {},
        "steps": [
            {
                "instruction": "XBSEL64",
                "operands": {"Ra": 0, "Rm": 0, "Rn": 0, "Rd": 0},
            },
            {"instruction": "XUADD64", "operands": {"Rm": 0, "Rn": 0, "Rd": 0}},
        ],
        "expected_trace": [
            {"instruction": "XBSEL64", "changes": {"pc": 4}},
            {"instruction": "XUADD64", "changes": {"pc": 8}},
        ],
    }
    second = {
        **first,
        "id": "independent",
        "steps": first["steps"][:1],
        "expected_trace": first["expected_trace"][:1],
    }
    checked = session.adl_check_cases(bad, [first, second])
    assert checked["status"] == "unsupported", checked
    failure, success = checked["cases"]
    assert failure["completed_steps"] == 1
    diagnostic = failure["diagnostics"][0]
    assert diagnostic["code"] == "unsupported_effect"
    assert diagnostic["location"] == "steps[1]"
    assert word in diagnostic["message"]
    assert "unavailable" in diagnostic["message"]
    assert success["status"] == "passed"


def test_changes_omit_unchanged_registers_and_pc(architecture):
    session, _, handle, word = architecture
    branch = _with_extra_semantics(
        session, handle, "\n1 64 target = const 256;\n1 = env pc_write target;\n"
    )
    result = session.adl_execute(
        branch,
        [word],
        {"registers": {"X": {"x1": "0x5", "sp": "0xabc"}}, "pc": "0x100"},
        trace_mode="changes",
    )
    assert result["status"] == "passed"
    assert result["final_state"] == {"registers": {}}
    assert [entry["changes"] for entry in result["trace_state"]] == [{"registers": {}}]
    step = {"instruction": "XUADD64", "operands": {"Rm": 0, "Rn": 0, "Rd": 0}}
    expectations = [
        ({}, "passed"),
        ({"registers": {}}, "passed"),
        ({"pc": 256}, "failed"),
    ]
    for changes, status in expectations:
        case = {
            "id": "branch-to-self",
            "steps": [step],
            "initial_state": {"pc": 256},
            "expected_trace": [{"instruction": "XUADD64", "changes": changes}],
        }
        checked = session.adl_check_cases(branch, [case])
        assert checked["status"] == status, checked
        if status == "passed":
            assert checked["cases"][0]["trace_state"] == result["trace_state"]


def test_changes_include_each_modified_register_file(architecture):
    session, _, handle, word = architecture
    flags = _with_extra_semantics(
        session,
        handle,
        "\n1 8 flag_index = const 0;\n1 4 flags = const 10;"
        "\n1 = write NZCV flag_index flags;\n",
    )
    result = session.adl_execute(
        flags,
        [word],
        {"registers": {"X": {"x0": "0x2"}, "NZCV": {"nzcv": "0x1"}}},
        trace_mode="changes",
    )
    assert result["status"] == "passed"
    expected = {
        "registers": {"X": {"x0": "0x4"}, "NZCV": {"nzcv": "0xa"}},
        "pc": "0x4",
    }
    assert result["final_state"] == expected
    assert [entry["changes"] for entry in result["trace_state"]] == [expected]


def test_pc_writes_do_not_select_the_next_word(architecture):
    session, _, handle, word = architecture
    branch = _with_extra_semantics(
        session, handle, "\n1 64 target = const 4096;\n1 = env pc_write target;\n"
    )
    sel = session.adl_encode(branch, "XBSEL64", {"Ra": 0, "Rm": 0, "Rn": 0, "Rd": 4})[
        "word"
    ]
    result = session.adl_execute(
        branch, [word, sel], {"registers": {"X": {"x0": "0x1"}}}, trace_mode="full"
    )
    assert result["status"] == "passed"
    assert result["trace_state"][0]["state"]["pc"] == "0x1000"
    assert result["trace_state"][1]["instruction"] == "XBSEL64"
    assert result["final_state"]["pc"] == "0x1004"


def test_library_does_not_require_mcp_or_pydantic():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
class NoMcp:
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in ('mcp', 'pydantic'):
            raise ImportError(fullname)
sys.meta_path.insert(0, NoMcp())
from interpreter import Machine
assert 'utils.adl' not in sys.modules
from utils.adl import ArchitectureIndex, parse_arch
assert 'utils.mcp' not in sys.modules
from utils.mcp import AdlSession
assert AdlSession().adl_describe()['status'] == 'passed'
from lira_adl import AdlSession as LegacySession, Machine as LegacyMachine
assert LegacySession is AdlSession
assert LegacyMachine is Machine
""",
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_mcp_discovery_schemas_lifecycle_and_error_semantics():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with (
        stdio_client(
            StdioServerParameters(
                command=sys.executable, args=["-m", "utils.mcp.server"]
            )
        ) as (read, write),
        ClientSession(read, write) as client,
    ):
        initialized = await client.initialize()
        assert "supplied order" in initialized.instructions
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        for tool in tools.values():
            Draft202012Validator.check_schema(tool.input_schema)
            Draft202012Validator.check_schema(tool.output_schema)
            assert "oneOf" in tool.output_schema
        assert (
            tools["adl_execute"].input_schema["properties"]["words"]["maxItems"] == 64
        )
        assert "initial_state" not in tools["adl_execute"].input_schema["required"]
        assert tools["adl_release"].annotations.destructive_hint
        assert tools["adl_release"].annotations.idempotent_hint
        schema = tools["adl_validate"].input_schema
        reservation = schema["$defs"]["ReservationInput"]
        assert set(reservation["required"]) == {"width", "mask", "value"}
        assert not reservation["additionalProperties"]

        async def call(name, **arguments):
            result = await client.call_tool(name, arguments)
            if result.structured_content is not None:
                Draft202012Validator(tools[name].output_schema).validate(
                    result.structured_content
                )
                assert json.loads(result.content[0].text) == result.structured_content
            return result

        assert not (await call("adl_describe")).is_error
        loaded = (await call("adl_load", text=BASE)).structured_content
        base = loaded["architecture"]["handle"]
        assert (await call("adl_load", text=BASE)).structured_content["usage"][
            "artifacts"
        ] == 1
        rejected = await call(
            "adl_validate",
            base=base,
            fragment=ADD.replace("add_64", "missing"),
            reservation=RESERVATION,
        )
        assert (
            not rejected.is_error and rejected.structured_content["status"] == "failed"
        )
        composed = await call(
            "adl_compose",
            base=base,
            fragments=[{"fragment": ADD, "reservation": RESERVATION}],
            include_text=False,
        )
        assert not composed.is_error, composed
        handle = composed.structured_content["architecture"]["handle"]
        assert "text" not in composed.structured_content["architecture"]
        assert not (await call("adl_export", architecture=handle)).is_error
        inspected = await call(
            "adl_inspect", architecture=handle, instruction="XUADD64"
        )
        assert (
            inspected.structured_content["encodings"][0]["operands"][0]["name"] == "Rm"
        )
        word = (
            await call(
                "adl_encode",
                architecture=handle,
                instruction="XUADD64",
                operands={"Rm": 0, "Rn": 0, "Rd": 0},
            )
        ).structured_content["word"]
        assert not (
            await call("adl_decode", architecture=handle, words=[word])
        ).is_error
        for state, valid in [
            ({}, True),
            ({"registers": {"X": {"x0": "0x2"}}, "pc": "0x10"}, True),
            ({"X": {"x0": "0x2"}}, False),
            ({"PC": "0x10"}, False),
            ({"registers": {"X": [0] * 32}}, False),
        ]:
            result = await call(
                "adl_execute",
                architecture=handle,
                words=[word],
                initial_state=state,
                trace_mode="changes",
            )
            assert result.is_error == (not valid), result
        changed = await call(
            "adl_execute",
            architecture=handle,
            words=[word, word],
            initial_state={"registers": {"X": {"x0": "0x2"}}, "pc": "0x100"},
            trace_mode="changes",
        )
        assert changed.structured_content["final_state"] == {
            "registers": {"X": {"x0": "0x8"}},
            "pc": "0x108",
        }
        assert [
            entry["changes"] for entry in changed.structured_content["trace_state"]
        ] == [
            {"registers": {"X": {"x0": "0x4"}}, "pc": "0x104"},
            {"registers": {"X": {"x0": "0x8"}}, "pc": "0x108"},
        ]
        assert not (
            await call("adl_execute", architecture=handle, words=[word])
        ).is_error
        failed = await call(
            "adl_execute", architecture=handle, words=[word, "0xffffffff"]
        )
        assert failed.is_error and failed.structured_content["failed_step"] == 1
        for completed in (0, 1):
            failed = await call(
                "adl_execute",
                architecture=handle,
                words=[word, "0xffffffff"] if completed else ["0xffffffff"],
                initial_state={"registers": {"X": {"x0": "0x1"}}},
                trace_mode="changes",
            )
            assert failed.is_error
            assert failed.structured_content["completed_steps"] == completed
            assert failed.structured_content["final_state"] == (
                {"registers": {"X": {"x0": "0x2"}}, "pc": "0x4"}
                if completed
                else {"registers": {}}
            )
            assert len(failed.structured_content["trace_state"]) == completed
        for name, args in [
            (
                "adl_encode",
                {"architecture": "expired", "instruction": "XUADD64", "operands": {}},
            ),
            (
                "adl_validate",
                {"base": "expired", "fragment": ADD, "reservation": RESERVATION},
            ),
            (
                "adl_execute",
                {
                    "architecture": handle,
                    "words": [word],
                    "initial_state": {"registers": {"X": {"bad": 0}}},
                },
            ),
            (
                "adl_execute",
                {
                    "architecture": handle,
                    "words": [word],
                    "initial_state": {"registers": {}, "X": {"x0": 2}},
                },
            ),
            ("adl_execute", {"architecture": handle, "words": [True]}),
            (
                "adl_validate",
                {
                    "base": base,
                    "fragment": ADD,
                    "reservation": {**RESERVATION, "typo": 0},
                },
            ),
        ]:
            assert (await call(name, **args)).is_error
        for index in range(6):
            assert not (await call("adl_load", text=BASE + f"\n# {index}\n")).is_error
        exhausted = await call("adl_load", text=BASE + "\n# ninth\n")
        assert (
            exhausted.is_error
            and exhausted.structured_content["diagnostics"][0]["code"]
            == "artifact_limit"
        )
        assert (await call("adl_artifacts")).structured_content["usage"][
            "artifacts"
        ] == 8
        assert (await call("adl_release", architecture=base)).structured_content[
            "released"
        ]
        assert not (await call("adl_release", architecture=base)).structured_content[
            "released"
        ]
        assert (await call("adl_inspect", architecture=base)).is_error
        assert not (await call("adl_load", text=BASE + "\n# ninth\n")).is_error
        assert not (
            await call("adl_execute", architecture=handle, words=[word])
        ).is_error
