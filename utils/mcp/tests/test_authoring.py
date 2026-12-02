import json
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from utils.mcp import AdlSession, service


@pytest.fixture
def bound():
    session = AdlSession()
    base = Path(__file__).parent / "fixtures/base.yaml"
    handle = session.adl_load(base.read_text(encoding="utf-8"))["architecture"][
        "handle"
    ]
    yield session, handle
    session.close()


BITS = {"width": 32, "mask": 0xFFE00000, "value": 0x04A00000}
FIELDS = [
    {"name": name, "lsb": lsb, "width": width}
    for name, lsb, width in [
        ("Rm", 5, 5),
        ("Rn", 16, 5),
        ("count", 10, 6),
        ("Rd", 0, 5),
    ]
]


def test_shift_layout_generates_composable_round_trip(bound):
    session, base = bound
    draft = session.adl_prepare_encoding(base, "SHIFT", BITS, FIELDS)
    assert draft["status"] == "passed", draft
    fragment = draft["fragment"]
    data = YAML(typ="safe").load(fragment)
    assert data["instructions"][0]["operand_names"] == ["Rm", "Rn", "count", "Rd"]
    assert "decode_field_5_5" not in {s["name"] for s in data["snippets"]}
    assert session.adl_artifacts()["usage"]["artifacts"] == 1
    candidate = session.adl_compose(base, [{"fragment": fragment}])["architecture"][
        "handle"
    ]
    operands = {"Rm": 7, "Rn": 19, "count": 42, "Rd": 3}
    expected = 0x04A00000 | 7 << 5 | 19 << 16 | 42 << 10 | 3
    assert int(session.adl_encode(candidate, "SHIFT", operands)["word"], 16) == expected
    assert session.adl_decode(candidate, [expected])["decoded"][0]["operands"] == {
        name: hex(value) for name, value in operands.items()
    }


def test_oversized_preparation_points_to_exact_draft(bound, monkeypatch):
    session, base = bound
    name = "SHIFT_" + "x" * 2048
    expected = session.adl_prepare_encoding(base, name, BITS, FIELDS)
    assert expected["status"] == "passed", expected
    monkeypatch.setattr(service, "MAX_RESPONSE_BYTES", 2048)

    result = session.adl_prepare_encoding(base, name, BITS, FIELDS)
    assert result["diagnostics"][0]["code"] == "response_size"
    assert result["output_bytes"] > result["max_response_bytes"] == 2048
    assert "fragment" not in result
    retrieval = result["retrieval"]
    uri = retrieval["uri"]
    assert retrieval["tool"] == "resources/read"
    assert retrieval["arguments"] == {"uri": uri}
    token = uri.removeprefix("adl://results/").removesuffix("/result.json")
    assert json.loads(session.result_text(token)) == expected
    assert session.adl_artifacts()["usage"]["artifacts"] == 1


@pytest.mark.parametrize(
    "fields,bits,peers,code",
    [
        ([{**FIELDS[0], "lsb": 9}, *FIELDS[1:]], BITS, [], "encoding_layout"),
        (FIELDS[:-1], BITS, [], "encoding_layout"),
        (FIELDS, BITS, [BITS], "encoding_collision"),
        (FIELDS, {**BITS, "value": 0x91000000}, [], "encoding_collision"),
    ],
)
def test_preparation_rejects_conflicts_without_retaining_artifacts(
    bound, fields, bits, peers, code
):
    session, base = bound
    result = session.adl_prepare_encoding(base, "SHIFT", bits, fields, peers)
    assert result["status"] == "failed"
    assert code in [row["code"] for row in result["diagnostics"]]
    assert session.adl_artifacts()["usage"]["artifacts"] == 1


def test_summary_is_for_selected_architecture(bound):
    session, base = bound
    summary = session.adl_query(base, view="summary")["summary"]
    assert summary["instructions"] == 1
    assert summary["register_files"] == {"X": 32, "NZCV": 1}


