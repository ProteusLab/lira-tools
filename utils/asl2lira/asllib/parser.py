"""ASLv1 recursive-descent parser (modern ASL dialect).

Reference: herdtools7/asllib Lexer.mll + Parser.mly (v1),
and the mra_tools directive layer (__instruction/__encoding/__decode/...)."""

from __future__ import annotations

import sys
from typing import Optional

from asl2lira.ast import nodes as A
from asl2lira.ast.enums import AslBinop, AslUnop
from asl2lira.errors import AslParseError
from asl2lira.asllib.lexer import TokenStream
from asl2lira.asllib.tokens import Tok, Token

# The A64 decode trees in arch_decode.asl nest cases hundreds of levels deep.
sys.setrecursionlimit(50000)

_LAYOUT = (Tok.EOL, Tok.INDENT, Tok.DEDENT)

# binop token -> AST op name
_BINOP = {
    Tok.BOR: AslBinop.BOR,
    Tok.BAND: AslBinop.BAND,
    Tok.IMPL: AslBinop.IMPL,
    Tok.BEQ: AslBinop.BEQ,
    Tok.EQ_EQ: AslBinop.EQ,
    Tok.NE: AslBinop.NE,
    Tok.LT: AslBinop.LT,
    Tok.GT: AslBinop.GT,
    Tok.LE: AslBinop.LE,
    Tok.GE: AslBinop.GE,
    Tok.PLUS: AslBinop.ADD,
    Tok.MINUS: AslBinop.SUB,
    Tok.OR: AslBinop.OR,
    Tok.XOR: AslBinop.XOR,
    Tok.AND: AslBinop.AND,
    Tok.COLON_COLON: AslBinop.BV_CONCAT,
    Tok.PLUS_PLUS: AslBinop.STR_CONCAT,
    Tok.PLUS_COLON: AslBinop.FIELD,
    Tok.STAR_COLON: AslBinop.FIELD_STAR,
    Tok.MUL: AslBinop.MUL,
    Tok.RDIV: AslBinop.RDIV,
    Tok.DIV: AslBinop.DIV,
    Tok.DIVRM: AslBinop.DIVRM,
    Tok.MOD: AslBinop.MOD,
    Tok.SHL: AslBinop.SHL,
    Tok.SHR: AslBinop.SHR,
    Tok.POW: AslBinop.POW,
}
_PREC = {
    AslBinop.BOR: 1,
    AslBinop.BAND: 1,
    AslBinop.IMPL: 1,
    AslBinop.BEQ: 1,
    AslBinop.EQ: 2,
    AslBinop.NE: 2,
    AslBinop.LT: 3,
    AslBinop.GT: 3,
    AslBinop.LE: 3,
    AslBinop.GE: 3,
    AslBinop.ADD: 4,
    AslBinop.SUB: 4,
    AslBinop.OR: 4,
    AslBinop.XOR: 4,
    AslBinop.AND: 4,
    AslBinop.BV_CONCAT: 4,
    AslBinop.STR_CONCAT: 4,
    AslBinop.FIELD: 4,
    AslBinop.FIELD_STAR: 4,
    AslBinop.MUL: 5,
    AslBinop.RDIV: 5,
    AslBinop.DIV: 5,
    AslBinop.DIVRM: 5,
    AslBinop.MOD: 5,
    AslBinop.SHL: 5,
    AslBinop.SHR: 5,
    AslBinop.POW: 6,
}
_CMP_OPS = frozenset({AslBinop.LT, AslBinop.GT, AslBinop.LE, AslBinop.GE})
_RIGHT_ASSOC = frozenset({AslBinop.POW})
_P_UNOP = 7

_UNOP = {Tok.BNOT: AslUnop.BNOT, Tok.MINUS: AslUnop.NEG, Tok.NOT: AslUnop.NOT}

# binops banned inside slice expressions
_SLICE_BANNED = frozenset(
    {
        AslBinop.LT,
        AslBinop.GT,
        AslBinop.BV_CONCAT,
        AslBinop.FIELD,
        AslBinop.FIELD_STAR,
    }
)

_DIRECTIVE_STMTS = (
    Tok.UU_FIELD,
    Tok.UU_ENCODING,
    Tok.UU_NOP,
    Tok.UU_UNALLOCATED,
    Tok.UU_UNPREDICTABLE,
    Tok.UU_EXCEPTION_TAKEN,
)


