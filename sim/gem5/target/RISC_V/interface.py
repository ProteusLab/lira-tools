# sim/gem5/target/RISC_V/interface.py

from typing import ClassVar, List, Optional

from lib.interface import interface_serves
from lib.operand import Variable

from sim.gem5.flags import Flag
from sim.gem5.interface import (
    Gem5Interface,
    GetPC,
    InstBarrier,
    Load,
    MemBarrier,
    SetPC,
    Store,
)

_VIRTUALIZED = """MISA misa = xc->readMiscReg(MISCREG_ISA);
bool virtualized = misa.rvh ? virtualizationEnabled(xc) : false;"""


class SysCall(Gem5Interface):
    flags: ClassVar[List[Flag]] = [
        Flag.IsSerializeAfter,
        Flag.IsNonSpeculative,
        Flag.IsSyscall,
    ]

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{_VIRTUALIZED}
return std::make_shared<SyscallFault>(
(PrivilegeMode)xc->readMiscReg(MISCREG_PRV), virtualized);"""


class Breakpoint(Gem5Interface):
    flags: ClassVar[List[Flag]] = [Flag.IsSerializeAfter, Flag.IsNonSpeculative]

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{_VIRTUALIZED}
return std::make_shared<BreakpointFault>(xc->pcState(), virtualized);"""


# Bindings of the IR environment functions
interface_serves("readMem8")(Load)
interface_serves("readMem16")(Load)
interface_serves("readMem32")(Load)
interface_serves("writeMem8")(Store)
interface_serves("writeMem16")(Store)
interface_serves("writeMem32")(Store)
interface_serves("sysCall")(SysCall)
interface_serves("breakPoint")(Breakpoint)
interface_serves("memBarrier")(MemBarrier)
interface_serves("instBarrier")(InstBarrier)
interface_serves("getPC")(GetPC)
interface_serves("setPC")(SetPC)
