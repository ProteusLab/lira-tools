# sim/gem5/interface.py
# gem5 bindings of the LIRA environment functions

from abc import abstractmethod
from typing import List, Optional

from lib.interface import Interface
from lib.operand import Variable


def check_fault(expr: str) -> str:
    # fault is declared at the beginning of every generated method
    return f"""fault = {expr};
if (fault != NoFault) return fault;"""


class MemInterface(Interface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return self.atomic(inputs, out)

    @abstractmethod
    def atomic(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        pass

    @abstractmethod
    def initiate(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        pass

    @abstractmethod
    def complete(self, out: Optional[Variable] = None) -> str:
        pass


class Load(MemInterface):
    def atomic(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return check_fault(f"readMemAtomicLE(xc, traceData, {inputs[0]}, {out}, 0)")

    def initiate(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return check_fault(f"initiateMemRead(xc, traceData, {inputs[0]}, {out}, 0)")

    def complete(self, out: Optional[Variable] = None) -> str:
        return f"getMemLE(pkt, {out}, traceData);"


class Store(MemInterface):
    def atomic(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        addr, data = inputs
        return check_fault(
            f"writeMemAtomicLE(xc, traceData, {data}, {addr}, 0, nullptr)"
        )

    def initiate(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        addr, data = inputs
        return check_fault(
            f"writeMemTimingLE(xc, traceData, {data}, {addr}, 0, nullptr)"
        )

    def complete(self, out: Optional[Variable] = None) -> str:
        return ""


class GetPC(Interface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{out} = xc->pcState().instAddr();"


class SetPC(Interface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{{
  PCState new_pc = xc->pcState().as<PCState>();
  new_pc.npc({inputs[0]});
  xc->pcState(new_pc);
}}"""


class Barrier(Interface):
    # No code: a barrier is only expressed by the instruction flags
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return ""
