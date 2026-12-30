# sim/gem5/tests/conftest.py
# A small RISC-V-like architecture covering every kind of instruction the gem5
# backend understands

import pytest

from lira.arch import (
    EnvironmentFunction,
    Instruction,
    InstructionEncoding,
    Register,
    RegisterFile,
)
from lira.arch_ser_yaml import write_arch
from lira.ir import Shape
from lira.ir_builder import ArchBuilder, SnippetBuilder

from lib.attributes import InterfaceAttr, RegAttr
from lib.driver import Driver
from lib.target import ArchTarget, import_target_modules

import_target_modules(ArchTarget.RISC_V.value, "lib", "sim.gem5")

from sim.gem5.emitter import Gem5Emitter
from sim.gem5.instruction import Gem5Instruction

# x0 is the zero register, x1 and x5 are the link registers
REG_ATTRS = {
    0: [RegAttr.ZERO.attribute],
    1: [RegAttr.LINK.attribute],
    5: [RegAttr.LINK.attribute],
}


def register_file(attrs):
    regs = [Register(f"x{i}", Shape(32), attrs.get(i, [])) for i in range(32)]
    return RegisterFile("XRegs", [], Shape(32), regs)


REGS = register_file(REG_ATTRS)

GET_PC = EnvironmentFunction("getPC", [RegAttr.PC.attribute], [], [32])
SET_PC = EnvironmentFunction("setPC", [RegAttr.PC.attribute], [32], [])
READ_MEM = EnvironmentFunction(
    "readMem32", [InterfaceAttr.MEM_READ.attribute], [32], [32]
)
WRITE_MEM = EnvironmentFunction(
    "writeMem32", [InterfaceAttr.MEM_WRITE.attribute], [32, 32], []
)
SYS_CALL = EnvironmentFunction(
    "sysCall", [InterfaceAttr.TRAP.attribute, InterfaceAttr.SYS.attribute], [], []
)
BREAK_POINT = EnvironmentFunction("breakPoint", [InterfaceAttr.TRAP.attribute], [], [])
MEM_BARRIER = EnvironmentFunction(
    "memBarrier",
    [
        InterfaceAttr.BARRIER.attribute,
        InterfaceAttr.MEM_READ.attribute,
        InterfaceAttr.MEM_WRITE.attribute,
    ],
    [],
    [],
)
INST_BARRIER = EnvironmentFunction(
    "instBarrier", [InterfaceAttr.BARRIER.attribute], [], []
)


def add(b):
    value = b.add(b.read(REGS, b.input(0)), b.read(REGS, b.input(1)))
    b.write(REGS, b.input(2), value)


def div(b):
    lhs, rhs = b.read(REGS, b.input(0)), b.read(REGS, b.input(1))
    b.write(REGS, b.input(2), b.div_s(lhs, rhs, b.const(-1)))


def beq(b):
    cond = b.eq(b.read(REGS, b.input(0)), b.read(REGS, b.input(1)))
    pc = b.env(GET_PC, [])[0]
    taken, fallthrough = b.add(pc, b.input(2)), b.add(pc, b.const(4))
    b.env(SET_PC, [b.select(cond, taken, fallthrough)])


def jal(b):
    pc = b.env(GET_PC, [])[0]
    b.write(REGS, b.input(0), b.add(pc, b.const(4)))
    b.env(SET_PC, [b.add(pc, b.input(1))])


def jalr(b):
    link = b.add(b.env(GET_PC, [])[0], b.const(4))
    b.env(SET_PC, [b.add(b.read(REGS, b.input(0)), b.input(1))])
    b.write(REGS, b.input(2), link)


def lw(b):
    addr = b.add(b.read(REGS, b.input(0)), b.input(1))
    b.write(REGS, b.input(2), b.env(READ_MEM, [addr])[0])


def lwadd(b):
    # The base register is also used after the memory access
    base = b.read(REGS, b.input(0))
    data = b.env(READ_MEM, [b.add(base, b.input(1))])[0]
    b.write(REGS, b.input(2), b.add(data, base))


def sw(b):
    addr = b.add(b.read(REGS, b.input(0)), b.input(2))
    b.env(WRITE_MEM, [addr, b.read(REGS, b.input(1))])


def ecall(b):
    b.env(SYS_CALL, [])


def ebreak(b):
    b.env(BREAK_POINT, [])


def fence(b):
    b.env(MEM_BARRIER, [])


def fence_i(b):
    b.env(INST_BARRIER, [])


def memcpy(b):
    data = b.env(READ_MEM, [b.read(REGS, b.input(0))])[0]
    b.env(WRITE_MEM, [b.read(REGS, b.input(1)), data])


INSTRUCTIONS = {
    "add": (add, ["rs1", "rs2", "rd"]),
    "div": (div, ["rs1", "rs2", "rd"]),
    "beq": (beq, ["rs1", "rs2", "imm"]),
    "jal": (jal, ["rd", "imm"]),
    "jalr": (jalr, ["rs1", "imm", "rd"]),
    "lw": (lw, ["rs1", "imm", "rd"]),
    "lwadd": (lwadd, ["rs1", "imm", "rd"]),
    "sw": (sw, ["rs1", "rs2", "imm"]),
    "ecall": (ecall, []),
    "ebreak": (ebreak, []),
    "fence": (fence, []),
    "fence_i": (fence_i, []),
}


@pytest.fixture
def make_emitter(tmp_path):
    def make(instructions, extra_envs=(), regs=REGS):
        arch = ArchBuilder(
            name="TestArch",
            pc=Register("PC", Shape(32), [RegAttr.PC.attribute]),
            attributes=[],
        )
        arch.add_register_file(regs)
        for env in (
            GET_PC,
            SET_PC,
            READ_MEM,
            WRITE_MEM,
            SYS_CALL,
            BREAK_POINT,
            MEM_BARRIER,
            INST_BARRIER,
            *extra_envs,
        ):
            arch.add_env_func(env)

        decode = SnippetBuilder(name="decode_0")
        decode.output(decode.input(0, 32), 0)
        arch.add_snippet(decode.build())

        operations = {}
        for name, (semantic, operands) in instructions.items():
            snippet = SnippetBuilder(name=f"{name}_sem")
            semantic(snippet)
            operations.update(snippet.operations_map)
            arch.add_snippet(snippet.build())
            arch.add_instruction(
                Instruction(
                    name=name,
                    attributes=[],
                    operand_sizes=[32] * len(operands),
                    operand_names=operands,
                    encoding=InstructionEncoding(
                        encoded_size=32,
                        const_encoding_part=0,
                        const_mask=0,
                        decode=["decode_0"] * len(operands),
                        encode="",
                        constraint_decode="",
                        constraint_encode="",
                    ),
                    semantic=f"{name}_sem",
                    syntaxes=[],
                )
            )
        for op in operations.values():
            arch.add_operation(op)

        path = tmp_path / "arch.yaml"
        write_arch(arch.build(), path)
        return Gem5Emitter(Driver(path, Gem5Instruction), ArchTarget.RISC_V)

    return make


@pytest.fixture
def emitter(make_emitter):
    return make_emitter(INSTRUCTIONS)


@pytest.fixture
def insts(emitter):
    return {inst.snake_name: inst for inst in emitter.insts}


@pytest.fixture
def memcpy_inst():
    return {"memcpy": (memcpy, ["rs1", "rs2"])}


@pytest.fixture
def insts_without_links(make_emitter):
    regs = register_file({0: [RegAttr.ZERO.attribute]})
    emitter = make_emitter(INSTRUCTIONS, regs=regs)
    return {inst.snake_name: inst for inst in emitter.insts}
