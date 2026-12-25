# sim/gem5/target/RISC_V/interface.py

from typing import List, Optional

from lib.interface import Interface, interface_serves
from lib.operand import Variable

from sim.gem5.interface import Barrier, GetPC, Load, SetPC, Store

_VIRTUALIZED = """MISA misa = xc->readMiscReg(MISCREG_ISA);
bool virtualized = misa.rvh ? virtualizationEnabled(xc) : false;"""


class SysCall(Interface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{_VIRTUALIZED}
return std::make_shared<SyscallFault>(
(PrivilegeMode)xc->readMiscReg(MISCREG_PRV), virtualized);"""


class Breakpoint(Interface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{_VIRTUALIZED}
return std::make_shared<BreakpointFault>(xc->pcState(), virtualized);"""


# Protea ADL bindings
interface_serves("readMem8")(Load)
interface_serves("readMem16")(Load)
interface_serves("readMem32")(Load)
interface_serves("writeMem8")(Store)
interface_serves("writeMem16")(Store)
interface_serves("writeMem32")(Store)
interface_serves("sysCall")(SysCall)
interface_serves("breakPoint")(Breakpoint)
interface_serves("memBarrier")(Barrier)
interface_serves("instBarrier")(Barrier)
interface_serves("getPC")(GetPC)
interface_serves("setPC")(SetPC)
