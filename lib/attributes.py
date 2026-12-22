# lib/attributes.py

from enum import Enum

from lira.arch import Attribute


class RegAttr(str, Enum):
    PC = "program_counter"
    ZERO = "zero"
    LINK = "link"


PC_ATTR = Attribute(RegAttr.__name__, RegAttr.PC.value)
ZERO_ATTR = Attribute(RegAttr.__name__, RegAttr.ZERO.value)
LINK_ATTR = Attribute(RegAttr.__name__, RegAttr.LINK.value)


def is_reg_attr(attr: Attribute, member: RegAttr) -> bool:
    return attr.name == RegAttr.__name__ and attr.value == member


def has_reg_attr(attrs: list[Attribute], member: RegAttr) -> bool:
    return any(is_reg_attr(attr, member) for attr in attrs)
