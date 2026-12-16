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

    def reg_id(self, reg: Register) -> str:
        reg_id = f"{self.reg_class}[{reg.name}]"
        zero = [
            i
            for i, r in enumerate(self.rf.regs)
            if has_reg_attr(r.attributes, RegAttr.ZERO)
        ]
        if not zero:
            return reg_id
        cond = " || ".join(f"{reg.name} == {i}" for i in zero)
        return f"({cond}) ? RegId() : {reg_id}"

    def wiring(self, reg: Register) -> str:
        code = ""
        if reg.src_pos is not None:
            code += (
                f"setSrcRegIdx({reg.src_pos}, {self.reg_id(reg)});\n_numSrcRegs++;\n"
            )
        if reg.dst_pos is not None:
            code += (
                f"setDestRegIdx({reg.dst_pos}, {self.reg_id(reg)});\n_numDestRegs++;\n"
            )
        return code
