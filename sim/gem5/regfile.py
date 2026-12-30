from typing import ClassVar, List

from lib.attributes import RegAttr
from lib.operand import Variable
from lib.regfile import IRegFile, Register


class RegFile(IRegFile):
    reg_class: ClassVar[str]

    def read(self, reg: Register) -> str:
        return f"xc->getRegOperand(this, {reg.src_pos})"

    def write(self, reg: Register, value: Variable) -> str:
        return f"""xc->setRegOperand(this, {reg.dst_pos}, {value});
if (traceData) {{ traceData->setData({self.reg_class}, {value}); }}"""

    def indices(self, member: RegAttr) -> List[int]:
        """Numbers of the registers marked with the attribute."""
        return [i for i, r in enumerate(self.rf.regs) if member.is_in(r.attributes)]

    def reg_id(self, reg: Register) -> str:
        return f"{self.reg_class}[{reg.name}]"
