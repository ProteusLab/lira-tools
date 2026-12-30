# lib/builders.py

from typing import Dict, List, Optional, Tuple

from lira.arch import Instruction as ArchInstruction
from lira.arch_utils import ArchIndex
from lira.ir import Shape, Statement, StatementSeq
from lira.ir_std import (
    StmtCondEnv,
    StmtConst,
    StmtDynConst,
    StmtEnv,
    StmtInput,
    StmtOp,
    StmtOutput,
    StmtRead,
    StmtWrite,
)

from lib.nodes import (
    CondEnv,
    Const,
    DynConst,
    EnvCall,
    Input,
    Op,
    Output,
    Raw,
    ReadReg,
    SnippetCall,
    SysRegRead,
    SysRegWrite,
    WriteReg,
)
from lib.interface import InterfacesRegistry
from lib.operand import Operand, Variable
from lib.regfile import Register, RegFileRegistry, SysReg


class CodeBuilder:
    def __init__(
        self,
        index: ArchIndex,
        interfaces: InterfacesRegistry,
        reg_files: RegFileRegistry,
        inputs: Optional[List[Variable]] = None,
        insn: Optional[ArchInstruction] = None,
    ):
        self.index: ArchIndex = index
        self.inputs: List[Variable] = inputs or []
        self.interfaces = interfaces
        self.reg_files = reg_files
        self._vars: Dict[str, Variable] = {}
        self.ret: Optional[Variable] = None
        self._read_count = 0
        self._write_count = 0

        if insn is not None:
            decode = insn.encoding.decode
            if len(decode) == 1:
                # Single-snippet layout: one decode snippet produces all operands
                snippet = self.index.snippet[decode[0]]
                self.inputs = [
                    Operand(operand, size, snippet)
                    for operand, size in zip(insn.operand_names, insn.operand_sizes)
                ]
            elif len(decode) == len(insn.operand_names):
                # Per-operand layout: every operand is paired with own snippet.
                self.inputs = [
                    Operand(operand, size, self.index.snippet[snip_name])
                    for operand, size, snip_name in zip(
                        insn.operand_names, insn.operand_sizes, decode
                    )
                ]
            else:
                raise ValueError(
                    f"instruction {insn.name}: {len(decode)} decode snippet(s) "
                    f"do not match {len(insn.operand_names)} operand(s)"
                )

    def build(self, seq: StatementSeq) -> Tuple[List[object], List[Variable]]:
        self.producers: Dict[str, Statement] = {}
        for stmt in seq.stmts:
            for out in stmt.outputs:
                self.producers[out] = stmt

        nodes = [self._dispatch(stmt) for stmt in seq.stmts]
        outputs = [stmt for stmt in seq.stmts if stmt.kind == StmtOutput.kind]
        ret_vals = [self.resolve_var(stmt.inputs[0]) for stmt in outputs]
        return nodes, ret_vals

    def _dispatch(self, stmt: Statement) -> Optional[object]:
        method = getattr(self, f"process_{stmt.kind.replace('.', '_')}", None)
        if method is None:
            for out, width in zip(stmt.outputs, stmt.outputs_types):
                self.variable(out, width)
            node = Raw(stmt)
        else:
            node = method(stmt)
        if node is not None:
            node._stmt_key = (stmt.kind, stmt.specifier)
        return node

    def process_input(self, stmt: StmtInput) -> Input:
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        idx = int(stmt.specifier)
        if idx >= len(self.inputs):
            raise ValueError(f"input {idx} is not bound to a parameter")
        return Input(var, self.inputs[idx])

    def process_const(self, stmt: StmtConst) -> Const:
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        return Const(var, stmt.specifier)

    def process_op(self, stmt: StmtOp) -> Op:
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        inputs = [self.resolve_var(a) for a in stmt.inputs]
        op = self.index.op[stmt.specifier]
        return Op(var, op, inputs)

    def process_output(self, stmt: StmtOutput) -> Output:
        val = self.resolve_var(stmt.inputs[0])
        self.ret = val
        return Output(val)

    def process_dyn_const(self, stmt: StmtDynConst) -> DynConst:
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        self._vars[out] = var
        return DynConst(var, Shape(stmt.outputs_types[0], None), stmt.specifier)

    def process_read(self, stmt: StmtRead) -> ReadReg:
        producer = self.producers[stmt.inputs[0]]
        idx = int(producer.specifier)
        reg = self.inputs[idx]
        assert isinstance(reg, Operand), f"Unexpected operand type {type(reg).__name__}"
        if isinstance(reg, Register):
            if reg.src_pos is None:
                reg.src_pos = self._read_count
                self._read_count += 1
        else:
            reg = Register(
                name=reg.name,
                width=reg.width,
                snippet=reg.snippet,
                rf=self.reg_files.get(stmt.specifier),
                src_pos=self._read_count,
            )
            self.inputs[idx] = reg
            self._read_count += 1
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        return ReadReg(reg, var)

    def process_write(self, stmt: StmtWrite) -> WriteReg:
        producer = self.producers[stmt.inputs[0]]
        idx = int(producer.specifier)
        reg = self.inputs[idx]
        assert isinstance(reg, Operand), f"Unexpected operand type {type(reg).__name__}"
        if isinstance(reg, Register):
            if reg.dst_pos is None:
                reg.dst_pos = self._write_count
                self._write_count += 1
        else:
            reg = Register(
                name=reg.name,
                width=reg.width,
                snippet=reg.snippet,
                rf=self.reg_files.get(stmt.specifier),
                dst_pos=self._write_count,
            )
            self.inputs[idx] = reg
            self._write_count += 1
        val = self.resolve_var(stmt.inputs[1])
        return WriteReg(reg, val)

    def process_env(self, stmt: StmtEnv) -> EnvCall:
        interface = self.interfaces[stmt.specifier]

        inputs = [self.resolve_var(a) for a in stmt.inputs]
        outs = [
            self.variable(out, width)
            for out, width in zip(stmt.outputs, stmt.outputs_types)
        ]
        return EnvCall(inputs, interface, outs)

    def process_cond_env(self, stmt: StmtCondEnv) -> CondEnv:
        interface = self.interfaces[stmt.specifier]
        n_out = len(interface.outputs)
        if len(stmt.inputs) != 1 + n_out + len(interface.inputs):
            raise ValueError(
                f"cond.env {stmt.specifier}: expected "
                f"{1 + n_out + len(interface.inputs)} inputs, "
                f"got {len(stmt.inputs)}"
            )

        cond = self.resolve_var(stmt.inputs[0])
        on_false = [self.resolve_var(a) for a in stmt.inputs[1 : 1 + n_out]]
        inputs = [self.resolve_var(a) for a in stmt.inputs[1 + n_out :]]
        outs = []
        for out, width in zip(stmt.outputs, stmt.outputs_types):
            outs.append(self.variable(out, width))
        return CondEnv(cond, inputs, on_false, interface, outs)

    def process_sys_reg_read(self, stmt: Statement) -> SysRegRead:
        out = stmt.outputs[0]
        var = self.variable(out, stmt.outputs_types[0])
        return SysRegRead(SysReg(stmt.specifier, stmt.outputs_types[0]), var)

    def process_sys_reg_write(self, stmt: Statement) -> SysRegWrite:
        value = self.resolve_var(stmt.inputs[0])
        return SysRegWrite(SysReg(stmt.specifier, value.width), value)

    def process_snippet(self, stmt: Statement) -> SnippetCall:
        args = [self.resolve_var(a) for a in stmt.inputs]
        outs = [
            self.variable(out, width)
            for out, width in zip(stmt.outputs, stmt.outputs_types)
        ]
        return SnippetCall(self.index.snippet[stmt.specifier], args, outs)

    def variable(self, name: str, width: int) -> Variable:
        if name in self._vars:
            return self._vars[name]
        var = Variable(name, width)
        self._vars[name] = var
        return var

    def resolve_var(self, name: str) -> Variable:
        return self._vars[name]
