# cpp/tests/test_nodes.py

import pytest

from lira.arch import Snippet
from lira.ir import StatementSeq
from lira.ir_ops import Add

import cpp.nodes

from lib.nodes import (
    Const,
    EnvCall,
    Input,
    NodeImpl,
    Op,
    ReadReg,
    Output,
    SnippetCall,
    WriteReg,
    render_nodes,
)
from lib.operand import Variable
from lib.regfile import Register


class SimpleRegFile:
    def read(self, reg):
        return f"m_xregs[{reg.name}]"

    def write(self, reg, value):
        return f"m_xregs[{reg.name}] = {value};"


class SimpleInterface:
    def __call__(self, inputs, out):
        if out is None:
            return f"mem.write({', '.join(str(i) for i in inputs)});"
        return f"{out} = mem.read({', '.join(str(i) for i in inputs)});"


def make_register(name, rf):
    return Register(
        name, 32, Snippet(name="dummy", attributes=[], seq=StatementSeq([])), rf=rf
    )


def test_const():
    assert render_nodes([Const(Variable("_t1", 32), "51")]) == "uint32_t _t1 = 51;"


def test_input():
    var = Variable("_t1", 32)
    source = Variable("arg0", 32)
    assert render_nodes([Input(var, source)]) == "uint32_t _t1{0};\n_t1 = arg0;\n"


def test_op():
    out = Variable("_t2", 32)
    a = Variable("a", 32)
    b = Variable("b", 32)
    assert render_nodes([Op(out, Add(32), [a, b])]) == """\
uint32_t _t2{0};
_t2 = add_32(a, b);
"""


def test_read_reg():
    reg = make_register("rd", SimpleRegFile())
    var = Variable("_t1", 32)
    assert render_nodes([ReadReg(reg, var)]) == "m_xregs[rd]"


def test_write_reg():
    reg = make_register("rd", SimpleRegFile())
    value = Variable("_t2", 32)
    assert render_nodes([WriteReg(reg, value)]) == "m_xregs[rd] = _t2;"


def test_read_mem():
    var = Variable("_t1", 32)
    addr = Variable("a", 32)
    assert render_nodes([EnvCall([addr], SimpleInterface(), [var])]) == """\
uint32_t _t1{0};
_t1 = mem.read(a);"""


def test_env_exec():
    a = Variable("a", 32)
    b = Variable("b", 32)
    assert render_nodes([EnvCall([a, b], SimpleInterface())]) == "mem.write(a, b);"


def test_return():
    assert render_nodes([Output(Variable("_t1", 32))]) == "return _t1;"


def test_snippet_call_multi():
    outs = [Variable("_t1", 32), Variable("_t2", 32)]
    snip = Snippet(name="pair", attributes=[], seq=StatementSeq([]))
    assert render_nodes([SnippetCall(snip, [], outs)]) == "auto [_t1, _t2] = pair();"


def test_unrendered_node():
    with pytest.raises(NotImplementedError):
        render_nodes([object()])


def test_render_nodes_joins():
    nodes = [Const(Variable("_t1", 32), "1"), Output(Variable("_t1", 32))]
    assert render_nodes(nodes) == "uint32_t _t1 = 1;\nreturn _t1;"
    assert len(NodeImpl._impl) >= 8
