# cpp/nodes.py

from lib.nodes import (
    Const,
    DynConst,
    EnvCall,
    Input,
    NodeImpl,
    Op,
    ReadReg,
    Output,
    WriteReg,
)
from lib.operand import Operand, Variable
from lib.regfile import Register

from cpp.context import BaseContext
from cpp.types import OperandType


def _cpp_type(var: Variable) -> str:
    return OperandType.gen(var.width)


def decl(var: Variable) -> str:
    return f"{_cpp_type(var)} {var.name}{{0}};"


@NodeImpl.serves(Const)
def _const(node: Const) -> str:
    return f"{_cpp_type(node.var)} {node.var} = {node.value};"


@NodeImpl.serves(DynConst)
def _dyn_const(node: DynConst) -> str:
    return f"""{decl(node.out)}
{node.out} = {BaseContext.parameter_name}.{node.name};
"""


@NodeImpl.serves(Input)
def _input(node: Input) -> str:
    if isinstance(node.source, Operand):
        return ""
    return f"""{decl(node.var)}
{node.var} = {node.source};
"""


@NodeImpl.serves(Op)
def _op(node: Op) -> str:
    from cpp.func import Func

    return f"""{decl(node.out)}
{node.out} = {Func.from_op(node.op)(*node.args)};
"""


@NodeImpl.serves(ReadReg)
def _read_reg(node: ReadReg) -> str:
    return node.reg.read()


@NodeImpl.serves(WriteReg)
def _write_reg(node: WriteReg) -> str:
    return node.reg.write(node.value)


@NodeImpl.serves(EnvCall)
def _env_call(node: EnvCall) -> str:
    return node.interface(node.inputs, node.out)


@NodeImpl.serves(Output)
def _output(node: Output) -> str:
    return f"return {node.value};"
