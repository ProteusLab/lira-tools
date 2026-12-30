# sim/gem5/tests/test_artifacts.py

import re
from pathlib import Path

import pytest


@pytest.fixture
def isa(emitter):
    return emitter.artifacts()[Path("decoder.isa")]


def instruction(isa: str, name: str) -> str:
    return re.search(
        rf"^    'prot::isa::Opcode::k{name}': {name}\(.*?^      \}}\}}\);",
        isa,
        re.M | re.S,
    )[0]


def test_artifact_names(emitter):
    assert set(emitter.artifacts()) == {
        Path("main.isa"),
        Path("formats.isa"),
        Path("decoder.isa"),
    }


def test_main(emitter):
    main = emitter.artifacts()[Path("main.isa")]
    # gem5 files before and after the namespace statement, then the generated ones
    assert re.findall(r'^##include "(.*)"$|^namespace (\w+);$', main, re.M) == [
        ("../isa/includes.isa", ""),
        ("", "RiscvISA"),
        ("../isa/operands.isa", ""),
        ("../isa/formats/unknown.isa", ""),
        ("formats.isa", ""),
        ("decoder.isa", ""),
    ]
    assert main.count("{{") == main.count("}}") == 4
    assert '#include "arch/riscv/lira/isa.hh"' in main
    assert '#include "arch/riscv/lira/decoder.hh"' in main
    assert '#include "arch/riscv/lira/base_ops.hh"' in main
    assert "prot::decoder::decode(machInst).value_or(LiraInstruction{});" in main
    assert "using LiraStaticInst = RiscvStaticInst;" in main


def test_format(emitter, isa):
    formats = emitter.artifacts()[Path("formats.isa")]
    # Static source, copied as is
    assert formats == emitter.FORMATS.read_text()
    assert "def format LiraInst(op_class, memb_decls, memb_defs, meth_decls," in formats
    assert "base_class = 'LiraStaticInst'" in formats
    assert formats.count("{{") == formats.count("}}") == 5
    # The format and the switched value used by decoder.isa
    assert "decode LiraDecoderCall default Unknown::unknown() {" in isa
    assert "  format LiraInst {" in isa


def test_cases(emitter, isa):
    # The decode block switches over prot::isa::Opcode
    names = [inst.name for inst in emitter._driver.insts]
    assert re.findall(r"^    'prot::isa::Opcode::k(\w+)': (\w+)\(", isa, re.M) == [
        (name, name) for name in names
    ]


def test_isa_dsl_braces(isa):
    assert isa.count("{{") == isa.count("}}") == 5 * isa.count("op_class = ")
    assert "{%" not in isa


def test_constructor(isa):
    code = instruction(isa, "ADD")
    assert "op_class = {{ IntAluOp }}" in code
    assert "RegId srcRegIdxArr[2];" in code
    assert "RegId destRegIdxArr[1];" in code
    # The instruction is decoded once, by LiraDecoderCall
    assert "prot::decoder::decode" not in code
    assert "rs1 = insn.operand0;" in code
    # x0 creates no dependencies
    assert "setSrcRegIdx(0, (rs1 == 0) ? RegId() : intRegClass[rs1]);" in code
    assert "setDestRegIdx(0, (rd == 0) ? RegId() : intRegClass[rd]);" in code
    # O3 checks the number of free physical registers by this counter
    assert code.count("_numTypedDestRegs[intRegClass.type()]++;") == 1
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
    # Every method declares the fault first and returns it
    methods = 1 + 2 * has_acc
    assert code.count("Fault fault = NoFault;") == methods
    assert len(re.findall(r"^ *return fault;$", code, re.M)) == methods
    assert "return NoFault;" not in code
    for method in ("initiateAcc", "completeAcc"):
        assert (f"Fault {method}(" in code) == has_acc
        assert (f"{name}::{method}(" in code) == has_acc
    assert ("using StaticInst::branchTarget;" in code) == has_branch_target
    assert (f"{name}::branchTarget(" in code) == has_branch_target
