from typing import List

from lib.attributes import RegAttr, has_reg_attr
from lib.operand import Variable
from lib.regfile import IRegFile, Register


class RegFile(IRegFile):
    reg_class = "intRegClass"

    def read(self, reg: Register) -> str:
        return f"xc->getRegOperand(this, {reg.src_pos})"

    def write(self, reg: Register, value: Variable) -> str:
        return f"""xc->setRegOperand(this, {reg.dst_pos}, {value});
if (traceData) {{ traceData->setData({self.reg_class}, {value}); }}"""

    def indices(self, member: RegAttr) -> List[int]:
        """Numbers of the registers marked with the attribute."""
        return [
            i for i, r in enumerate(self.rf.regs) if has_reg_attr(r.attributes, member)
        ]

    def reg_id(self, reg: Register) -> str:
        reg_id = f"{self.reg_class}[{reg.name}]"
        zero = self.indices(RegAttr.ZERO)
        if not zero:
            return reg_id
        cond = " || ".join(f"{reg.name} == {i}" for i in zero)
        return f"({cond}) ? RegId() : {reg_id}"
