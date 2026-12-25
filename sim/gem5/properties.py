# sim/gem5/properties.py

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from lib.attributes import InterfaceAttr, RegAttr
from lib.nodes import Const, DynConst, EnvCall, Input, Op, Output, ReadReg, WriteReg
from lib.operand import Variable
from lib.regfile import Register

from lira.arch import Attribute
from lira.ir_ops import BaseOp

from sim.gem5.flags import Flag
from sim.gem5.func_unit import OpClass
from sim.gem5.interface import GetPC, MemInterface, SetPC

DIV_OPS = {BaseOp.DIV_S, BaseOp.DIV_U, BaseOp.REM_S, BaseOp.REM_U}


def node_def(node) -> Optional[Variable]:
    """Variable produced by a node (None for side effects)."""
    if isinstance(node, (Input, Const, ReadReg)):
        return node.var
    if isinstance(node, (Op, EnvCall, DynConst)):
        return node.out
    return None


def node_uses(node) -> List[Variable]:
    """Variables read by a node."""
    if isinstance(node, Op):
        return list(node.args)
    if isinstance(node, EnvCall):
        return list(node.inputs)
    if isinstance(node, (WriteReg, Output)):
        return [node.value]
    return []


@dataclass
class Control:
    conditional: bool

    # The target depends only on the PC, constants and decoded fields
    direct: bool

    # Address the PC is set to when the branch is taken
    taken: Variable

    # Nodes used to compute the taken target, in program order (for branchTarget()).
    taken_slice: List[object]

    # Register written with the return address (pc + instruction size).
    link: Optional[Register]

    # The only register the taken target is computed from.
    target_reg: Optional[Register]


@dataclass
class Properties:
    load: bool = False
    store: bool = False
    # Reads or writes registers (of the single, integer register file).
    int_regs: bool = False
    # semantic_base of every operation
    ops: Set[str] = field(default_factory=set)
    # Flags of the traps and barriers
    effect_flags: List[Flag] = field(default_factory=list)
    control: Optional[Control] = None

    def gem5_op_class(self) -> OpClass:
        if self.load:
            return OpClass.MemRead
        if self.store:
            return OpClass.MemWrite
        if self.ops & DIV_OPS:
            return OpClass.IntDiv
        if BaseOp.MUL in self.ops:
            return OpClass.IntMult
        if self.effect_flags and not self.ops and self.control is None:
            return OpClass.No_OpClass
        return OpClass.IntAlu

    def gem5_flags(self) -> Tuple[List[Flag], List[str]]:
        flags: List[Flag] = []
        cond: List[str] = []
        if self.int_regs:
            flags.append(Flag.IsInteger)
        if self.load:
            flags.append(Flag.IsLoad)
        if self.store:
            flags.append(Flag.IsStore)
        flags += [f for f in self.effect_flags if f not in flags]

        ctl = self.control
        if ctl is None:
            return flags, cond
        flags.append(Flag.IsControl)
        flags.append(Flag.IsCondControl if ctl.conditional else Flag.IsUncondControl)
        flags.append(Flag.IsDirectControl if ctl.direct else Flag.IsIndirectControl)

        # link registers are marked with the link attribute in the IR.
        def is_link(reg: Optional[Register]) -> Optional[str]:
            links = reg.rf.indices(RegAttr.LINK) if reg is not None else []
            if not links:
                return None
            return "(" + " || ".join(f"{reg.name} == {i}" for i in links) + ")"

        link = is_link(ctl.link)
        if link is not None:
            cond.append(f"if ({link}) flags[{Flag.IsCall}] = true;")
        target = None if ctl.direct else is_link(ctl.target_reg)
        if target is not None:
            ret = target
            if link is not None:
                ret += f" && (!{link} || {ctl.target_reg.name} != {ctl.link.name})"
            cond.append(f"if ({ret}) flags[{Flag.IsReturn}] = true;")
        return flags, cond


