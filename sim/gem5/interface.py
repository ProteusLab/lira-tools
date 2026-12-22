# sim/gem5/interface.py
# gem5 bindings of the LIRA environment functions

from abc import abstractmethod
from typing import ClassVar, List, Optional

from lib.interface import Interface
from lib.operand import Variable

from sim.gem5.flags import Flag


def check_fault(expr: str) -> str:
    # fault is declared at the beginning of every generated method
    return f"""fault = {expr};
if (fault != NoFault) return fault;"""


class Gem5Interface(Interface):
    # StaticInst flags implied by the side effect of the interface; everything
    # else is derived from the semantics (see properties.py).
    flags: ClassVar[List[Flag]] = []


class MemInterface(Gem5Interface):
    """Memory access: a single step in execute() (atomic CPU), or split into
    initiateAcc() and completeAcc() (timing, minor and O3 CPUs)."""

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


class GetPC(Gem5Interface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{out} = xc->pcState().instAddr();"


class SetPC(Gem5Interface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{{
  PCState new_pc = xc->pcState().as<PCState>();
  new_pc.npc({inputs[0]});
  xc->pcState(new_pc);
}}"""


class MemBarrier(Gem5Interface):
    flags: ClassVar[List[Flag]] = [Flag.IsReadBarrier, Flag.IsWriteBarrier]

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return ""


class InstBarrier(Gem5Interface):
    # Later instructions are squashed and fetched again, so that they see the
    # preceding stores to the code.
    flags: ClassVar[List[Flag]] = [
        Flag.IsNonSpeculative,
        Flag.IsSerializeAfter,
        Flag.IsSquashAfter,
    ]

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return ""