def test_checker_identifies_overflow_despite_successful_execution(bound):
    session, base = bound
    examples = Path(__file__).parents[2] / "adl/examples"
    source = (examples / "XUADD64.yaml").read_text(encoding="utf-8")
    wrong = source.replace("select_64 overflow max sum", "select_64 overflow sum sum")
    identity = session.adl_compose(base, [{"fragment": wrong}])["architecture"]
    step = {"instruction": "XUADD64", "operands": {"Rm": 2, "Rn": 1, "Rd": 0}}
    trace = [
        {"instruction": "XUADD64", "changes": {"pc": 4, "registers": {"X": {"x0": 5}}}}
    ]
    simple = {
        "id": "ordinary",
        "steps": [step],
        "initial_state": {"registers": {"X": {"x1": 2, "x2": 3}}},
        "expected_trace": trace,
    }
    overflow = {
        **simple,
        "id": "overflow",
        "initial_state": {"registers": {"X": {"x1": "0xffffffffffffffff", "x2": 1}}},
        "expected_trace": [
            {
                "instruction": "XUADD64",
                "changes": {"pc": 4, "registers": {"X": {"x0": 2**64 - 1}}},
            }
        ],
    }
    report = session.adl_check_cases(identity["handle"], [simple, overflow])
    assert report["status"] == "failed"
    assert report["candidate_digest"] == identity["digest"]
    assert report["cases"][0] == {
        "id": "ordinary",
        "status": "passed",
        "completed_steps": 1,
        "trace_state": [
            {
                "step": 0,
                "instruction": "XUADD64",
                "word": "0x00220020",
                "operands": {"Rm": "0x2", "Rn": "0x1", "Rd": "0x0"},
                "changes": {"registers": {"X": {"x0": "0x5"}}, "pc": "0x4"},
            }
        ],
    }
    mismatch = report["cases"][1]["mismatch"]
    assert mismatch == {
        "step": 0,
        "word": "0x00220020",
        "instruction": "XUADD64",
        "operands": {"Rm": "0x2", "Rn": "0x1", "Rd": "0x0"},
        "field": "registers.X.x0",
        "expected": "0xffffffffffffffff",
        "observed": "0x0",
    }


@pytest.fixture
def addition(bound):
    session, base = bound
    fragment = Path(__file__).parents[2] / "adl/examples/XUADD64.yaml"
    result = session.adl_compose(base, [{"fragment": fragment.read_text()}])
    assert result["status"] == "passed", result
    return session, result["architecture"]["handle"]


@pytest.mark.parametrize(
    "first_key,second_key",
    [
        ("changes", "changes"),
        ("state", "changes"),
        ("changes", "state"),
        ("state", "state"),
    ],
)
def test_checker_requires_changes_for_every_step(addition, first_key, second_key):
    session, handle = addition
    name = "XUADD64"
    steps = [
        {"instruction": name, "operands": {"Rm": 2, "Rn": 2, "Rd": 0}},
        {"instruction": name, "operands": {"Rm": 1, "Rn": 0, "Rd": 0}},
    ]
    case = {
        "id": "write-zero-then-read",
        "initial_state": {"registers": {"X": {"x0": 7, "x1": 1}, "NZCV": {"nzcv": 9}}},
        "steps": steps,
        "expected_trace": [
            {"instruction": name, first_key: {"pc": 4, "registers": {"X": {"x0": 0}}}},
            {"instruction": name, second_key: {"pc": 8, "registers": {"X": {"x0": 1}}}},
        ],
    }
    result = session.adl_check_cases(handle, [case])
    if "state" in (first_key, second_key):
        assert result["status"] == "failed"
        index = (first_key, second_key).index("state")
        diagnostic = result["cases"][0]["diagnostics"][0]
        assert diagnostic["location"] == f"expected_trace[{index}]"
        return
    assert result["status"] == "passed", result
    row = result["cases"][0]
    assert row["completed_steps"] == 2
    assert row["trace_state"] == [
        {
            "step": index,
            "word": word,
            "instruction": name,
            "operands": {k: hex(v) for k, v in steps[index]["operands"].items()},
            "changes": {
                "registers": {"X": {"x0": hex(index)}},
                "pc": hex(4 + 4 * index),
            },
        }
        for index, word in enumerate(["0x00220040", "0x00210000"])
    ]


