# sim/gem5/tests/test_instruction.py

import pytest

from lib.nodes import ReadReg, WriteReg, render_nodes
from lira.arch import EnvironmentFunction

from sim.gem5.emitter import AtomicContext, BranchTargetContext, Phase, TimingContext
from sim.gem5.flags import Flag
from sim.gem5.func_unit import OpClass

SERIALIZE = {Flag.IsSerializeAfter, Flag.IsNonSpeculative}


@pytest.mark.parametrize(
    "name, op_class, flags",
    [
        ("add", OpClass.IntAlu, {Flag.IsInteger}),
        ("div", OpClass.IntDiv, {Flag.IsInteger}),
        ("lw", OpClass.MemRead, {Flag.IsInteger, Flag.IsLoad}),
        ("sw", OpClass.MemWrite, {Flag.IsInteger, Flag.IsStore}),
        (
            "beq",
            OpClass.IntAlu,
            {Flag.IsInteger, Flag.IsControl, Flag.IsCondControl, Flag.IsDirectControl},
        ),
        (
            "jal",
            OpClass.IntAlu,
            {
                Flag.IsInteger,
                Flag.IsControl,
                Flag.IsUncondControl,
                Flag.IsDirectControl,
            },
        ),
        (
            "jalr",
            OpClass.IntAlu,
            {
                Flag.IsInteger,
                Flag.IsControl,
                Flag.IsUncondControl,
                Flag.IsIndirectControl,
            },
        ),
        ("ecall", OpClass.No_OpClass, SERIALIZE | {Flag.IsSyscall}),
        ("ebreak", OpClass.No_OpClass, SERIALIZE),
        ("fence", OpClass.No_OpClass, {Flag.IsReadBarrier, Flag.IsWriteBarrier}),
        ("fence_i", OpClass.No_OpClass, SERIALIZE | {Flag.IsSquashAfter}),
    ],
)
def test_properties(insts, name, op_class, flags):
    assert insts[name].op_class == op_class
    assert set(insts[name].flags) == flags
    # Enum members, not plain strings (StrEnum compares equal to both)
    assert type(insts[name].op_class) is OpClass
    assert all(type(flag) is Flag for flag in insts[name].flags)


def test_return_address_stack_hints(insts):
    assert insts["beq"].cond_flags == []
    assert insts["jal"].cond_flags == [
        "if ((rd == 1 || rd == 5)) flags[IsCall] = true;"
    ]
    call, ret = insts["jalr"].cond_flags
    assert call == "if ((rd == 1 || rd == 5)) flags[IsCall] = true;"
    assert ret == (
        "if ((rs1 == 1 || rs1 == 5) && (!(rd == 1 || rd == 5) || rs1 != rd))"
        " flags[IsReturn] = true;"
    )


def test_no_link_registers(insts_without_links):
    assert insts_without_links["jal"].cond_flags == []
    assert insts_without_links["jalr"].cond_flags == []


def test_operand_counts(insts):
    assert (insts["add"].num_src, insts["add"].num_dst) == (2, 1)
    assert (insts["sw"].num_src, insts["sw"].num_dst) == (2, 0)
    assert (insts["jal"].num_src, insts["jal"].num_dst) == (0, 1)
    assert [reg.name for reg in insts["lw"].regs] == ["rs1", "rd"]


def test_no_memory_access(insts):
    assert insts["add"].mem is None
    assert insts["add"].initiate_acc == []
    assert insts["add"].complete_acc == []


def test_load_split(insts):
    inst = insts["lw"]
    assert inst.initiate_acc[-1] is inst.mem
    assert not any(isinstance(node, WriteReg) for node in inst.initiate_acc)
    # Nothing computed before the access is used after it
    assert inst.complete_acc[0] is inst.mem
    assert any(isinstance(node, WriteReg) for node in inst.complete_acc)


def test_load_split_recomputes_live_values(insts):
    inst = insts["lwadd"]
    before = inst.complete_acc[: inst.complete_acc.index(inst.mem)]
    assert [type(node) for node in before] == [ReadReg]
    assert before[0].reg.name == "rs1"


def test_store_split(insts):
    inst = insts["sw"]
    assert inst.initiate_acc == inst.execute
    assert inst.complete_acc == []


def test_multiple_memory_accesses(make_emitter, memcpy_inst):
    with pytest.raises(NotImplementedError, match="multiple memory accesses"):
        make_emitter(memcpy_inst)


def test_branch_target(insts):
    assert insts["beq"].has_branch_target
    assert insts["jal"].has_branch_target
    assert not insts["jalr"].has_branch_target
    assert not insts["add"].has_branch_target

    # Only the taken target is computed, without reading registers
    inst = insts["beq"]
    assert not any(isinstance(node, ReadReg) for node in inst.branch_target)
    code = render_nodes(inst.branch_target, BranchTargetContext())
    assert "= branch_pc.instAddr();" in code
    assert "xc->" not in code
    assert f"{inst.taken} = add_32(" in code
    # pc + imm, not the fallthrough pc + 4
    assert "= imm;" in code
    assert "= 4;" not in code


def test_memory_contexts(insts):
    load, store = insts["lw"], insts["sw"]
    assert "readMemAtomicLE(" in render_nodes(load.execute, AtomicContext())
    initiate = render_nodes(load.initiate_acc, TimingContext(Phase.INITIATE))
    assert "fault = initiateMemRead(" in initiate
    assert "return initiateMemRead(" not in initiate
    complete = render_nodes(load.complete_acc, TimingContext(Phase.COMPLETE))
    assert "getMemLE(pkt, " in complete
    assert "readMemAtomicLE(" not in complete

    assert "writeMemAtomicLE(" in render_nodes(store.execute, AtomicContext())
    assert "writeMemTimingLE(" in render_nodes(
        store.initiate_acc, TimingContext(Phase.INITIATE)
    )


def test_unregistered_env_function(make_emitter):
    # InterfacesRegistry falls back to NonImplemented: no flags, no code
    unknown = EnvironmentFunction("unknownFunc", [], [], [])

    def semantic(b):
        b.env(unknown, [])

    emitter = make_emitter({"unknown": (semantic, [])}, extra_envs=[unknown])
    (inst,) = emitter.insts
    assert inst.flags == []
    assert "// Non Implemented" in render_nodes(inst.execute, AtomicContext())
