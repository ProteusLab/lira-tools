# sim/gem5/emitter.py
# gem5 ISA description emission: the contexts rendering instruction semantics as
# bodies of StaticInst methods and the artifacts

from pathlib import Path
from typing import Dict, List, Set

import cpp.base_ops
import cpp.nodes

from cpp.context import BaseContext, context, emit
from cpp.emitter import BaseEmitter
from cpp.func import snippet_funcs
from cpp.nodes import decl
from cpp.types import OperandType
from lib.nodes import EnvCall, Input, ReadReg, WriteReg, render_nodes
from lira.ir_std import StmtKind

from sim.gem5.instruction import Gem5Instruction
from sim.gem5.interface import Gem5Interface, GetPC, MemInterface


@context("Execute")
class ExecuteContext(BaseContext):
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
        if not isinstance(node.interface, Gem5Interface):
            raise NotImplementedError(
                f"env function '{node.interface.name}' has no gem5 interface"
            )
        code = self.call(node)
        if node.out is not None:
            return f"{decl(node.out)}\n{code}"
        return code


@context("InitiateAcc")
class InitiateAccContext(ExecuteContext):
    """initiateAcc(): sends the memory request."""

    def call(self, node: EnvCall) -> str:
        if isinstance(node.interface, MemInterface):
            return node.interface.initiate(node.inputs, node.out)
        return super().call(node)


@context("CompleteAcc")
class CompleteAccContext(ExecuteContext):
    """completeAcc(): takes the loaded value from the response packet."""

    def call(self, node: EnvCall) -> str:
        if isinstance(node.interface, MemInterface):
            return node.interface.complete(node.out)
        return super().call(node)


@context("BranchTarget")
class BranchTargetContext(ExecuteContext):
    """branchTarget(): there is no ExecContext, the PC is the argument."""

    def call(self, node: EnvCall) -> str:
        if isinstance(node.interface, GetPC):
            return f"{node.out} = branch_pc.instAddr();"
        return super().call(node)


class Gem5Emitter(BaseEmitter):
    def __init__(
        self,
        driver,
        implicit_env: Dict[str, Gem5Interface],
        link_registers: Set[int],
    ):
        super().__init__(driver, Path(__file__).parent / "templates")
        self.insts: List[Gem5Instruction] = [
            Gem5Instruction(inst_id, inst, implicit_env, link_registers)
            for inst_id, inst in enumerate(driver.insts)
        ]

    def artifacts(self) -> Dict[Path, str]:
        decodes = snippet_funcs(
            self._driver.index,
            (name for inst in self.insts for name in inst.decode_snippets),
        )

        return {
            Path("decoder_protea.isa"): self._templates.render(
                name=Path("decoder.isa.jinja"),
                insts=self.insts,
                decodes=decodes,
                ctype=OperandType.gen,
                render=render_nodes,
                execute=ExecuteContext(),
                initiate_acc=InitiateAccContext(),
                complete_acc=CompleteAccContext(),
                branch_target=BranchTargetContext(),
            ),
            Path("gem5_decoder.hh"): self._templates.render(
                name=Path("gem5_decoder.hh.jinja"),
                insts=self.insts,
                decodes=decodes,
            ),
        }
