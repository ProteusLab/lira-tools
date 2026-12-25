# lib/attributes.py

from enum import Enum

from lira.arch import Attribute


class AttrEnum(str, Enum):
    @property
    def attribute(self) -> Attribute:
        return Attribute(type(self).__name__, self.value)

    def is_in(self, attrs: list[Attribute]) -> bool:
        return self.attribute in attrs


class RegAttr(AttrEnum):
    PC = "program_counter"
    ZERO = "zero"
    LINK = "link"


class InterfaceAttr(AttrEnum):
    TRAP = "trap"
    SYS = "sys"
    MEM_READ = "mem_read"
    MEM_WRITE = "mem_write"
    BARRIER = "barrier"