class _Graph:
    def __init__(self, sem: List[object]):
        self.sem = sem
        self.defs: Dict[int, object] = {}
        for node in sem:
            var = node_def(node)
            if var is not None:
                self.defs[id(var)] = node

    def producer(self, var: Variable) -> Optional[object]:
        return self.defs.get(id(var))

    def slice(self, target: Variable) -> List[object]:
        """Computation trace of target, in program order."""
        live = {id(target)}
        nodes = []
        for node in reversed(self.sem):
            var = node_def(node)
            if var is not None and id(var) in live:
                nodes.insert(0, node)
                live.update(id(v) for v in node_uses(node))
        return nodes

    def is_pc(self, var: Variable) -> bool:
        node = self.producer(var)
        return isinstance(node, EnvCall) and isinstance(node.interface, GetPC)

    def is_const(self, var: Variable, value: int) -> bool:
        node = self.producer(var)
        return isinstance(node, Const) and int(str(node.value), 0) == value

    def is_next_pc(self, var: Variable, inst_size: int) -> bool:
        node = self.producer(var)
        if not isinstance(node, Op) or node.op.semantic_base != BaseOp.ADD:
            return False
        a, b = node.args
        return any(
            self.is_pc(pc) and self.is_const(off, inst_size)
            for pc, off in ((a, b), (b, a))
        )


def _analyze_control(graph: _Graph, inst_size: int) -> Optional[Control]:
    writes = [
        node
        for node in graph.sem
        if isinstance(node, EnvCall) and isinstance(node.interface, SetPC)
    ]
    if not writes:
        return None
    target = writes[-1].inputs[0]

    conditional, taken = False, target
    node = graph.producer(target)
    if isinstance(node, Op) and node.op.semantic_base == BaseOp.SELECT:
        _, a, b = node.args
        if graph.is_next_pc(b, inst_size):
            conditional, taken = True, a
        elif graph.is_next_pc(a, inst_size):
            conditional, taken = True, b

    taken_slice = graph.slice(taken)
    read_regs = [node.reg for node in taken_slice if isinstance(node, ReadReg)]
    reads_mem = any(
        isinstance(node, EnvCall) and isinstance(node.interface, MemInterface)
        for node in taken_slice
    )
    link = next(
        (
            node.reg
            for node in graph.sem
            if isinstance(node, WriteReg) and graph.is_next_pc(node.value, inst_size)
        ),
        None,
    )
    return Control(
        conditional=conditional,
        direct=not read_regs and not reads_mem,
        taken=taken,
        taken_slice=taken_slice,
        link=link,
        target_reg=read_regs[0] if len({id(reg) for reg in read_regs}) == 1 else None,
    )


def _effect_flags(attrs: List[Attribute]) -> List[Flag]:
    flags: List[Flag] = []
    if InterfaceAttr.TRAP.is_in(attrs):
        flags += [Flag.IsSerializeAfter, Flag.IsNonSpeculative]
    if InterfaceAttr.SYS.is_in(attrs):
        flags.append(Flag.IsSyscall)
    if InterfaceAttr.BARRIER.is_in(attrs):
        read = InterfaceAttr.MEM_READ.is_in(attrs)
        write = InterfaceAttr.MEM_WRITE.is_in(attrs)
        if read:
            flags.append(Flag.IsReadBarrier)
        if write:
            flags.append(Flag.IsWriteBarrier)
        if not read and not write:
            flags += [Flag.IsNonSpeculative, Flag.IsSerializeAfter, Flag.IsSquashAfter]
    return flags


def analyze(sem: List[object], inst_size: int) -> Properties:
    """inst_size: instruction size in bytes"""
    properties = Properties()
    for node in sem:
        if isinstance(node, Op):
            properties.ops.add(node.op.semantic_base)
        elif isinstance(node, (ReadReg, WriteReg)):
            properties.int_regs = True
        elif isinstance(node, EnvCall):
            attrs = node.interface.func.attributes
            if not InterfaceAttr.BARRIER.is_in(attrs):
                properties.load |= InterfaceAttr.MEM_READ.is_in(attrs)
                properties.store |= InterfaceAttr.MEM_WRITE.is_in(attrs)
            properties.effect_flags += [
                flag
                for flag in _effect_flags(attrs)
                if flag not in properties.effect_flags
            ]
    properties.control = _analyze_control(_Graph(sem), inst_size)
    return properties
