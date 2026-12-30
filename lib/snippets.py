# lib/snippets.py

from typing import Iterable, Set

from lira.arch_utils import ArchIndex
from lira.ir_std import StmtSnippet


def called_snippets(index: ArchIndex, names: Iterable[str]) -> Set[str]:
    called: Set[str] = set()

    def visit(name: str) -> None:
        for stmt in index.snippet[name].seq.stmts:
            if stmt.kind == StmtSnippet.kind and stmt.specifier not in called:
                called.add(stmt.specifier)
                visit(stmt.specifier)

    for name in names:
        visit(name)
    return called