class Parser:
    def __init__(self, text: str, source: str = "<input>"):
        self._stream = TokenStream(text)
        self._raw: list[Token] = []
        self._rpos = 0
        self.source = source

    # ------------------------------------------------------------------
    # Token plumbing
    # ------------------------------------------------------------------

    def _fill(self, k: int) -> None:
        while len(self._raw) - self._rpos <= k:
            self._raw.append(self._stream.next_token())

    def peek_raw(self, n: int = 0) -> Token:
        self._fill(n)
        return self._raw[self._rpos + n]

    def consume_raw(self) -> Token:
        self._fill(0)
        tok = self._raw[self._rpos]
        self._rpos += 1
        return tok

    def peek(self, n: int = 0) -> Token:
        """n-th token ignoring layout (EOL/INDENT/DEDENT)."""
        i = self._rpos
        seen = 0
        while True:
            self._fill(i - self._rpos)
            tok = self._raw[i]
            if tok.tok not in _LAYOUT:
                if seen == n:
                    return tok
                seen += 1
            i += 1

    def consume(self) -> Token:
        tok = self.peek(0)
        # advance rpos to just past tok
        i = self._rpos
        while True:
            self._fill(i - self._rpos)
            if self._raw[i] is tok:
                self._rpos = i + 1
                return tok
            i += 1

    def _skip_raw_eols(self) -> None:
        while self.peek_raw(0).tok == Tok.EOL:
            self.consume_raw()

    def at(self, tok: Tok, value=None) -> bool:
        t = self.peek(0)
        if t.tok != tok:
            return False
        return value is None or t.value == value

    def at_raw(self, tok: Tok) -> bool:
        return self.peek_raw(0).tok == tok

    def expect(self, tok: Tok, value=None) -> Token:
        t = self.peek(0)
        if t.tok != tok or (value is not None and t.value != value):
            raise AslParseError(
                f"expected {tok.name}"
                + (f" {value!r}" if value is not None else "")
                + f", got {t.tok.name}",
                t.pos,
            )
        return self.consume()

    def expect_raw(self, tok: Tok) -> Token:
        t = self.peek_raw(0)
        if t.tok != tok:
            raise AslParseError(f"expected {tok.name}, got {t.tok.name}", t.pos)
        return self.consume_raw()

    def expect_ident(self) -> str:
        return self.expect(Tok.IDENT).value

    def _int(self, t: Token) -> int:
        v = str(t.value)
        if v.lower().startswith("0x"):
            return int(v, 16)
        return int(v.replace("_", ""))

    def _error(self, msg: str, pos=None) -> AslParseError:
        return AslParseError(msg, pos)

    # ------------------------------------------------------------------
    # Expressions
    # ------------------------------------------------------------------

    def parse_expr(self, rhs_min: int = 0, banned: frozenset = frozenset()) -> A.Expr:
        left = self._parse_unop_or_primary()
        while True:
            while True:
                t = self.peek(0)
                op = _BINOP.get(t.tok)
                if op is None or op in banned:
                    break
                prec = _PREC[op]
                if prec < rhs_min:
                    break
                if prec == 3 and isinstance(left, A.Binop) and left.op in _CMP_OPS:
                    raise self._error("non-associative comparison, parenthesise", t.pos)
                if prec == 3 and isinstance(left, A.Pattern):
                    raise self._error("non-associative comparison", t.pos)
                # mask pattern special-case: e == '11x0' / e != '11x0'
                if (
                    op in (AslBinop.EQ, AslBinop.NE)
                    and self.peek(1).tok == Tok.MASK_LIT
                ):
                    self.consume()
                    m = self.consume()
                    left = A.Pattern(
                        left, [A.PatMask(m.value, m.pos)], op == AslBinop.NE, t.pos
                    )
                    continue
                self.consume()
                rmin = prec if op in _RIGHT_ASSOC else prec + 1
                right = self.parse_expr(rmin, banned)
                left = A.Binop(op, left, right, t.pos)
            # lowest-precedence postfix operators: IN pattern set, AS typecast.
            # After them the binop chain may continue (e.g. `e IN {a} || b`).
            t = self.peek(0)
            if rhs_min == 0 and t.tok == Tok.IN and "IN" not in banned:
                if isinstance(left, A.Pattern):
                    raise self._error("non-associative IN", t.pos)
                self.consume()
                neg, pats = self._parse_pattern_set()
                left = A.Pattern(left, pats, neg, t.pos)
                continue
            if rhs_min == 0 and t.tok == Tok.AS and "AS" not in banned:
                self.consume()
                ty = self.parse_type()
                left = A.ATC(left, ty, t.pos)
                continue
            break
        return left

    def _parse_unop_or_primary(self) -> A.Expr:
        t = self.peek(0)
        if t.tok in _UNOP:
            self.consume()
            e = self.parse_expr(_P_UNOP)
            return A.Unop(_UNOP[t.tok], e, t.pos)
        return self._parse_postfix_primary()

    def _parse_postfix_primary(self) -> A.Expr:
        e = self._parse_primary()
        while True:
            t = self.peek(0)
            if t.tok == Tok.LBRACKET:
                e = A.Slice(e, self._parse_slices(), t.pos)
            elif t.tok == Tok.LLBRACKET:
                self.consume()
                idx = self.parse_expr()
                self.expect(Tok.RRBRACKET)
                e = A.GetArray(e, idx, t.pos)
            elif t.tok == Tok.DOT:
                if self.peek(1).tok == Tok.LBRACKET:
                    self.consume()
                    self.consume()
                    fields = self._parse_ident_list(Tok.RBRACKET)
                    self.expect(Tok.RBRACKET)
                    e = A.GetFields(e, fields, t.pos)
                elif self.peek(1).tok == Tok.IDENT:
                    self.consume()
                    n = self.expect(Tok.IDENT)
                    e = A.GetField(e, n.value, n.pos)
                else:
                    break
            else:
                break
        return e

    def _parse_primary(self) -> A.Expr:
        t = self.peek(0)
        tok = t.tok
        if tok == Tok.INT_LIT:
            self.consume()
            return A.Literal("int", t.value, t.pos)
        if tok == Tok.REAL_LIT:
            self.consume()
            return A.Literal("real", t.value, t.pos)
        if tok == Tok.BITS_LIT:
            self.consume()
            return A.Literal("bits", t.value, t.pos)
        if tok == Tok.MASK_LIT:
            self.consume()
            return A.Literal("mask", t.value, t.pos)
        if tok == Tok.STRING_LIT:
            self.consume()
            return A.Literal("string", t.value, t.pos)
        if tok == Tok.BOOL_LIT:
            self.consume()
            return A.Literal("bool", t.value, t.pos)
        if tok == Tok.IF:
            return self._parse_if_expr()
        if tok == Tok.ARBITRARY:
            self.consume()
            self.expect(Tok.COLON)
            ty = self.parse_type()
            return A.Arbitrary(ty, t.pos)
        if tok == Tok.IDENT:
            if self.peek(1).tok == Tok.LBRACE:
                p2 = self.peek(2)
                if p2.tok == Tok.MINUS and self.peek(3).tok == Tok.RBRACE:
                    self.consume()
                    self.consume()
                    self.consume()
                    self.expect(Tok.RBRACE)
                    return A.Record(t.value, [], t.pos)
                if p2.tok == Tok.IDENT and self.peek(3).tok == Tok.EQ:
                    return self._parse_record_ctor(t.value, t.pos)
                return self.parse_call()
            if self.peek(1).tok == Tok.LPAR:
                return self.parse_call()
            self.consume()
            return A.Var(t.value, t.pos)
        if tok == Tok.LPAR:
            self.consume()
            if self.at(Tok.RPAR):
                self.consume()
                return A.Tuple([], t.pos)
            items = [self.parse_expr()]
            while self.at(Tok.COMMA):
                self.consume()
                if self.at(Tok.RPAR):
                    break
                items.append(self.parse_expr())
            self.expect(Tok.RPAR)
            return A.Tuple(items, t.pos)
        raise self._error(f"unexpected token {tok.name}", t.pos)

    def _parse_if_expr(self) -> A.Expr:
        t = self.expect(Tok.IF)
        conds = [self.parse_expr()]
        self.expect(Tok.THEN)
        thens = [self.parse_expr()]
        while self.at(Tok.ELSIF):
            self.consume()
            conds.append(self.parse_expr())
            self.expect(Tok.THEN)
            thens.append(self.parse_expr())
        self.expect(Tok.ELSE)
        else_ = self.parse_expr()
        node = A.Cond(conds[-1], thens[-1], else_, t.pos)
        for c, th in reversed(list(zip(conds[:-1], thens[:-1]))):
            node = A.Cond(c, th, node, t.pos)
        return node

    def _parse_record_ctor(self, name: str, pos) -> A.Record:
        self.consume()  # IDENT
        self.consume()  # {
        fields = []
        while True:
            fn = self.expect_ident()
            self.expect(Tok.EQ)
            fe = self.parse_expr()
            fields.append((fn, fe))
            if self.at(Tok.COMMA):
                self.consume()
                continue
            break
        self.expect(Tok.RBRACE)
        return A.Record(name, fields, pos)

    def parse_call(self) -> A.Call:
        t = self.peek(0)
        name = self.expect_ident()
        params: list[A.Expr] = []
        if self.at(Tok.LBRACE):
            self.consume()
            if self.at(Tok.COMMA):
                # elided parameter call: name{, p1, p2}(args)
                self.consume()
                params = self._parse_expr_list(Tok.RBRACE)
                self.expect(Tok.RBRACE)
            elif not self.at(Tok.RBRACE):
                params = self._parse_expr_list(Tok.RBRACE)
                self.expect(Tok.RBRACE)
            else:
                self.consume()
        args: list[A.Expr] = []
        if self.at(Tok.LPAR):
            self.consume()
            while not self.at(Tok.RPAR):
                args.append(self.parse_expr())
                if self.at(Tok.COMMA):
                    self.consume()
                else:
                    break
            self.expect(Tok.RPAR)
        return A.Call(name, params, args, t.pos)

    def _parse_expr_list(self, end: Tok) -> list[A.Expr]:
        items = [self.parse_expr()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(end):
                break
            items.append(self.parse_expr())
        return items

    def _parse_ident_list(self, end: Tok) -> list[str]:
        items = [self.expect_ident()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(end):
                break
            items.append(self.expect_ident())
        return items

    # ------------------------------------------------------------------
    # Slices
    # ------------------------------------------------------------------

    def _parse_slices(self) -> list[A.SliceSpec]:
        self.expect(Tok.LBRACKET)
        slices = [self._parse_slice()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(Tok.RBRACKET):
                break
            slices.append(self._parse_slice())
        self.expect(Tok.RBRACKET)
        return slices

    def _parse_slice(self) -> A.SliceSpec:
        t = self.peek(0)
        if t.tok == Tok.COLON:  # deprecated `: e` == 0 +: e
            self.consume()
            e = self._parse_slice_expr()
            return A.SliceLength(A.Literal("int", 0, t.pos), e, t.pos)
        e1 = self._parse_slice_expr()
        t = self.peek(0)
        if t.tok == Tok.COLON:
            self.consume()
            e2 = self._parse_slice_expr()
            return A.SliceRange(e1, e2, t.pos)
        if t.tok == Tok.PLUS_COLON:
            self.consume()
            e2 = self._parse_slice_expr()
            return A.SliceLength(e1, e2, t.pos)
        if t.tok == Tok.STAR_COLON:
            self.consume()
            e2 = self._parse_slice_expr()
            return A.SliceStar(e1, e2, t.pos)
        return A.SliceSingle(e1, t.pos)

    def _parse_slice_expr(self) -> A.Expr:
        return self.parse_expr(0, _SLICE_BANNED)

    # ------------------------------------------------------------------
    # Patterns
    # ------------------------------------------------------------------

    def _parse_pattern_set(self) -> tuple[bool, list[A.PatternAtom]]:
        neg = False
        if self.at(Tok.BNOT):
            self.consume()
            neg = True
        self.expect(Tok.LBRACE)
        pats = [self.parse_pattern()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(Tok.RBRACE):
                break
            pats.append(self.parse_pattern())
        self.expect(Tok.RBRACE)
        return neg, pats

    def parse_pattern(self) -> A.PatternAtom:
        t = self.peek(0)
        if t.tok == Tok.MINUS:
            self.consume()
            return A.PatAll(t.pos)
        if t.tok == Tok.MASK_LIT:
            self.consume()
            return A.PatMask(t.value, t.pos)
        if t.tok == Tok.LE:
            self.consume()
            e = self.parse_expr()
            return A.PatLeq(e, t.pos)
        if t.tok == Tok.GE:
            self.consume()
            e = self.parse_expr()
            return A.PatGeq(e, t.pos)
        e = self.parse_expr(0, frozenset({"IN"}))
        if self.at(Tok.SLICING):
            self.consume()
            hi = self.parse_expr()
            return A.PatRange(e, hi, t.pos)
        return self._expr_to_pat(e)

    def _expr_to_pat(self, e: A.Expr) -> A.PatternAtom:
        if isinstance(e, A.Tuple):
            return A.PatTuple([self._expr_to_pat(x) for x in e.items], e.pos)
        if isinstance(e, A.Var) and e.name == "_":
            return A.PatAll(e.pos)
        return A.PatSingle(e, e.pos)

    def _parse_case_pattern(self) -> list[A.PatternAtom]:
        t = self.peek(0)
        if t.tok == Tok.LBRACE:
            self.consume()
            pats = [self.parse_pattern()]
            while self.at(Tok.COMMA):
                self.consume()
                if self.at(Tok.RBRACE):
                    break
                pats.append(self.parse_pattern())
            self.expect(Tok.RBRACE)
            return pats
        # bare comma-separated pattern list (v1: case_pattern := pattern_list)
        pats = [self.parse_pattern()]
        while self.at(Tok.COMMA) and self.peek(1).tok not in (Tok.ARROW,):
            self.consume()
            pats.append(self.parse_pattern())
        return pats

    # ------------------------------------------------------------------
    # Types
    # ------------------------------------------------------------------

    def _parse_int_constraint(self) -> A.IntConstraint:
        t = self.peek(0)
        e1 = self.parse_expr()
        if self.at(Tok.SLICING):
            self.consume()
            e2 = self.parse_expr()
            return A.IntConstraint("range", e1, e2, t.pos)
        return A.IntConstraint("exact", e1, None, t.pos)

    def parse_type(self) -> A.Type:
        t = self.peek(0)
        if t.tok == Tok.LPAR:
            self.consume()
            items = [self.parse_type()]
            while self.at(Tok.COMMA):
                self.consume()
                items.append(self.parse_type())
            self.expect(Tok.RPAR)
            return A.TTuple(items, t.pos)
        if t.tok == Tok.INTEGER:
            self.consume()
            cons = None
            if self.at(Tok.LBRACE):
                self.consume()
                if self.at(Tok.RBRACE):
                    self.consume()
                    cons = [A.IntConstraint("pending", None, None, t.pos)]
                else:
                    cons = [self._parse_int_constraint()]
                    while self.at(Tok.COMMA):
                        self.consume()
                        if self.at(Tok.RBRACE):
                            break
                        cons.append(self._parse_int_constraint())
                    self.expect(Tok.RBRACE)
            return A.TInt(cons, t.pos)
        if t.tok == Tok.REAL:
            self.consume()
            return A.TReal(t.pos)
        if t.tok == Tok.BOOLEAN:
            self.consume()
            return A.TBool(t.pos)
        if t.tok == Tok.STRING:
            self.consume()
            return A.TString(t.pos)
        if t.tok == Tok.BIT:
            self.consume()
            return A.TBit(t.pos)
        if t.tok == Tok.BITS:
            self.consume()
            width = None
            if self.at(Tok.LPAR):
                self.consume()
                width = self.parse_expr()
                self.expect(Tok.RPAR)
            bitfields = []
            if self.at(Tok.LBRACE):
                bitfields = self._parse_bitfields()
            return A.TBits(width, bitfields, t.pos)
        if t.tok == Tok.ARRAY:
            self.consume()
            self.expect(Tok.LLBRACKET)
            length = self.parse_expr()
            self.expect(Tok.RRBRACKET)
            self.expect(Tok.OF)
            of = self.parse_type()
            return A.TArray(length, of, t.pos)
        if t.tok == Tok.IDENT:
            self.consume()
            return A.TNamed(t.value, t.pos)
        raise self._error(f"expected type, got {t.tok.name}", t.pos)

    def _parse_bitfields(self) -> list[A.BitField]:
        self.expect(Tok.LBRACE)
        fields = [self._parse_bitfield()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(Tok.RBRACE):
                break
            fields.append(self._parse_bitfield())
        self.expect(Tok.RBRACE)
        return fields

    def _parse_bitfield(self) -> A.BitField:
        slices = self._parse_slices()
        name = self.expect_ident()
        nested = None
        ty = None
        if self.at(Tok.LBRACE):
            nested = self._parse_bitfields()
        elif self.at(Tok.COLON):
            self.consume()
            ty = self.parse_type()
        return A.BitField(slices, name, nested, ty)

    def parse_ty_decl(self) -> A.Type:
        t = self.peek(0)
        if t.tok == Tok.ENUMERATION:
            self.consume()
            self.expect(Tok.LBRACE)
            items = [self.expect_ident()]
            while self.at(Tok.COMMA):
                self.consume()
                if self.at(Tok.RBRACE):
                    break
                items.append(self.expect_ident())
            self.expect(Tok.RBRACE)
            return A.TEnum(items, t.pos)
        if t.tok == Tok.RECORD:
            self.consume()
            fields = self._parse_fields()
            return A.TRecord(fields, t.pos)
        if t.tok == Tok.EXCEPTION:
            self.consume()
            fields = self._parse_fields()
            return A.TException(fields, t.pos)
        return self.parse_type()

    def _parse_fields(self) -> list[A.TypedField]:
        self.expect(Tok.LBRACE)
        if self.at(Tok.MINUS):
            self.consume()
            self.expect(Tok.RBRACE)
            return []
        fields = [self._parse_typed_field()]
        while self.at(Tok.COMMA):
            self.consume()
            if self.at(Tok.RBRACE):
                break
            fields.append(self._parse_typed_field())
        self.expect(Tok.RBRACE)
        return fields

    def _parse_typed_field(self) -> A.TypedField:
        name = self.expect_ident()
        self.expect(Tok.COLON)
        ty = self.parse_type()
        return A.TypedField(ty, name)

    # ------------------------------------------------------------------
    # Statements
    # ------------------------------------------------------------------

    def parse_stmts(
        self,
        terminators: frozenset = frozenset(),
        dedent_col: Optional[int] = None,
        tree_mode: bool = False,
    ) -> list[A.Stmt]:
        stmts: list[A.Stmt] = []
        while True:
            t = self.peek_raw(0)
            if t.tok in (Tok.EOL, Tok.INDENT):
                self.consume_raw()
                continue
            if t.tok == Tok.DEDENT:
                if dedent_col is not None and t.pos[1] <= dedent_col:
                    break
                self.consume_raw()
                continue
            if t.tok == Tok.EOF:
                break
            lt = self.peek(0)
            if lt.tok in terminators:
                break
            stmts.append(self.parse_stmt(tree_mode=tree_mode))
        return stmts

    def parse_stmt(self, tree_mode: bool = False) -> A.Stmt:
        t = self.peek(0)
        tok = t.tok
        if tok == Tok.IF:
            return self.parse_if()
        if tok == Tok.CASE:
            if tree_mode:
                return self.parse_case_tree()
            return self.parse_case()
        if tok == Tok.WHILE:
            return self.parse_while()
        if tok == Tok.FOR:
            return self.parse_for()
        if tok == Tok.REPEAT:
            return self.parse_repeat()
        if tok == Tok.TRY:
            raise self._error("try/catch is not supported", t.pos)
        if tok in _DIRECTIVE_STMTS:
            return self.parse_directive_stmt()
        if tok == Tok.PASS:
            self.consume()
            self.expect(Tok.SEMICOLON)
            return A.Pass(t.pos)
        if tok == Tok.RETURN:
            self.consume()
            exprs = []
            if not self.at(Tok.SEMICOLON):
                exprs = [self.parse_expr()]
            self.expect(Tok.SEMICOLON)
            return A.Return(exprs, t.pos)
        if tok == Tok.ASSERT:
            self.consume()
            e = self.parse_expr()
            self.expect(Tok.SEMICOLON)
            return A.AssertStmt(e, t.pos)
        if tok == Tok.UNREACHABLE:
            self.consume()
            self.expect(Tok.SEMICOLON)
            return A.Unreachable(t.pos)
        if tok == Tok.THROW:
            self.consume()
            e = self.parse_expr()
            self.expect(Tok.SEMICOLON)
            return A.Throw(e, t.pos)
        if tok in (Tok.PRINT, Tok.PRINTLN):
            self.consume()
            args = []
            if not self.at(Tok.SEMICOLON):
                args = self._parse_expr_list(Tok.SEMICOLON)
            self.expect(Tok.SEMICOLON)
            return A.Print(args, tok == Tok.PRINTLN, False, t.pos)
        if tok == Tok.DEBUG:
            self.consume()
            args = []
            if not self.at(Tok.SEMICOLON):
                args = self._parse_expr_list(Tok.SEMICOLON)
            self.expect(Tok.SEMICOLON)
            return A.Print(args, True, True, t.pos)
        if tok == Tok.PRAGMA:
            self.consume()
            name = self.expect_ident()
            args = []
            if not self.at(Tok.SEMICOLON):
                args = self._parse_expr_list(Tok.SEMICOLON)
            self.expect(Tok.SEMICOLON)
            return A.Pragma(name, args, t.pos)
        if tok in (Tok.LET, Tok.VAR, Tok.CONSTANT):
            return self.parse_local_decl()
        if tok == Tok.ARBITRARY:
            # `ARBITRARY : ty;` used as an effect-less statement in
            # Constraint blocks; parse and drop.
            self.consume()
            if self.at(Tok.COLON):
                self.consume()
                self.parse_type()
            self.expect(Tok.SEMICOLON)
            return A.Pass(t.pos)
        if tok == Tok.IDENT and self.peek(1).tok in (Tok.LPAR, Tok.LBRACE):
            return self.parse_call_or_setter_stmt()
        lv = self.parse_lexpr()
        self.expect(Tok.EQ)
        e = self.parse_expr()
        self.expect(Tok.SEMICOLON)
        return A.Assign(lv, e, t.pos)

    def parse_if(self) -> A.If:
        t = self.expect(Tok.IF)
        cond = self.parse_expr()
        self.expect(Tok.THEN)
        then = self.parse_stmts(frozenset({Tok.ELSE, Tok.ELSIF, Tok.END}))
        elsifs: list[tuple[A.Expr, list[A.Stmt]]] = []
        while self.at(Tok.ELSIF):
            self.consume()
            c = self.parse_expr()
            self.expect(Tok.THEN)
            elsifs.append(
                (c, self.parse_stmts(frozenset({Tok.ELSE, Tok.ELSIF, Tok.END})))
            )
        else_: list[A.Stmt] = []
        if self.at(Tok.ELSE):
            self.consume()
            else_ = self.parse_stmts(frozenset({Tok.END}))
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.If(cond, then, elsifs, else_, t.pos)

    def parse_case(self) -> A.Case:
        t = self.expect(Tok.CASE)
        subject = self.parse_expr()
        self.expect(Tok.OF)
        alts: list[A.CaseAlt] = []
        while self.at(Tok.WHEN):
            wt = self.consume()
            pats = self._parse_case_pattern()
            where = None
            if self.at(Tok.WHERE):
                self.consume()
                where = self.parse_expr()
            self.expect(Tok.ARROW)
            stmts = self.parse_stmts(frozenset({Tok.WHEN, Tok.OTHERWISE, Tok.END}))
            alts.append(A.CaseAlt(pats, where, stmts, wt.pos))
        otherwise: Optional[list[A.Stmt]] = None
        if self.at(Tok.OTHERWISE):
            self.consume()
            self.expect(Tok.ARROW)
            otherwise = self.parse_stmts(frozenset({Tok.END}))
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.Case(subject, alts, otherwise, t.pos)

    def parse_case_tree(self) -> A.Case:
        """case statement inside a decode tree: arms are indentation-terminated.

        mra_tools decode trees use ``case e of`` INDENT ``when p => body``
        DEDENT (no ``end;``); arm bodies are either indented blocks or inline
        directives up to end of line.
        """
        t = self.expect(Tok.CASE)
        subject = self.parse_expr()
        self.expect(Tok.OF)
        case_col = t.pos[1]
        alts: list[A.CaseAlt] = []
        otherwise: Optional[list[A.Stmt]] = None
        while True:
            self._skip_raw_eols()
            r = self.peek_raw(0)
            if r.tok == Tok.INDENT:
                self.consume_raw()
                continue
            if r.tok == Tok.DEDENT:
                if r.pos[1] <= case_col:
                    break
                # closes an arm-body indent; arms continue at this level
                self.consume_raw()
                continue
            if r.tok == Tok.EOF:
                break
            if r.tok == Tok.WHEN:
                wt = self.consume()
                pats = self._parse_case_pattern()
                where = None
                if self.at(Tok.WHERE):
                    self.consume()
                    where = self.parse_expr()
                self.expect(Tok.ARROW)
                stmts = self._parse_tree_arm_body()
                alts.append(A.CaseAlt(pats, where, stmts, wt.pos))
                continue
            if r.tok == Tok.OTHERWISE:
                self.consume()
                self.expect(Tok.ARROW)
                otherwise = self._parse_tree_arm_body()
                break
            break
        return A.Case(subject, alts, otherwise, t.pos)

    def _parse_tree_arm_body(self) -> list[A.Stmt]:
        self._skip_raw_eols()
        r = self.peek_raw(0)
        if r.tok == Tok.INDENT:
            self.consume_raw()
            stmts = self.parse_stmts(dedent_col=r.pos[1], tree_mode=True)
            self._skip_raw_eols()
            self.expect_raw(Tok.DEDENT)
            return stmts
        # inline arm: statements up to end of line
        stmts: list[A.Stmt] = []
        while True:
            rt = self.peek_raw(0)
            if rt.tok in (Tok.EOL, Tok.DEDENT, Tok.EOF, Tok.WHEN, Tok.OTHERWISE):
                break
            stmts.append(self.parse_stmt(tree_mode=True))
        self._skip_raw_eols()
        return stmts

    def parse_while(self) -> A.While:
        t = self.expect(Tok.WHILE)
        cond = self.parse_expr()
        limit = None
        if self.at(Tok.LOOPLIMIT):
            self.consume()
            limit = self.parse_expr()
        self.expect(Tok.DO)
        body = self.parse_stmts(frozenset({Tok.END}))
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.While(cond, limit, body, t.pos)

    def parse_for(self) -> A.For:
        t = self.expect(Tok.FOR)
        var = self.expect_ident()
        self.expect(Tok.EQ)
        start = self.parse_expr()
        dt = self.peek(0)
        if dt.tok == Tok.TO:
            direction = "to"
        elif dt.tok == Tok.DOWNTO:
            direction = "downto"
        else:
            raise self._error("expected TO or DOWNTO", dt.pos)
        self.consume()
        end = self.parse_expr()
        limit = None
        if self.at(Tok.LOOPLIMIT):
            self.consume()
            limit = self.parse_expr()
        self.expect(Tok.DO)
        body = self.parse_stmts(frozenset({Tok.END}))
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.For(var, start, direction, end, limit, body, t.pos)

    def parse_repeat(self) -> A.Repeat:
        t = self.expect(Tok.REPEAT)
        body = self.parse_stmts(frozenset({Tok.UNTIL}))
        self.expect(Tok.UNTIL)
        cond = self.parse_expr()
        limit = None
        if self.at(Tok.LOOPLIMIT):
            self.consume()
            limit = self.parse_expr()
        self.expect(Tok.SEMICOLON)
        return A.Repeat(body, cond, limit, t.pos)

    def parse_directive_stmt(self) -> A.DirectiveStmt:
        t = self.peek(0)
        if t.tok == Tok.UU_FIELD:
            self.consume()
            name = self.expect_ident()
            msb = self._int(self.expect(Tok.INT_LIT))
            self.expect(Tok.PLUS_COLON)
            width = self._int(self.expect(Tok.INT_LIT))
            return A.DirectiveStmt("__field", [name, msb, width], t.pos)
        if t.tok == Tok.UU_ENCODING:
            self.consume()
            name = self.expect_ident()
            return A.DirectiveStmt("__encoding", [name], t.pos)
        if t.tok in (
            Tok.UU_NOP,
            Tok.UU_UNALLOCATED,
            Tok.UU_UNPREDICTABLE,
            Tok.UU_EXCEPTION_TAKEN,
        ):
            self.consume()
            return A.DirectiveStmt(t.value, [], t.pos)
        raise self._error(f"unexpected directive {t.tok.name}", t.pos)

    def parse_local_decl(self) -> A.Stmt:
        t = self.peek(0)
        kw = {Tok.LET: "let", Tok.VAR: "var", Tok.CONSTANT: "constant"}[t.tok]
        self.consume()
        names = self.parse_decl_item()
        ty = None
        # `var a, b : ty;` (v1 multi-var local declaration)
        if kw == "var" and self.at(Tok.COMMA):
            while self.at(Tok.COMMA):
                self.consume()
                names.append(self.expect_ident())
            self.expect(Tok.COLON)
            ty = self.parse_type()
            self.expect(Tok.SEMICOLON)
            return A.Decl("var", names, ty, None, t.pos)
        if self.at(Tok.COLON):
            self.consume()
            ty = self.parse_type()
        if kw == "var" and self.at(Tok.SEMICOLON):
            self.expect(Tok.SEMICOLON)
            return A.Decl("var", names, ty, None, t.pos)
        self.expect(Tok.EQ)
        init = self.parse_expr()
        self.expect(Tok.SEMICOLON)
        return A.Decl(kw, names, ty, init, t.pos)

    def parse_decl_item(self) -> list[Optional[str]]:
        t = self.peek(0)
        if t.tok == Tok.IDENT:
            self.consume()
            return [t.value]
        if t.tok == Tok.LPAR:
            self.consume()
            items: list[Optional[str]] = []
            while True:
                it = self.peek(0)
                if it.tok == Tok.MINUS:
                    self.consume()
                    items.append(None)
                elif it.tok == Tok.IDENT:
                    self.consume()
                    items.append(it.value)
                else:
                    raise self._error("expected identifier or '-'", it.pos)
                if self.at(Tok.COMMA):
                    self.consume()
                    continue
                break
            self.expect(Tok.RPAR)
            return items
        raise self._error("expected declaration item", t.pos)

    def parse_call_or_setter_stmt(self) -> A.Stmt:
        t = self.peek(0)
        call = self.parse_call()
        access: list[A.Access] = []
        while self.at(Tok.DOT) and self.peek(1).tok == Tok.IDENT:
            self.consume()
            n = self.expect(Tok.IDENT)
            access.append(A.FieldAccess(n.value, n.pos))
        fields = None
        if self.at(Tok.DOT) and self.peek(1).tok == Tok.LBRACKET:
            self.consume()
            self.consume()
            fields = self._parse_ident_list(Tok.RBRACKET)
            self.expect(Tok.RBRACKET)
        slices: list[A.SliceSpec] = []
        if self.at(Tok.LBRACKET):
            slices = self._parse_slices()
        if self.at(Tok.EQ):
            self.consume()
            rhs = self.parse_expr()
            self.expect(Tok.SEMICOLON)
            base: A.LExpr = A.LCall(call, access, slices, t.pos)
            if fields is not None:
                base = A.LSetFields(base, fields, t.pos)
            return A.Assign(base, rhs, t.pos)
        self.expect(Tok.SEMICOLON)
        return A.CallStmt(call.name, call.params, call.args, call.pos)

    def parse_lexpr(self) -> A.LExpr:
        t = self.peek(0)
        if t.tok == Tok.MINUS:
            self.consume()
            return A.LDiscard(t.pos)
        if t.tok == Tok.LPAR:
            self.consume()
            items: list[Optional[A.LExpr]] = []
            while True:
                it = self.peek(0)
                if it.tok == Tok.MINUS:
                    self.consume()
                    items.append(None)
                else:
                    items.append(self._parse_basic_lexpr())
                if self.at(Tok.COMMA):
                    self.consume()
                    continue
                break
            self.expect(Tok.RPAR)
            return A.LTuple(items, t.pos)
        if t.tok == Tok.IDENT:
            base = self._parse_basic_lexpr()
            if self.at(Tok.DOT) and self.peek(1).tok == Tok.LBRACKET:
                self.consume()
                self.consume()
                fields = self._parse_ident_list(Tok.RBRACKET)
                self.expect(Tok.RBRACKET)
                return A.LSetFields(base, fields, t.pos)
            if self.at(Tok.DOT) and self.peek(1).tok == Tok.LPAR:
                # x.(f1, -, f2) — parenthesised field list (discards allowed)
                self.consume()
                self.consume()
                fields: list = []
                while True:
                    it = self.peek(0)
                    if it.tok == Tok.MINUS:
                        self.consume()
                        fields.append(None)
                    else:
                        fields.append(self.expect_ident())
                    if self.at(Tok.COMMA):
                        self.consume()
                        continue
                    break
                self.expect(Tok.RPAR)
                return A.LSetFields(base, fields, t.pos)
            return base
        raise self._error(f"expected lvalue, got {t.tok.name}", t.pos)

    def _parse_basic_lexpr(self) -> A.LVar:
        t = self.peek(0)
        name = self.expect_ident()
        access: list[A.Access] = []
        slices: list[A.SliceSpec] = []
        while True:
            t = self.peek(0)
            if t.tok == Tok.DOT and self.peek(1).tok == Tok.IDENT:
                self.consume()
                n = self.expect(Tok.IDENT)
                access.append(A.FieldAccess(n.value, n.pos))
            elif t.tok == Tok.LLBRACKET:
                self.consume()
                idx = self.parse_expr()
                self.expect(Tok.RRBRACKET)
                access.append(A.ArrayAccess(idx, t.pos))
            elif t.tok == Tok.LBRACKET:
                slices = self._parse_slices()
            else:
                break
        return A.LVar(name, access, slices, t.pos)

    # ------------------------------------------------------------------
    # Top-level declarations
    # ------------------------------------------------------------------

    def parse_top_decl(self):
        t = self.peek(0)
        if t.tok == Tok.UU_INSTRUCTION:
            return self.parse_instruction()
        if t.tok == Tok.UU_DECODE:
            return self.parse_decode_tree()
        if t.tok == Tok.UU_REGISTER:
            return self.parse_register()
        if t.tok == Tok.ARRAY:
            # reg2asl emits `array [lo..hi] of __register ...` (v0-style)
            return self.parse_register()
        if t.tok == Tok.TYPE:
            return self.parse_type_decl()
        if t.tok == Tok.FUNC:
            return self.parse_func_decl()
        if t.tok in (Tok.PURE, Tok.READONLY, Tok.NORETURN):
            # only valid before FUNC
            return self.parse_func_decl()
        if t.tok in (Tok.IMPDEF, Tok.IMPLEMENTATION):
            nxt = self.peek(1)
            if nxt.tok == Tok.FUNC:
                return self.parse_func_decl()
            if nxt.tok == Tok.ACCESSOR:
                return self.parse_accessor()
        if t.tok == Tok.ACCESSOR:
            return self.parse_accessor()
        if t.tok in (Tok.LET, Tok.CONSTANT, Tok.VAR, Tok.CONFIG):
            return self.parse_global()
        raise self._error(f"unexpected top-level token {t.tok.name}", t.pos)

    def parse_func_decl(self) -> A.FuncDecl:
        t = self.peek(0)
        qualifier = None
        if t.tok in (Tok.PURE, Tok.READONLY, Tok.NORETURN):
            qualifier = t.tok.name.lower()
            self.consume()
        override = None
        t = self.peek(0)
        if t.tok in (Tok.IMPDEF, Tok.IMPLEMENTATION):
            override = t.tok.name.lower()
            self.consume()
        ft = self.expect(Tok.FUNC)
        name = self.expect_ident()
        params = self._parse_braced_params()
        args = self._parse_func_args()
        return_type = None
        if self.at(Tok.ARROW):
            self.consume()
            return_type = self.parse_type()
        recurse = None
        if self.at(Tok.RECURSELIMIT):
            self.consume()
            recurse = self.parse_expr()
        self.expect(Tok.BEGIN)
        body = self.parse_stmts(frozenset({Tok.END}))
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.FuncDecl(
            name, params, args, return_type, body, qualifier, override, recurse, ft.pos
        )

    def _parse_braced_params(self) -> list[A.Param]:
        params: list[A.Param] = []
        if self.at(Tok.LBRACE):
            self.consume()
            while not self.at(Tok.RBRACE):
                n = self.expect_ident()
                ty = None
                if self.at(Tok.COLON):
                    self.consume()
                    ty = self.parse_type()
                params.append(A.Param(n, ty))
                if self.at(Tok.COMMA):
                    self.consume()
                else:
                    break
            self.expect(Tok.RBRACE)
        return params

    def _parse_func_args(self) -> list[A.Param]:
        args: list[A.Param] = []
        self.expect(Tok.LPAR)
        while not self.at(Tok.RPAR):
            n = self.expect_ident()
            self.expect(Tok.COLON)
            ty = self.parse_type()
            args.append(A.Param(n, ty))
            if self.at(Tok.COMMA):
                self.consume()
            else:
                break
        self.expect(Tok.RPAR)
        return args

    def parse_type_decl(self) -> A.TypeDecl:
        t = self.expect(Tok.TYPE)
        name = self.expect_ident()
        self.expect(Tok.OF)
        ty = self.parse_ty_decl()
        self.expect(Tok.SEMICOLON)
        return A.TypeDecl(name, ty, t.pos)

    def parse_global(self):
        t = self.peek(0)
        kw = {
            Tok.LET: "let",
            Tok.CONSTANT: "constant",
            Tok.VAR: "var",
            Tok.CONFIG: "config",
        }[t.tok]
        self.consume()
        # `var a, b : ty;`
        if (
            kw == "var"
            and self.peek(0).tok == Tok.IDENT
            and self.peek(1).tok == Tok.COMMA
        ):
            names = self._parse_ident_list(Tok.COLON)
            self.expect(Tok.COLON)
            ty = self.parse_type()
            self.expect(Tok.SEMICOLON)
            return A.VarDecls(names, ty, t.pos)
        name = self.expect_ident()
        ty = None
        if self.at(Tok.COLON):
            self.consume()
            if self.at(Tok.COLLECTION):
                t2 = self.consume()
                ty = A.TCollection(self._parse_fields(), t2.pos)
            else:
                ty = self.parse_type()
        if self.at(Tok.EQ):
            self.consume()
            init = self.parse_expr()
            self.expect(Tok.SEMICOLON)
            return A.GlobalStorage(kw, name, ty, init, t.pos)
        if kw == "var":
            self.expect(Tok.SEMICOLON)
            return A.GlobalStorage("var", name, ty, None, t.pos)
        raise self._error("expected '=' in global declaration", t.pos)

    def parse_accessor(self) -> A.AccessorDecl:
        t = self.peek(0)
        override = None
        if t.tok in (Tok.IMPDEF, Tok.IMPLEMENTATION):
            override = t.tok.name.lower()
            self.consume()
        at = self.expect(Tok.ACCESSOR)
        name = self.expect_ident()
        params = self._parse_braced_params()
        args = self._parse_func_args()
        self.expect(Tok.BEQ)
        setter_arg = self.expect_ident()
        self.expect(Tok.COLON)
        setter_ty = self.parse_type()
        self.expect(Tok.BEGIN)
        getter: Optional[list[A.Stmt]] = None
        setter: Optional[list[A.Stmt]] = None
        readonly = False
        self._skip_raw_eols()
        # getter first (possibly readonly)
        if self.at(Tok.READONLY) or self.at(Tok.GETTER):
            if self.at(Tok.READONLY):
                self.consume()
                readonly = True
            self.expect(Tok.GETTER)
            getter = self.parse_stmts(frozenset({Tok.END}))
            self.expect(Tok.END)
            self.expect(Tok.SEMICOLON)
            if self.at(Tok.SETTER):
                self.consume()
                setter = self.parse_stmts(frozenset({Tok.END}))
                self.expect(Tok.END)
                self.expect(Tok.SEMICOLON)
        elif self.at(Tok.SETTER):
            self.consume()
            setter = self.parse_stmts(frozenset({Tok.END}))
            self.expect(Tok.END)
            self.expect(Tok.SEMICOLON)
            if self.at(Tok.READONLY):
                self.consume()
                readonly = True
            self.expect(Tok.GETTER)
            getter = self.parse_stmts(frozenset({Tok.END}))
            self.expect(Tok.END)
            self.expect(Tok.SEMICOLON)
        else:
            raise self._error("expected getter or setter", self.peek(0).pos)
        self.expect(Tok.END)
        self.expect(Tok.SEMICOLON)
        return A.AccessorDecl(
            name,
            params,
            args,
            setter_arg,
            setter_ty,
            getter,
            setter or [],
            readonly,
            override,
            at.pos,
        )

    # ------------------------------------------------------------------
    # mra_tools directive declarations
    # ------------------------------------------------------------------

    def parse_instruction(self) -> A.Instruction:
        t = self.expect(Tok.UU_INSTRUCTION)
        name = self.expect_ident()
        self._skip_raw_eols()
        self.expect_raw(Tok.INDENT)
        encodings: list[A.Encoding] = []
        execute: Optional[list[A.Stmt]] = None
        postdecode: list[A.Stmt] = []
        while True:
            self._skip_raw_eols()
            t = self.peek_raw(0)
            if t.tok == Tok.DEDENT or t.tok == Tok.EOF:
                break
            if t.tok == Tok.UU_ENCODING:
                encodings.append(self.parse_encoding())
            elif t.tok == Tok.UU_EXECUTE:
                execute = self.parse_exec_block()
            elif t.tok == Tok.UU_POSTDECODE:
                postdecode = self.parse_postdecode_block()
            elif t.tok == Tok.UU_CONDITIONAL:
                self.consume_raw()
                self._skip_raw_eols()
            else:
                raise self._error(
                    f"unexpected token in __instruction: {t.tok.name}", t.pos
                )
        self.expect_raw(Tok.DEDENT)
        return A.Instruction(name, encodings, execute, postdecode)

    def parse_encoding(self) -> A.Encoding:
        t = self.expect(Tok.UU_ENCODING)
        name = self.expect_ident()
        self._skip_raw_eols()
        self.expect_raw(Tok.INDENT)
        instruction_set = None
        fields: list[A.FieldDecl] = []
        opcode: Optional[str] = None
        guard: Optional[A.Expr] = None
        unpredictables: list[A.Expr] = []
        decode: list[A.Stmt] = []
        postdecode: list[A.Stmt] = []
        while True:
            self._skip_raw_eols()
            t = self.peek_raw(0)
            if t.tok == Tok.DEDENT or t.tok == Tok.EOF:
                break
            if t.tok == Tok.UU_INSTRUCTION_SET:
                self.consume()
                instruction_set = self.expect_ident()
            elif t.tok == Tok.UU_FIELD:
                self.consume()
                fname = self.expect_ident()
                msb = self._int(self.expect(Tok.INT_LIT))
                self.expect(Tok.PLUS_COLON)
                width = self._int(self.expect(Tok.INT_LIT))
                fields.append(A.FieldDecl(fname, msb, width, t.pos))
            elif t.tok == Tok.UU_OPCODE:
                self.consume()
                op = self.peek(0)
                if op.tok not in (Tok.MASK_LIT, Tok.BITS_LIT):
                    raise self._error("expected bit pattern", op.pos)
                self.consume()
                opcode = op.value
            elif t.tok == Tok.UU_GUARD:
                self.consume()
                guard = self.parse_expr()
            elif t.tok == Tok.UU_UNPREDICTABLE_UNLESS:
                self.consume()
                unpredictables.append(self.parse_expr())
            elif t.tok == Tok.UU_DECODE:
                decode = self.parse_directive_block()
            elif t.tok == Tok.UU_POSTDECODE:
                postdecode = self.parse_directive_block()
            else:
                raise self._error(
                    f"unexpected token in __encoding: {t.tok.name}", t.pos
                )
        self.expect_raw(Tok.DEDENT)
        return A.Encoding(
            name,
            instruction_set,
            fields,
            opcode,
            guard,
            unpredictables,
            decode,
            postdecode,
            t.pos,
        )

    def parse_directive_block(self) -> list[A.Stmt]:
        # current token is the __decode/__execute/__postdecode directive
        t = self.consume()
        self._skip_raw_eols()
        r = self.peek_raw(0)
        if r.tok == Tok.INDENT:
            self.consume_raw()
            stmts = self.parse_stmts(dedent_col=t.pos[1])
            self._skip_raw_eols()
            self.expect_raw(Tok.DEDENT)
            return stmts
        return []

    def parse_exec_block(self) -> list[A.Stmt]:
        # __execute [__conditional]
        t = self.consume()
        if self.peek(0).tok == Tok.UU_CONDITIONAL:
            self.consume()
        self._skip_raw_eols()
        r = self.peek_raw(0)
        if r.tok == Tok.INDENT:
            self.consume_raw()
            stmts = self.parse_stmts(dedent_col=t.pos[1])
            self._skip_raw_eols()
            self.expect_raw(Tok.DEDENT)
            return stmts
        return []

    def parse_postdecode_block(self) -> list[A.Stmt]:
        return self.parse_directive_block()

    def parse_decode_tree(self) -> A.DecodeTree:
        t = self.expect(Tok.UU_DECODE)
        name = self.expect_ident()
        self._skip_raw_eols()
        self.expect_raw(Tok.INDENT)
        body = self.parse_stmts(dedent_col=t.pos[1], tree_mode=True)
        self._skip_raw_eols()
        self.expect_raw(Tok.DEDENT)
        return A.DecodeTree(name, body, t.pos)

    def parse_register(self) -> A.RegisterDecl:
        t = self.peek(0)
        array_lo = array_hi = None
        if t.tok == Tok.ARRAY:
            # array [[lo..hi]] of __register ... (v1) or
            # array [lo..hi] of __register ... (reg2asl output)
            self.consume()
            if self.at(Tok.LLBRACKET):
                self.consume()
                lo = self.parse_expr()
                self.expect(Tok.SLICING)
                hi = self.parse_expr()
                self.expect(Tok.RRBRACKET)
                lo = self._const_int(lo)
                hi = self._const_int(hi)
            else:
                self.expect(Tok.LBRACKET)
                lo = self._int(self.expect(Tok.INT_LIT))
                self.expect(Tok.SLICING)
                hi = self._int(self.expect(Tok.INT_LIT))
                self.expect(Tok.RBRACKET)
            self.expect(Tok.OF)
            if lo is None or hi is None:
                raise self._error("register array bounds must be constant", t.pos)
            array_lo, array_hi = lo, hi
            t = self.peek(0)
        self.expect(Tok.UU_REGISTER)
        size = self._int(self.expect(Tok.INT_LIT))
        self.expect(Tok.LBRACE)
        fields: list[tuple[int, int, Optional[str]]] = []
        if not self.at(Tok.RBRACE):
            while True:
                msb = self._int(self.expect(Tok.INT_LIT))
                self.expect(Tok.COLON)
                lsb = self._int(self.expect(Tok.INT_LIT))
                name = None
                if self.peek(0).tok == Tok.IDENT:
                    name = self.expect_ident()
                fields.append((msb, lsb, name))
                if self.at(Tok.COMMA):
                    self.consume()
                    continue
                break
        self.expect(Tok.RBRACE)
        name = self.expect_ident()
        self.expect(Tok.SEMICOLON)
        return A.RegisterDecl(size, fields, name, array_lo, array_hi, t.pos)

    def _const_int(self, e: A.Expr) -> Optional[int]:
        if isinstance(e, A.Literal):
            if e.kind == "int":
                v = str(e.value)
                return int(v, 16) if v.lower().startswith("0x") else int(v)
        return None

    # ------------------------------------------------------------------
    # File
    # ------------------------------------------------------------------

    def parse_file(self) -> A.AslFile:
        decls = []
        while True:
            self._skip_raw_eols()
            t = self.peek_raw(0)
            if t.tok == Tok.EOF:
                break
            if t.tok == Tok.DEDENT:
                self.consume_raw()
                continue
            decls.append(self.parse_top_decl())
        return A.AslFile(decls)


def parse(text: str, source: str = "<input>") -> A.AslFile:
    return Parser(text, source).parse_file()
