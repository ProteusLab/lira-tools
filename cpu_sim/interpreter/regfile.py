# interpreter/regfile.py

# Interpreter CPU-state register-file models

from lib.operand import Variable
from lib.regfile import Register
from lib.regfile import IRegFile

from cpp.types import OperandType


class RegFile(IRegFile):
    @property
    def read_guard(self) -> str:
        return ""

    @property
    def write_guard(self) -> str:
        return ""

    @property
    def definition(self) -> str:
        rf = self.rf
        ctype = OperandType.gen(rf.reg_size.lanes_base)
        return f"""
std::array<{ctype}, {len(rf.regs)}> m_{rf.name}{{}};

// Write register function for {rf.name}
template<std::integral T>
void {self.write_port}(const std::size_t reg, const T value) {{
    {self.write_guard}
    m_{rf.name}[reg] = value;
}}

// Read register function for {rf.name}
template<std::integral T>
T {self.read_port}(const std::size_t reg) const {{
    {self.read_guard}
    return static_cast<T>(m_{rf.name}[reg]);
}}
"""

    def read(self, reg: Register) -> str:
        t = OperandType.gen(reg.width)
        return f"{self.read_port}<{t}>({reg})"

    def write(self, reg: Register, value: Variable) -> str:
        return f"{self.write_port}({reg}, {value})"
