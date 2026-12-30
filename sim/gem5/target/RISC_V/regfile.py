# sim/gem5/target/RISC_V/regfile.py

from lib.attributes import RegAttr
from lib.regfile import Register, regfile_serves

from sim.gem5.regfile import RegFile


@regfile_serves("XRegs")
class XRegs(RegFile):
    reg_class = "intRegClass"

    def reg_id(self, reg: Register) -> str:
        # The zero register is never a dependency
        zero = " || ".join(f"{reg.name} == {i}" for i in self.indices(RegAttr.ZERO))
        return f"({zero}) ? RegId() : {super().reg_id(reg)}"
