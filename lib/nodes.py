# lib/nodes.py
# Data-flow nodes produced by the semantic builder

from typing import Callable, Dict, List, Optional

from lira.arch import Operation, Snippet

from lib.operand import Operand, Variable
from lib.regfile import Register, SysReg
from lib.interface import Interface


class NodeImpl:
    _impl: Dict[type, Callable] = {}

    @classmethod
    def serves(cls, base):
        def decorator(fn):
            cls._impl[base] = fn
            return fn

        return decorator

    @classmethod
    def render(cls, node) -> str:
        fn = cls._impl.get(type(node))
        if fn is None:
            raise NotImplementedError(
                f"{type(node).__name__} has no backend rendering registered"
            )
        return fn(node)


class Raw:
    def __init__(self, stmt):
        self.stmt = stmt
        self.shape = stmt.shape


def render_nodes(nodes: List, ctx=None) -> str:
    out = []
    for node in nodes:
        key = getattr(node, "_stmt_key", None)
        handler = ctx.handler(key) if ctx is not None and key is not None else None
        if handler is not None:
            out.append(handler(ctx, node))
            continue
        out.append(NodeImpl.render(node))
    return "\n".join(p for p in out if p)


class Input:
    def __init__(self, var: Variable, source: Operand):
        self.var: Variable = var
        self.source: Operand = source


class Const:
    def __init__(self, var: Variable, value: str):
        self.var: Variable = var
        self.value: str = value


class Op:
    def __init__(self, out: Variable, op: Operation, args: List[Variable]):
        self.out: Variable = out
        self.op: Operation = op
        self.args: List[Variable] = args


class ReadReg:
    def __init__(self, reg: Register, var: Variable):
        self.reg: Register = reg
        self.var: Variable = var


class WriteReg:
    def __init__(self, reg: Register, value: Variable):
        self.reg: Register = reg
        self.value: Variable = value


class EnvCall:
    def __init__(
        self,
        inputs: List[Variable],
        interface: Interface,
        outs: Optional[List[Variable]] = None,
    ):
        self.inputs: List[Variable] = inputs
        self.interface: Interface = interface
        self.outs: List[Variable] = outs or []


class CondEnv(EnvCall):
    def __init__(
        self,
        cond: Variable,
        inputs: List[Variable],
        on_false: List[Variable],
        interface: Interface,
        outs: List[Variable],
    ):
        super().__init__(inputs, interface, outs)
        self.cond: Variable = cond
        self.on_false: List[Variable] = on_false


class SnippetCall:
    def __init__(self, snippet: Snippet, args: List[Variable], outs: List[Variable]):
        self.snippet: Snippet = snippet
        self.args: List[Variable] = args
        self.outs: List[Variable] = outs


class Output:
    def __init__(self, value: Variable):
        self.value: Variable = value


class SysRegRead:
    def __init__(self, reg: SysReg, var: Variable):
        self.reg: SysReg = reg
        self.var: Variable = var


class SysRegWrite:
    def __init__(self, reg: SysReg, value: Variable):
        self.reg: SysReg = reg
        self.value: Variable = value


class DynConst:
    def __init__(self, out: Variable, shape, name: str):
        self.out: Variable = out
        self.shape = shape
        self.name: str = name