@pytest.mark.parametrize(
    "changes,mismatch_field",
    [
        ({"pc": 4}, "registers.X.x0"),
        ({"registers": {"X": {"x0": 1}}}, "pc"),
        ({"pc": 4, "registers": {"X": {"x0": 2}}}, "registers.X.x0"),
        ({"pc": 4, "registers": {"X": {"x0": 1, "x1": 1}}}, "registers.X.x1"),
    ],
)
def test_checker_rejects_missing_wrong_and_redundant_changes(
    addition, changes, mismatch_field
):
    session, handle = addition
    name = "XUADD64"
    case = {
        "id": "increment",
        "initial_state": {"registers": {"X": {"x1": 1}}},
        "steps": [{"instruction": name, "operands": {"Rm": 1, "Rn": 0, "Rd": 0}}],
        "expected_trace": [{"instruction": name, "changes": changes}],
    }
    result = session.adl_check_cases(handle, [case])
    assert result["status"] == "failed", result
    assert result["cases"][0]["status"] == "failed"
    assert result["cases"][0]["mismatch"]["field"] == mismatch_field


def test_python_checker_rejects_malformed_case_and_step_objects(addition):
    session, handle = addition
    step = {"instruction": "XUADD64", "operands": {"Rm": 0, "Rn": 0, "Rd": 0}}
    case = {
        "id": "test",
        "initial_state": {},
        "steps": [step],
        "expected_trace": [{"instruction": "XUADD64", "changes": {"pc": 4}}],
    }
    for fields, location in [
        ({"extra": None}, "cases[0]"),
        ({"steps": (step,)}, "cases[0].steps"),
        ({"expected_trace": []}, "cases[0].expected_trace"),
    ]:
        rejected = session.adl_check_cases(handle, [{**case, **fields}])
        assert rejected["status"] == "failed"
        assert rejected["diagnostics"][0]["location"] == location

    malformed_step = {**case, "id": "malformed", "steps": [{**step, "extra": None}]}
    checked = session.adl_check_cases(handle, [malformed_step, case])
    failure, success = checked["cases"]
    assert failure["status"] == "failed"
    assert failure["completed_steps"] == 0
    assert failure["diagnostics"][0]["location"] == "steps[0]"
    assert success["status"] == "passed"


def test_case_expectations_compare_all_register_aliases():
    from io import StringIO

    from utils.mcp.service import BASE_DIGEST, BASE_ID

    session = AdlSession()
    base = session.adl_open(BASE_ID, BASE_DIGEST)["architecture"]["handle"]
    yaml = YAML()
    example = Path(__file__).parents[2] / "adl/examples/XUADD64.yaml"
    fragment = yaml.load(example.read_text())
    instruction = fragment["instructions"][0]
    instruction["name"] = "SET_V"
    instruction["semantic"] = (
        "1 5 rd = input 2;\n1 128 one = const 1;\n1 = write V rd one;"
    )
    text = StringIO()
    yaml.dump(fragment, text)
    handle = session.adl_compose(base, [{"fragment": text.getvalue()}])["architecture"][
        "handle"
    ]
    step = {"instruction": "SET_V", "operands": {"Rm": 0, "Rn": 0, "Rd": 0}}
    word = session.adl_encode(handle, **step)["word"]
    trace = session.adl_execute(handle, [word])["trace_state"]
    changes = trace[0]["changes"]
    assert changes == {
        "registers": {"V": {"v0": "0x1"}, "Z": {"z0": "0x1"}},
        "pc": "0x4",
    }

    def compare(expected):
        case = {
            "id": "set-v",
            "initial_state": {},
            "steps": [step],
            "expected_trace": [{"instruction": "SET_V", "changes": expected}],
        }
        return session.adl_check_cases(handle, [case])["cases"][0]

    exact = compare(changes)
    assert exact["status"] == "passed" and exact["trace_state"] == trace
    missing = compare({"pc": 4, "registers": {"V": {"v0": 1}}})
    assert missing["status"] == "failed"
    assert missing["mismatch"]["field"] == "registers.Z.z0"
    for registers in (
        {"V": {"v0": 5}, "Z": {"z0": 1}},
        {"Z": {"z0": 1}, "V": {"v0": 5}},
    ):
        result = compare({"pc": 4, "registers": registers})
        assert result["status"] == "failed"
        assert result["mismatch"]["field"] == "registers.V.v0"
        assert result["mismatch"]["expected"] == "0x5"
        assert result["mismatch"]["observed"] == "0x1"
