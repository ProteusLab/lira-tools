import pytest

from interpreter import Machine
from utils.adl import (
    combined_arch,
    compose_text,
    parse_arch,
    parse_fragment,
    validation_report,
)
from utils.adl.native_adl import Reservation


def test_compose_uses_one_candidate_and_preserves_base(
    base_data, fragment_data, to_yaml
):
    base = parse_arch(to_yaml(base_data))
    parts = parse_fragment(to_yaml(fragment_data))
    fixed = Reservation(32, 0xFFFFFFFF, 4)
    candidate = combined_arch(base, parts)
    report = validation_report(base, parts, fixed, combined=candidate)
    assert report["model_validity"]["status"] == "passed"
    assert report["encoding_checks"]["status"] == "passed"
    assert report["execution_support"]["supported"]
    text = compose_text(candidate)
    assert text == compose_text(base, [parts])
    assert parse_arch(text) == candidate
    assert base.instructions == []
    before = compose_text(candidate)
    rejected = validation_report(candidate, parts, fixed)
    assert {d["code"] for d in rejected["diagnostics"]} >= {
        "duplicate",
        "encoding_collision",
    }
    assert compose_text(candidate) == before


def test_encoder_signature_failure_is_an_encoding_diagnostic(
    base_data, fragment_data, to_yaml
):
    fragment_data["snippets"][0]["seq"] = "1 16 word = const 4;\n1 = output 0 word;"
    base = parse_arch(to_yaml(base_data))
    parts = parse_fragment(to_yaml(fragment_data))

    report = validation_report(base, parts, Reservation(32, 0xFFFFFFFF, 4))
    assert report["model_validity"]["status"] == "passed"
    assert report["encoding_checks"]["status"] == "failed"
    assert {d["code"] for d in report["encoding_checks"]["diagnostics"]} == {"width"}


@pytest.mark.parametrize("indirect", [False, True])
def test_encoding_cannot_depend_on_register_state(
    base_data, fragment_data, to_yaml, indirect
):
    base_data["operations"] = [
        dict(
            name="add_32",
            attributes=[],
            inputs=[32, 32],
            outputs=[32],
            semantic_base="add",
        )
    ]
    read_register = "1 1 reg = const 0;\n1 32 state = read W reg;\n"
    if indirect:
        base_data["operations"].append(
            dict(
                name="read_w",
                attributes=[],
                inputs=[],
                outputs=[32],
                semantic_func="read_w_body",
            )
        )
        base_data["snippets"] = [
            dict(name="read_w_body", seq=read_register + "1 = output 0 state;")
        ]
        read_register = "1 32 state = op read_w;\n"
    fragment_data["snippets"][0]["seq"] = (
        "1 32 word = dyn_const enc_base;\n"
        + read_register
        + "1 32 result = op add_32 word state;\n1 = output 0 result;"
    )
    base = parse_arch(to_yaml(base_data))
    parts = parse_fragment(to_yaml(fragment_data))
    machine = Machine(combined_arch(base, parts))
    ins = parts[0][0]
    assert machine.encode(ins, []) == 4
    machine.regs["W"][0] = 1
    assert machine.encode(ins, []) == 5

    report = validation_report(base, parts, Reservation(32, 0xFFFFFFFF, 4))
    assert report["encoding_checks"]["status"] == "failed"
    assert any(
        "read" in diagnostic["message"]
        for diagnostic in report["encoding_checks"]["diagnostics"]
    )


def test_deep_base_helper_cycle_is_reported(base_data, fragment_data, to_yaml):
    count = 600
    base_data["operations"] = [
        dict(
            name=f"helper_{i:03d}",
            attributes=[],
            inputs=[],
            outputs=[],
            semantic_func=f"body_{i:03d}",
        )
        for i in range(count)
    ]
    base_data["snippets"] = [
        dict(name=f"body_{i:03d}", seq=f"1 = op helper_{(i + 1) % count:03d};")
        for i in range(count)
    ]
    fragment_data["instructions"][0]["semantic"] = "1 = op helper_000;"
    base = parse_arch(to_yaml(base_data))
    parts = parse_fragment(to_yaml(fragment_data))

    report = validation_report(base, parts, Reservation(32, 0xFFFFFFFF, 4))
    assert report["model_validity"]["status"] == "failed"
    assert "helper_cycle" in {d["code"] for d in report["diagnostics"]}
