# cpp/nodes.py

from lib.nodes import (
    CondEnv,
    Const,
    DynConst,
    EnvCall,
    Input,
    NodeImpl,
    Op,
    ReadReg,
    Output,
    SnippetCall,
    SysRegRead,
    SysRegWrite,
    WriteReg,
)
from lib.operand import Variable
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
    return f"""{decl(node.var)}
{node.var} = {node.source.name};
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
    lines = [decl(o) for o in node.outs]

    call = node.interface(node.inputs, node.outs[0] if len(node.outs) == 1 else None)
    if call.strip():
        lines.append(call)
    return "\n".join(lines)


@NodeImpl.serves(CondEnv)
def _cond_env(node: CondEnv) -> str:
    call = node.interface(node.inputs, node.outs[0] if node.outs else None)
    if not node.outs:
        return f"if ({node.cond}) {{\n{call}\n}}"

    if len(node.outs) > 1 or node.on_false:
        raise NotImplementedError(
            "cond.env with multiple outputs or fallback values is not "
            "supported by the C++ backend yet"
        )
    return f"{decl(node.outs[0])}\nif ({node.cond}) {{\n{call}\n}} else {{\n{node.outs[0]} = {node.on_false[0]};\n}}"


@NodeImpl.serves(SnippetCall)
def _snippet_call(node: SnippetCall) -> str:
    args = ", ".join(str(a) for a in node.args)
    name = node.snippet.name

    if not node.outs:
        return f"{name}({args});"

    if len(node.outs) == 1:
        return f"{decl(node.outs[0])}\n{node.outs[0]} = {name}({args});"

    outs = ", ".join(str(o) for o in node.outs)
    return f"auto [{outs}] = {name}({args});"


@NodeImpl.serves(Output)
def _output(node: Output) -> str:
    return f"return {node.value};"


@NodeImpl.serves(SysRegRead)
def _sys_reg_read(node: SysRegRead) -> str:
    return f"{decl(node.var)}\n{node.reg.read()}"


@NodeImpl.serves(SysRegWrite)
def _sys_reg_write(node: SysRegWrite) -> str:
    return node.reg.write(node.value)
