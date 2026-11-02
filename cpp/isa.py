# cpp/isa.py
# C++ ISA naming conventions and the ISA header emitter.

from pathlib import Path
from typing import Dict

from lib.nodes import EnvCall

from cpp.emitter import BaseEmitter


class IsaEmitter(BaseEmitter):
    M_INSN = "insn"

    def __init__(self, driver):
        super().__init__(driver, Path(__file__).parent / "templates")

    @staticmethod
    def operand(index: int) -> str:
        return f"{IsaEmitter.M_INSN}.operand{index}"

    @staticmethod
    def _terminators(insts) -> set:
        terminators = set()
        for inst in insts:
            for node in inst.sem:
                if isinstance(node, EnvCall) and node.interface.is_terminator:
                    terminators.add(inst.name)
                    break
        return terminators

    def artifacts(self) -> Dict[Path, str]:
        num_operands = max(
            (len(inst.operands) for inst in self._driver.insts), default=0
        )
        return {
            Path("isa.hh"): self._templates.render(
                name=Path("isa.hh.jinja"),
                insts=self._driver.insts,
                num_operands=num_operands,
                terminators=self._terminators(self._driver.insts),
            )
        }
