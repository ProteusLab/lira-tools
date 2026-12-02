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
