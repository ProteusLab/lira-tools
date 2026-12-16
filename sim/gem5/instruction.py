# sim/gem5/instruction.py
# gem5 instruction: StaticInst properties and the nodes of every
# method generated for it

from typing import Dict, List, Optional, Set, Tuple

from lib.instruction import Instruction
from lib.nodes import EnvCall
from lib.operand import Operand, Variable
from lib.regfile import Register

from sim.gem5.interface import Gem5Interface, Load, MemInterface
from sim.gem5.properties import analyze, node_def, node_uses


class Gem5Instruction:
    def __init__(
        self,
        inst_id: int,
        base: Instruction,
        implicit_env: Dict[str, Gem5Interface],
        link_registers: Set[int],
    ):
        self.inst_id: int = inst_id
        self.base: Instruction = base

        self.execute: List[object] = list(base.sem)
        if base.snake_name in implicit_env:
            self.execute.append(EnvCall([], implicit_env[base.snake_name]))

        properties = analyze(self.execute, base.ilen)
        self.op_class: str = properties.gem5_op_class()
        self.flags, self.cond_flags = properties.gem5_flags(link_registers)
        self.control = properties.control

        self.mem: Optional[EnvCall] = self._find_mem()
        self.initiate_acc, self.complete_acc = self._split_acc()

    @property
    def name(self) -> str:
        return self.base.name

    @property
    def operands(self) -> List[Operand]:
        return self.base.operands

    @property
    def decode_snippets(self) -> List[str]:
        return self.base.decode_snippet

    @property
    def regs(self) -> List[Register]:
        return [op for op in self.operands if isinstance(op, Register)]

    @property
    def num_src(self) -> int:
        return sum(reg.src_pos is not None for reg in self.regs)

    @property
    def num_dst(self) -> int:
        return sum(reg.dst_pos is not None for reg in self.regs)

    @property
    def has_branch_target(self) -> bool:
        # O3 decode calls branchTarget() for IsDirectControl instructions
        return self.control is not None and self.control.direct

    @property
    def branch_target(self) -> List[object]:
        return self.control.taken_slice

    @property
    def taken(self) -> Variable:
        return self.control.taken

    def _find_mem(self) -> Optional[EnvCall]:
        accesses = [
            node
            for node in self.execute
            if isinstance(node, EnvCall) and isinstance(node.interface, MemInterface)
        ]
        if len(accesses) > 1:
            raise NotImplementedError(
                f"{self.name}: multiple memory accesses are not supported"
            )
        return accesses[0] if accesses else None

    def _split_acc(self) -> Tuple[List[object], List[object]]:
        if self.mem is None:
            return [], []

        pos = self.execute.index(self.mem)
        before, after = self.execute[:pos], self.execute[pos + 1 :]

        if not isinstance(self.mem.interface, Load):
            return self.execute, []

        # Values computed before the access are lost between the two methods:
        # recompute the ones used after it.
        live = {id(var) for node in after for var in node_uses(node)}
        recompute = []
        for node in reversed(before):
            var = node_def(node)
            if var is not None and id(var) in live:
                recompute.insert(0, node)
                live.update(id(used) for used in node_uses(node))
        return before + [self.mem], recompute + [self.mem] + after
