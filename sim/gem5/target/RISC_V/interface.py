# sim/gem5/target/RISC_V/interface.py

from typing import ClassVar, Dict, List, Optional

from lira.arch import EnvironmentFunction

from lib.interface import interface_serves
from lib.operand import Variable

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
    flags: ClassVar[List[str]] = ["IsSerializeAfter", "IsNonSpeculative", "IsSyscall"]

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"""{_VIRTUALIZED}
return std::make_shared<SyscallFault>(
(PrivilegeMode)xc->readMiscReg(MISCREG_PRV), virtualized);"""


class Breakpoint(Gem5Interface):
    flags: ClassVar[List[str]] = ["IsSerializeAfter", "IsNonSpeculative"]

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
interface_serves("getPC")(GetPC)
interface_serves("setPC")(SetPC)

# Instructions with empty semantics in the ADL: instruction name -> interface to
# call at the end of its semantics. These functions are not in the IR, so they
# are not registered.
IMPLICIT_ENV: Dict[str, Gem5Interface] = {
    "ebreak": Breakpoint(EnvironmentFunction("breakPoint", [], [], [])),
    "fence": MemBarrier(EnvironmentFunction("memBarrier", [], [], [])),
    "fence_i": InstBarrier(EnvironmentFunction("instBarrier", [], [], [])),
}
