"""Tests for utils/asl2lira/ast/visitor.py (iterative stack-based traversal)."""

from asl2lira.ast import nodes as A
from asl2lira.ast import visitor as av


def _lit(v, w=1):
    return A.Literal("bits", bin(v)[2:].zfill(w), pos=(0, 0))


def test_children_skips_pos_and_filters_leaves():
    n = A.Decl(kind="let", names=["x", None], ty=None,
               init=_lit(1), pos=(1, 1))
    kids = list(av.children(n))
    assert kids == [_lit(1)]


def test_children_list_items_yielded_in_order():
    n = A.Tuple(items=[_lit(1), _lit(2)], pos=(0, 0))
    kids = list(av.children(n))
    assert [k.value for k in kids] == ["1", "10"]


def test_iter_nodes_pre_order():
    # Binop(ADD, Var a, Binop(SUB, Var b, Lit 1))
    root = A.Binop(op="ADD", left=A.Var("a", pos=(0, 0)),
                   right=A.Binop(op="SUB", left=A.Var("b", pos=(0, 0)),
                                 right=_lit(1), pos=(0, 0)),
                   pos=(0, 0))
    nodes = list(av.iter_nodes(root))
    assert len(nodes) == 5
    assert nodes[0] is root
    assert nodes[1] is root.left
    assert nodes[2] is root.right
    assert nodes[3] is root.right.left
    assert nodes[4] is root.right.right


def test_iter_nodes_leaf_root_skipped():
    assert list(av.iter_nodes(5)) == []


def test_iter_nodes_list_root():
    stmts = [A.Var("a", pos=(0, 0)), A.Var("b", pos=(0, 0))]
    nodes = list(av.iter_nodes(stmts))
    assert [n.name for n in nodes] == ["a", "b"]


def test_iter_nodes_nested_containers():
    # If.elsifs = [(Expr, [Stmt])] — tuples inside lists
    ifn = A.If(
        cond=A.Var("c", pos=(0, 0)),
        then=[A.Var("t", pos=(0, 0))],
        elsifs=[(A.Var("e1", pos=(0, 0)),
                 [A.Var("s1", pos=(0, 0))])],
        else_=[A.Var("s2", pos=(0, 0))],
        pos=(0, 0))
    names = [n.name for n in av.iter_nodes(ifn) if isinstance(n, A.Var)]
    assert names == ["c", "t", "e1", "s1", "s2"]


def test_iter_exprs_expr_chain_only():
    # Slice(Var v, [SliceRange(Lit 1, Lit 0)]) — SliceSpec not entered
    sl = A.Slice(e=A.Var("v", pos=(0, 0)),
                 slices=[A.SliceRange(lo=_lit(1), hi=_lit(0))],
                 pos=(0, 0))
    exprs = list(av.iter_exprs(sl))
    assert len(exprs) == 2  # the Slice + Var v
    assert exprs[0] is sl
    assert exprs[1] is sl.e


def test_visitor_generic_fallback_visits_everything():
    v = av.VisitorBase()
    root = A.Binop(op="ADD", left=A.Var("a", pos=(0, 0)),
                   right=A.Var("b", pos=(0, 0)), pos=(0, 0))
    assert v.visit(root) is None  # generic walk: no explicit return


def test_visitor_override_and_result_flow():
    class SumVar(av.VisitorBase):
        def visit_Var(self, node):
            yield  # no children
            return len(node.name)

        def visit_Binop(self, node):
            a = yield node.left
            b = yield node.right
            return a + b

    root = A.Binop(op="ADD", left=A.Var("aa", pos=(0, 0)),
                   right=A.Binop(op="SUB", left=A.Var("b", pos=(0, 0)),
                                 right=A.Var("ccc", pos=(0, 0)),
                                 pos=(0, 0)),
                   pos=(0, 0))
    assert SumVar().visit(root) == 6  # 2 + (1 + 3)


def test_visitor_leaf_passthrough():
    class V(av.VisitorBase):
        pass
    assert V().visit(42) == 42
