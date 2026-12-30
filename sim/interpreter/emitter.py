# interpreter/emitter.py
# Interpreter code emission: the execution-technology context and the artifacts.

from pathlib import Path
from typing import Dict

import cpp.base_ops
import cpp.nodes

from cpp.context import BaseContext, context, emit
from cpp.emitter import BaseEmitter
from cpp.func import Func, snippet_funcs
from cpp.isa import IsaEmitter
from cpp.nodes import decl
from cpp.types import OperandType
from lib.nodes import EnvCall, ReadReg, WriteReg
from lib.snippets import called_snippets
from lira.arch import Register
from lira.ir_std import StmtKind

from sim.interpreter.interface import CpuInterface, GetPC, MemInterface, SetPC


class PC:
    def __init__(self, reg: Register, interfaces):
        self.reg = reg
        self.read_pc = interfaces["getPC"]
        self.write_pc = interfaces["setPC"]
        assert isinstance(self.read_pc, GetPC)
        assert isinstance(self.write_pc, SetPC)

    @property
    def name(self) -> str:
        return self.reg.name

    @property
    def width(self) -> int:
        return self.reg.width.lanes_base

    def read(self) -> str:
        return self.read_pc()

    def write(self, value) -> str:
        return self.write_pc(value)

    @property
    def definition(self) -> str:
        ctype = OperandType.gen(self.width)
        return f"""{ctype} m_{self.name}{{0}};
{self.read_pc.definition}
{self.write_pc.definition}"""


@context("Interpreter")
class InterpContext(BaseContext):
    @property
    def param(self) -> str:
        return ""

    @emit(StmtKind.ENV, "getPC")
    def read_pc(self, node: EnvCall) -> str:
        out = node.outs[0]
        return f"""{decl(out)}
{out} = m_hart->{self.pc.read()};"""

    @emit(StmtKind.ENV, "setPC")
    def write_pc(self, node: EnvCall) -> str:
        return f"m_hart->{self.pc.write(node.inputs[0])};"

    @emit(StmtKind.ENV)
    def env(self, node: EnvCall) -> str:
        out = node.outs[0] if node.outs else None
        call = node.interface(node.inputs, out)
        if isinstance(node.interface, MemInterface):
            access = "m_mem->"
        else:
            access = "m_hart->"

        if out is not None:
            return f"""{decl(out)}
{out} = {access}{call};"""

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
        ctx.pc = PC(self._driver.arch.pc, self._driver.interfaces)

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

        helpers = snippet_funcs(
            self._driver.index,
            called_snippets(self._driver.index, execs),
            ctx=ctx,
            interfaces=self._driver.interfaces,
            reg_files=self._driver.reg_files,
        )

        funcs = {**helpers, **execs}

        definitions = [model.definition for model in self._driver.reg_files.values()]
        definitions.append(ctx.pc.definition)
        rf_code = "\n".join(definitions)

        decls = [
            interface.declaration
            for interface in self._driver.interfaces
            if isinstance(interface, CpuInterface) and interface.declaration
        ]

        return {
            **IsaEmitter(self._driver).artifacts(),
            Path("execute.hh"): self._templates.render(
                name=Path("execute.hh.jinja"),
                insts=self._driver.insts,
                funcs=funcs,
            ),
            Path("execute.cc"): self._templates.render(
                name=Path("execute.cc.jinja"),
                insts=self._driver.insts,
                funcs=funcs,
            ),
            Path("hart.hh"): self._templates.render(
                name=Path("hart.hh.jinja"), rf_code=rf_code, decls=decls
            ),
        }
