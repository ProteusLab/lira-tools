"""Iterative (stack-based) traversal of the ASL AST."""

import dataclasses
from types import GeneratorType
from typing import Any, Iterator

from asl2lira.ast import nodes as A


def _is_node(x: Any) -> bool:
    return dataclasses.is_dataclass(x)


def _walk_field(v: Any) -> Iterator[Any]:
    """Yield nodes inside an arbitrary container *v* (nested lists/tuples)."""
    if _is_node(v):
        yield v
    elif isinstance(v, (list, tuple)):
        for item in v:
            yield from _walk_field(item)


def children(node: Any) -> Iterator[Any]:
    """Direct child AST nodes of *node*"""
    for f in dataclasses.fields(node):
        if f.name == "pos":
            continue
        yield from _walk_field(getattr(node, f.name))


def iter_nodes(node: Any) -> Iterator[Any]:
    """Yield every node in the subtree rooted at *node* (pre-order)."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(reversed(n))
            continue
        if not _is_node(n):
            continue
        yield n
        stack.extend(reversed(list(children(n))))


def iter_exprs(node: Any) -> Iterator[A.Expr]:
    """Yield every A.Expr in the subtree (pre-order)."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(reversed(n))
            continue
        if not isinstance(n, A.Expr):
            continue
        yield n
        stack.extend(reversed([c for c in children(n)
                               if isinstance(c, A.Expr)]))


class VisitorBase:
    """Stack-based visitor with per-node-type generator methods."""

    def __init__(self):
        self._result: Any = None

    def visit(self, node: Any) -> Any:
        if not self._is_target(node):
            return node
        stack: list[Any] = [node]
        last_result: Any = None
        root_result: Any = None
        while stack:
            try:
                last = stack[-1]
                if isinstance(last, GeneratorType):
                    stack.append(last.send(last_result))
                    last_result = None
                elif self._is_target(last):
                    stack.append(self._visit(stack.pop()))
                else:
                    last_result = stack.pop()
            except StopIteration as exc:
                # a generator finished: its return value is the result of
                # that subtree; hand it to the parent generator.
                stack.pop()
                last_result = exc.value
                if not stack:
                    root_result = exc.value
        return root_result

    def _is_target(self, node: Any) -> bool:
        return _is_node(node)

    def _visit(self, node: Any) -> Any:
        method_name = "visit_" + self._node_name(node)
        method = getattr(self, method_name, None)
        if method is None:
            method = self._generic_visit
        return method(node)

    def _generic_visit(self, node: Any) -> Iterator[Any]:
        yield from children(node)

    def _node_name(self, node: Any) -> str:
        return type(node).__name__
