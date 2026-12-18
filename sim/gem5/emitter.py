# sim/gem5/emitter.py
# gem5 ISA description emission: the contexts rendering instruction semantics as
# bodies of StaticInst methods and the artifacts

from enum import Enum
from pathlib import Path
from typing import Dict, List, Set

import cpp.base_ops
import cpp.nodes

from cpp.context import BaseContext, context, emit
from cpp.emitter import BaseEmitter
from cpp.isa import IsaEmitter
from cpp.nodes import decl
from cpp.types import OperandType
from lib.nodes import EnvCall, Input, ReadReg, WriteReg, render_nodes
from lira.ir_std import StmtKind

from sim.gem5.instruction import Gem5Instruction
from sim.gem5.isa import Gem5ISADescCtx
from sim.gem5.interface import GetPC, MemInterface


@context("Atomic")
class AtomicContext(BaseContext):
    """execute(): the whole instruction at once, memory accesses included.

    Atomic memory mode (AtomicSimpleCPU). The timing CPUs call it for the
    instructions without memory accesses."""

    def call(self, node: EnvCall) -> str:
        return node.interface(node.inputs, node.out)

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
        code = self.call(node)
        if node.out is not None:
            return f"{decl(node.out)}\n{code}"
        return code


class Phase(Enum):
    INITIATE = "initiate"
    COMPLETE = "complete"


@context("Timing")
class TimingContext(AtomicContext):
    """initiateAcc() and completeAcc(): a memory access split into the request
    and the response.

    Timing memory mode (TimingSimpleCPU, MinorCPU, O3CPU)."""

    def __init__(self, phase: Phase):
        self.phase: Phase = phase

    def call(self, node: EnvCall) -> str:
        if not isinstance(node.interface, MemInterface):
            return super().call(node)
        if self.phase is Phase.INITIATE:
            return node.interface.initiate(node.inputs, node.out)
        return node.interface.complete(node.out)


@context("BranchTarget")
class BranchTargetContext(AtomicContext):
    """branchTarget(): there is no ExecContext, the PC is the argument."""

    def call(self, node: EnvCall) -> str:
        if isinstance(node.interface, GetPC):
            return f"{node.out} = branch_pc.instAddr();"
        return super().call(node)


class Gem5Emitter(BaseEmitter):
    # Instruction format of formats and the value the decode block of
    # decoder.isa switches over, defined in main.isa
    FORMAT = "LiraInst"
    DECODER_CALL = "LiraDecoderCall"

    def __init__(
        self,
        driver,
        link_registers: Set[int],
        isa: Gem5ISADescCtx,
    ):
        super().__init__(driver, Path(__file__).parent / "templates")
        self.isa: Gem5ISADescCtx = isa
        self.insts: List[Gem5Instruction] = [
            Gem5Instruction(inst_id, inst, link_registers)
            for inst_id, inst in enumerate(driver.insts)
        ]

    def artifacts(self) -> Dict[Path, str]:
        names = dict(isa=self.isa, format=self.FORMAT, decoder_call=self.DECODER_CALL)
        return {
            Path("main.isa"): self._templates.render(
                name=Path("main.isa.jinja"), **names
            ),
            Path("formats.isa"): self._templates.render(
                name=Path("formats.isa.jinja"), **names
            ),
            Path("decoder.isa"): self._templates.render(
                name=Path("decoder.isa.jinja"),
                **names,
                insts=self.insts,
                insn=IsaEmitter.M_INSN,
                operand=IsaEmitter.operand,
                ctype=OperandType.gen,
                render=render_nodes,
                execute=AtomicContext(),
                initiate_acc=TimingContext(Phase.INITIATE),
                complete_acc=TimingContext(Phase.COMPLETE),
                branch_target=BranchTargetContext(),
            ),
        }
