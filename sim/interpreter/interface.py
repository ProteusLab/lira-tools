# interpreter/interface.py

from typing import List, Optional

from lib.interface import Interface
from lib.operand import Variable

from cpp.types import OperandType


class CpuInterface(Interface):
    @property
    def is_terminator(self) -> bool:
        return False

    @property
    def declaration(self) -> str:
        return ""


class MemInterface(Interface):
    @property
    def is_terminator(self) -> bool:
        return False


class ReadMem(MemInterface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        t = OperandType.gen(out.width)
        return f"read<{t}>({inputs[0]})"


class WriteMem(MemInterface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        t = OperandType.gen(inputs[1].width)
        return f"write<{t}>({inputs[0]}, {inputs[1]})"


class GetPC(CpuInterface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self) -> str:
        return f"{self.name}()"

    @property
    def definition(self) -> str:
        t = OperandType.gen(self.pc.width.lanes_base)
        return f"{t} {self.name}() const {{ return m_{self.pc.name}; }}"


class SetPC(CpuInterface):
    def __init__(self, func, pc=None):
        super().__init__(func)
        self.pc = pc

    def __call__(self, value: Variable) -> str:
        return f"{self.name}({value})"

    @property
    def is_terminator(self) -> bool:
        return True

    @property
    def definition(self) -> str:
        t = OperandType.gen(self.pc.width.lanes_base)
        return f"void {self.name}(const {t} value) {{ m_{self.pc.name} = value; }}"


class SysCall(CpuInterface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{self.name}()"

    @property
    def is_terminator(self) -> bool:
        return True

    @property
    def declaration(self) -> str:
        return f"void {self.name}();"


class CpuHook(CpuInterface):
    """CPU hook interface: breakPoint/memBarrier/instBarrier.

    Rendered as a plain hart call; the hart provides the actual behavior
    (trap for breakPoint, no-ops for the barriers in the interpreter).
    """

    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{self.name}()"

    @property
    def declaration(self) -> str:
        return f"void {self.name}();"
