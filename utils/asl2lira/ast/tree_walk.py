"""Walker for arch_decode.asl A64 decode trees."""

import dataclasses

from asl2lira.ast import nodes as A
from asl2lira.ast import visitor as av
from asl2lira.ast.enums import AslBinop, AslLitKind, AslUnop

__all__ = ["TreeLeaf", "leaves_by_encoding"]


@dataclasses.dataclass
class TreeLeaf:
    """One ``__encoding`` reference inside the decode tree."""

    encoding_name: str
    # Raw-bit predicates over the 32-bit instruction word:
    # list of (op, value, mask, width, lsb, name|None); op is "EQ" or "NE";
    # name identifies a named-field constraint (else raw subject slice).
    constraints: list
    # Named-field constants fixed by Var-subject case patterns:
    # field -> value (bits above `field_masks[name]` are free).
    field_consts: dict
    field_masks: dict
    # __field declarations in scope at the leaf: name -> (msb, width).
    fields: dict


def _subjects(subject: A.Expr, fields: dict) -> list:
    """Resolve a case subject to [(lsb, width, name|None), ...]."""
    items = subject.items if isinstance(subject, A.Tuple) else [subject]
    out = []
    for it in items:
        if isinstance(it, A.Binop) and it.op == AslBinop.FIELD:
            lsb = _lit_int(it.left)
            width = _lit_int(it.right)
            out.append((lsb, width, None))
        elif isinstance(it, A.Var) and it.name in fields:
            lsb, width = fields[it.name]
            out.append((lsb, width, it.name))
        else:
            raise ValueError(f"unsupported decode-tree subject {it!r}")
    return out


def _lit_int(x) -> int:
    if isinstance(x, A.Literal):
        return int(x.value.replace("_", ""), 0)
    if isinstance(x, int):
        return x
    raise ValueError(f"expected literal, got {x!r}")


def _pattern_atoms(patterns: list) -> list:
    """Flatten a pattern list (tuple patterns expand to their items)."""
    out = []
    for p in patterns:
        if isinstance(p, A.PatTuple):
            out.extend(p.items)
        else:
            out.append(p)
    return out


def _match(patterns: list, subjects: list) -> tuple[list, dict, dict]:
    """Match one arm against subject items."""
    cons: list = []
    consts: dict = {}
    masks: dict = {}
    atoms = _pattern_atoms(patterns)
    if len(atoms) != len(subjects):
        raise ValueError(f"pattern/subject arity mismatch: {atoms} vs {subjects}")
    for pat, (lsb, width, name) in zip(atoms, subjects):
        if isinstance(pat, A.PatAll):
            continue
        value = mask = None
        neg = False
        if isinstance(pat, A.PatSingle):
            e = pat.e
            if isinstance(e, A.Unop) and e.op == AslUnop.BNOT:
                neg = True
                e = e.expr
            lit = e if isinstance(e, A.Literal) else None
            if lit is None or lit.kind not in (AslLitKind.BITS, AslLitKind.MASK):
                raise ValueError(f"unsupported decode-tree pattern {pat!r}")
            s = lit.value.replace(" ", "")
            mask = int("".join("0" if c == "x" else "1" for c in s), 2)
            value = int(s.replace("x", "0"), 2)
        elif isinstance(pat, A.PatMask):
            s = pat.mask.replace(" ", "")
            mask = int("".join("0" if c == "x" else "1" for c in s), 2)
            value = int(s.replace("x", "0"), 2)
        else:
            raise ValueError(f"unsupported decode-tree pattern {pat!r}")
        cons.append(("NE" if neg else "EQ", value, mask, width, lsb, name))
        if name is not None and not neg:
            # A negated pattern is a disjunction, not a fixpoint — it stays
            # a raw constraint only (e.g. `!'0000'` leaves immh free).
            consts[name] = value
            masks[name] = mask
    # Normalize: a pattern may be wider than its subject slice (lsb < 0 —
    # the phantom low bits must be zero); shift into the valid range.
    norm = []
    for op, value, mask, width, lsb, fname in cons:
        if lsb < 0:
            low = (1 << -lsb) - 1
            if value & low or mask & low:
                raise ValueError(
                    f"pattern extends below bit 0: {(op, value, mask, width, lsb)}"
                )
            value >>= -lsb
            mask >>= -lsb
            lsb = 0
        norm.append((op, value, mask, width, lsb, fname))
    return norm, consts, masks


class _TreeWalker(av.VisitorBase):
    """Flattens a decode tree into TreeLeaf records (pattern visitor)."""

    def __init__(self):
        super().__init__()
        self.leaves: list = []
        self.cons: list = []
        self.consts: dict = {}
        self.masks: dict = {}
        self.fields: dict = {}

    def visit_DirectiveStmt(self, node: A.DirectiveStmt):
        if node.name == "__field":
            name, msb, width = node.args
            self.fields = {**self.fields, name: (int(msb), int(width))}
        elif node.name == "__encoding":
            self.leaves.append(
                TreeLeaf(
                    node.args[0],
                    list(self.cons),
                    dict(self.consts),
                    dict(self.masks),
                    dict(self.fields),
                )
            )

    def visit_Case(self, node: A.Case):
        subs = _subjects(node.subject, self.fields)
        for alt in node.alts:
            c2, k2, m2 = _match(alt.patterns, subs)
            saved = (
                list(self.cons),
                dict(self.consts),
                dict(self.masks),
                dict(self.fields),
            )
            self.cons += c2
            self.consts.update(k2)
            self.masks.update(m2)
            for stmt in alt.stmts:
                yield stmt
            self.cons, self.consts, self.masks, self.fields = saved
        if node.otherwise:
            for stmt in node.otherwise:
                yield stmt


def _walk_tree(tree: A.DecodeTree) -> list:
    """Walk a DecodeTree; return one TreeLeaf per ``__encoding`` reference."""
    w = _TreeWalker()
    for stmt in tree.body:
        w.visit(stmt)
    return w.leaves


def leaves_by_encoding(tree: A.DecodeTree) -> dict:
    """{encoding_name: [TreeLeaf, ...]} for an A64 decode tree."""
    out: dict = {}
    for leaf in _walk_tree(tree):
        out.setdefault(leaf.encoding_name, []).append(leaf)
    return out
