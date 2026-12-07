# interpreter/emitter.py
# Interpreter code emission: the execution-technology context and the artifacts.

from pathlib import Path
from typing import Dict

import cpp.base_ops
import cpp.nodes

from cpp.context import BaseContext, context, emit
from cpp.emitter import BaseEmitter
from cpp.func import Func
from cpp.isa import IsaEmitter
from cpp.nodes import decl
from cpp.types import OperandType
from lib.nodes import EnvCall, ReadReg, WriteReg
from lira.arch import Register
from lira.ir_std import StmtKind

from interpreter.interface import CpuInterface, MemInterface


class PC:
    def __init__(self, reg: Register):
        self.reg = reg

    @property
    def name(self) -> str:
        return self.reg.name

    @property
    def width(self) -> int:
        return self.reg.width.lanes_base

    @property
    def read_port(self) -> str:
        return f"get{self.name}"

    @property
    def write_port(self) -> str:
        return f"set{self.name}"

    @property
    def definition(self) -> str:
        ctype = OperandType.gen(self.width)
        return f"""{ctype} m_{self.name}{{0}};
                   {ctype} {self.read_port}() const {{ return m_{self.name}; }}
                   void {self.write_port}({ctype} value) {{ m_{self.name} = value; }}"""


@context("Interpreter")
class InterpContext(BaseContext):
    @property
    def param(self) -> str:
        return ""

    @emit(StmtKind.ENV)
    def env(self, node: EnvCall) -> str:
        call = node.interface(node.inputs, node.out)
        if isinstance(node.interface, MemInterface):
            access = "m_mem->"
        else:
            access = "m_hart->"

        if node.out is not None:
            return f"""{decl(node.out)}
{node.out} = {access}{call};"""

        return f"{access}{call};"

    @emit(StmtKind.READ)
    def read(self, node: ReadReg) -> str:
        return f"""{decl(node.var)}
{node.var} = m_hart->{node.reg.read()};"""

    @emit(StmtKind.WRITE)
    def write(self, node: WriteReg) -> str:
        return f"m_hart->{node.reg.write(node.value)};"


class InterpEmitter(BaseEmitter):
    def __init__(self, driver):
        super().__init__(driver, Path(__file__).parent / "templates")

    def artifacts(self) -> Dict[Path, str]:
        ctx = InterpContext()
        ctx.pc = PC(self._driver.arch.pc) if self._driver.arch.pc is not None else None

        if ctx.pc is None:
            raise ValueError("no PC model registered for the architecture")

        execs = dict()

        for inst in self._driver.insts:
            execs[inst.semantic] = Func.from_snippet(
                self._driver.index.snippet[inst.semantic],
                self._driver.index,
                params=inst.operands,
                ctx=ctx,
                interfaces=self._driver.interfaces,
                reg_files=self._driver.reg_files,
            )

        definitions = [model.definition for model in self._driver.reg_files.values()]
        definitions.append(ctx.pc.definition)
        rf_code = "\n".join(definitions)

        decls = [
            interface.declaration
            for interface in self._driver.interfaces
            if isinstance(interface, CpuInterface)
        ]

        return {
            **IsaEmitter(self._driver).artifacts(),
            Path("execute.hh"): self._templates.render(
                name=Path("execute.hh.jinja"),
                insts=self._driver.insts,
                funcs=execs,
            ),
            Path("execute.cc"): self._templates.render(
                name=Path("execute.cc.jinja"),
                insts=self._driver.insts,
                funcs=execs,
            ),
            Path("hart.hh"): self._templates.render(
                name=Path("hart.hh.jinja"), rf_code=rf_code, decls=decls
            ),
        }
