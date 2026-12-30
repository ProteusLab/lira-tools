# sim/gem5/emitter.py
# gem5 ISA description emission: the contexts rendering instruction semantics as
# bodies of StaticInst methods and the artifacts

from enum import Enum
from pathlib import Path
from typing import Dict, List

import cpp.base_ops
import cpp.nodes

from cpp.context import BaseContext, context, emit
from cpp.emitter import BaseEmitter
from cpp.isa import IsaEmitter
from cpp.nodes import decl
from cpp.types import OperandType
from lib.nodes import EnvCall, Input, ReadReg, WriteReg, render_nodes
from lib.target import ArchTarget
from lira.ir_std import StmtKind

from sim.gem5.instruction import Gem5Instruction
from sim.gem5.interface import MemInterface

GEM5_ARCHS = {ArchTarget.RISC_V: "riscv"}


def declare_out(node: EnvCall, code: str) -> str:
    if node.out is not None:
        return f"{decl(node.out)}\n{code}"
    return code


@context("Atomic")
class AtomicContext(BaseContext):
    @emit(StmtKind.INPUT)
    def input(self, node: Input) -> str:
        # Operands are members of the instruction class. Register numbers are
        # not used here: registers are accessed by the operand position.
        ctype = OperandType.gen(node.var.width)
        return f"[[maybe_unused]] {ctype} {node.var} = {node.source};"

    @emit(StmtKind.READ)
    def read(self, node: ReadReg) -> str:
        return f"""{decl(node.var)}
{node.var} = {node.reg.read()};"""

    @emit(StmtKind.WRITE)
    def write(self, node: WriteReg) -> str:
        return node.reg.write(node.value)

    @emit(StmtKind.ENV)
    def env(self, node: EnvCall) -> str:
        return declare_out(node, node.interface(node.inputs, node.out))


class Phase(Enum):
    INITIATE = "initiate"
    COMPLETE = "complete"


@context("Timing")
class TimingContext(AtomicContext):
    def __init__(self, phase: Phase):
        self.phase: Phase = phase

    @emit(StmtKind.ENV)
    def env(self, node: EnvCall) -> str:
        if not isinstance(node.interface, MemInterface):
            return super().env(node)
        if self.phase is Phase.INITIATE:
            code = node.interface.initiate(node.inputs, node.out)
        else:
            code = node.interface.complete(node.out)
        return declare_out(node, code)


@context("BranchTarget")
class BranchTargetContext(AtomicContext):
    """branchTarget(): there is no ExecContext, the PC is the argument."""

    @emit(StmtKind.ENV, "getPC")
    def get_pc(self, node: EnvCall) -> str:
        return declare_out(node, f"{node.out} = branch_pc.instAddr();")


class Gem5Emitter(BaseEmitter):
    FORMAT = "LiraInst"
    DECODER_CALL = "LiraDecoderCall"
    FORMATS = Path(__file__).parent / "formats.isa"

    def __init__(
        self,
        driver,
        arch_target: ArchTarget,
    ):
        super().__init__(driver, Path(__file__).parent / "templates")
        self.arch: str = GEM5_ARCHS[arch_target]
        if not all(isinstance(inst, Gem5Instruction) for inst in driver.insts):
            raise TypeError("the driver must be created with Gem5Instruction")
        self.insts: List[Gem5Instruction] = driver.insts

    def artifacts(self) -> Dict[Path, str]:
        return {
            Path("main.isa"): self._templates.render(
                name=Path("main.isa.jinja"),
                arch=self.arch,
                decoder_call=self.DECODER_CALL,
            ),
            Path("formats.isa"): self.FORMATS.read_text(),
            Path("decoder.isa"): self._templates.render(
                name=Path("decoder.isa.jinja"),
                format=self.FORMAT,
                decoder_call=self.DECODER_CALL,
                insts=self.insts,
                operand=IsaEmitter.operand,
                ctype=OperandType.gen,
                render=render_nodes,
                execute=AtomicContext(),
                initiate_acc=TimingContext(Phase.INITIATE),
                complete_acc=TimingContext(Phase.COMPLETE),
                branch_target=BranchTargetContext(),
            ),
        }
