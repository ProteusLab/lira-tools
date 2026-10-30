# lib/instruction.py

from typing import List

from lira.arch import Instruction as ArchInstruction

from lib.operand import Operand


class Instruction:
    def __init__(
        self,
        sem: List[object],
        operands: List[Operand],
        base: ArchInstruction,
    ):
        self.sem: List[object] = sem
        self.operands: List[Operand] = operands
        self.base: ArchInstruction = base

    @property
    def name(self) -> str:
        return self.base.name.upper()

    @property
    def snake_name(self) -> str:
        return self.base.name

    @property
    def semantic(self) -> str:
        return self.base.semantic

    @property
    def constraint_decode(self) -> str:
        return self.base.encoding.constraint_decode

    @property
    def decode_snippet(self) -> List[str]:
        return self.base.encoding.decode

    @property
    def encode_snippet(self) -> str:
        return self.base.encoding.encode

    @property
    def operand_names(self) -> List[str]:
        return self.base.operand_names

    @property
    def operand_sizes(self) -> List[int]:
        return self.base.operand_sizes

    @property
    def ilen(self) -> int:
        return self.base.encoding.encoded_size // 8
