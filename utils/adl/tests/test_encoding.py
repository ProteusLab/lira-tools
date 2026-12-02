import pytest
from ruamel.yaml import YAML

from interpreter import Machine
from utils.adl import combined_arch, parse_arch, parse_fragment, validation_report
from utils.adl.encoding import build_encoding_helpers, encoding_fragment
from utils.adl.native_adl import Reservation


def test_generated_helpers_follow_the_requested_bit_positions(base_data, to_yaml):
    base = parse_arch(to_yaml(base_data))
    fixed = Reservation(32, 0xFFE0FC00, 0x00200000)
    fields = [
        dict(name=name, lsb=lsb, width=5)
        for name, lsb in [("A", 5), ("B", 16), ("C", 0)]
    ]
    fragment = encoding_fragment(base, "BITS", fixed, fields)
    parts = parse_fragment(fragment)
    assert validation_report(base, parts, fixed)["diagnostics"] == []
    machine = Machine(combined_arch(base, parts))
    word = machine.encode(parts[0][0], [1, 2, 3])
    assert word == 0x00220023
    assert machine.decode_word(word)[1] == [1, 2, 3]

    # Reuse helpers from an architecture with a mutually consistent encoder and
    # decoder that put A and B in the opposite fields from their declared names.
    helpers = YAML(typ="safe").load(fragment)
    for snippet in helpers["snippets"]:
        body = snippet["seq"]
        snippet["seq"] = (
            body.replace("const 16;", "swap;")
            .replace("const 5;", "const 16;")
            .replace("swap;", "const 5;")
        )
    base_data.update(snippets=helpers["snippets"], operations=helpers["operations"])
    imported = parse_arch(to_yaml(base_data))
    draft = encoding_fragment(imported, "BITS", fixed, fields)
    assert list(YAML(typ="safe").load(draft)) == ["instructions"]
    report = validation_report(imported, parse_fragment(draft), fixed)
    assert "encoding_roundtrip" in {row["code"] for row in report["diagnostics"]}


@pytest.mark.parametrize(
    ("fixed", "fields"),
    [
        (Reservation(64, (1 << 64) - 1, 0), []),
        (Reservation(32, 0xFFFFFFFE, 1), [{"name": "A", "lsb": 0, "width": 1}]),
    ],
)
def test_native_builder_rejects_invalid_reservations(fixed, fields):
    with pytest.raises(ValueError, match="reservation"):
        build_encoding_helpers(fixed, fields)
