# sim/gem5/tests/test_artifacts.py

import re
from pathlib import Path

import pytest


@pytest.fixture
def isa(emitter):
    return emitter.artifacts()[Path("decoder_protea.isa")]


def instruction(isa: str, name: str) -> str:
    return re.search(rf"^    \d+: {name}\(.*?^      \}}\}}\);", isa, re.M | re.S)[0]


def test_artifact_names(emitter):
    assert set(emitter.artifacts()) == {
        Path("decoder_protea.isa"),
        Path("gem5_decoder.hh"),
    }


def test_numbers_follow_the_opcode_order(emitter, isa):
    # prot::isa::Opcode enumerates driver.insts in the same order
    names = [inst.name for inst in emitter._driver.insts]
    assert re.findall(r"^    (\d+): (\w+)\(", isa, re.M) == [
        (str(i), name) for i, name in enumerate(names)
    ]


def test_isa_dsl_braces(isa):
    assert isa.count("{{") == isa.count("}}") == 5 * isa.count("op_class = ")
    assert "{%" not in isa


def test_constructor(isa):
    code = instruction(isa, "ADD")
    assert "op_class = {{ IntAluOp }}" in code
    assert "RegId srcRegIdxArr[2];" in code
    assert "RegId destRegIdxArr[1];" in code
    assert "rs1 = prot::decoder::decode_0(machInst);" in code
    # x0 creates no dependencies
    assert "setSrcRegIdx(0, (rs1 == 0) ? RegId() : intRegClass[rs1]);" in code
    assert "setDestRegIdx(0, (rd == 0) ? RegId() : intRegClass[rd]);" in code
    assert "flags[IsInteger] = true;" in code


@pytest.mark.parametrize(
    "name, has_acc, has_branch_target",
    [
        ("ADD", False, False),
        ("LW", True, False),
        ("SW", True, False),
        ("BEQ", False, True),
        ("JALR", False, False),
    ],
)
def test_methods(isa, name, has_acc, has_branch_target):
    code = instruction(isa, name)
    assert f"Fault {name}::execute(" in code
    for method in ("initiateAcc", "completeAcc"):
        assert (f"Fault {method}(" in code) == has_acc
        assert (f"{name}::{method}(" in code) == has_acc
    assert ("using StaticInst::branchTarget;" in code) == has_branch_target
    assert (f"{name}::branchTarget(" in code) == has_branch_target


def test_decoder_header(emitter):
    header = emitter.artifacts()[Path("gem5_decoder.hh")]
    assert f"kUnknown = {len(emitter.insts)};" in header
    assert "inline uint32_t decodeInstr(uint32_t machInst) {" in header
    assert header.count("inline uint32_t decode_0(uint32_t arg0) {") == 1
