# lib/operand.py
# Operand model for LIRA IR

from lira.arch import Snippet


class Variable:
    def __init__(self, name: str, width: int):
        self.name: str = name
        self.width: int = width

    def __str__(self) -> str:
        return self.name


class Operand(Variable):
    def __init__(self, name: str, width: int, snippet: Snippet):
        super().__init__(name, width)
        self.snippet: Snippet = snippet
