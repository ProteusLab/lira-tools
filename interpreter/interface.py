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
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{self.name}()"

    @property
    def declaration(self) -> str:
        t = OperandType.gen(self.outputs[0])
        return f"{t} {self.name}() const;"


class SetPC(CpuInterface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{self.name}({inputs[0]})"

    @property
    def is_terminator(self) -> bool:
        return True

    @property
    def declaration(self) -> str:
        t = OperandType.gen(self.inputs[0])
        return f"void {self.name}(const {t} value);"


class SysCall(CpuInterface):
    def __call__(self, inputs: List[Variable], out: Optional[Variable] = None) -> str:
        return f"{self.name}()"

    @property
    def is_terminator(self) -> bool:
        return True

    @property
    def declaration(self) -> str:
        return f"void {self.name}();"
