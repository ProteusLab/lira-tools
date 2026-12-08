# interpreter/target/RISC_V/regfile.py

from lib.attributes import RegAttr, has_reg_attr
from lib.regfile import regfile_serves

from cpu_sim.interpreter.regfile import RegFile


@regfile_serves("XRegs")
class XRegs(RegFile):
    @property
    def write_guard(self) -> str:
        return "".join(
            f"if (reg == {i}) return; // {reg.name} is hardwired to zero\n"
            for i, reg in enumerate(self.rf.regs)
            if has_reg_attr(reg.attributes, RegAttr.ZERO)
        )

    @property
    def read_guard(self) -> str:
        return "".join(
            f"if (reg == {i}) return 0; // {reg.name} is hardwired to zero\n"
            for i, reg in enumerate(self.rf.regs)
            if has_reg_attr(reg.attributes, RegAttr.ZERO)
        )
