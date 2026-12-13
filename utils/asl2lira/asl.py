"""A small parser for the ASL pseudocode subset used by A64 integer
instructions (add/sub/logical families and the shared support functions).

The Arm XML stores the pseudocode as flat text in <pstext> blocks; this
module turns that text into a small AST (see asl.Ast below) that the
lowering (lower.py) converts into LIRA IR.

Unsupported constructs raise AslError with the offending text instead of
being silently mis-converted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional


class AslError(Exception):
    pass


# ---------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------
@dataclass
class Var:
    name: str


@dataclass
class BitLit:
    pattern: str            # e.g. '0', '000000x', '11'


@dataclass
class IntLit:
    value: int


@dataclass
class UnOp:
    op: str                 # 'NOT', '-', '~'
    operand: "Expr"


@dataclass
class BinOp:
    op: str                 # + - * / == != < > <= >= && || & | ^ << >> ::
    lhs: "Expr"
    rhs: "Expr"


@dataclass
class Call:
    name: str
    args: list["Expr"] = field(default_factory=list)


@dataclass
class Accessor:
    """A parameterized call: name{param}(args), e.g. X{datasize}(n)."""
    name: str
    param: Optional["Expr"]   # the {..} argument (None for the plain call)
    args: list["Expr"] = field(default_factory=list)


@dataclass
class Index:
    base: "Expr"
    idx: "Expr"


@dataclass
class Slice:
    base: "Expr"
    hi: "Expr"
    lo: "Expr"


@dataclass
class Concat:
    items: list["Expr"]


@dataclass
class Dotted:
    base: "Expr"
    field: str
    fields: Optional[list[str]] = None   # PSTATE.[N,Z,C,V] -> ['N','Z','C','V']


@dataclass
class IfExpr:
    cond: "Expr"
    then: "Expr"
    else_: "Expr"


@dataclass
class InExpr:
    """`x IN {'101', '110'}` set membership."""
    expr: "Expr"
    patterns: list["Expr"]      # BitLit / IntLit items


@dataclass
class Cast:
    """`expr as type` (e.g. `UInt(imm3) as integer{0..4}`)."""
    expr: "Expr"
    typ: str


@dataclass
class Discard:
    """The `-` placeholder in a multi-assignment target list."""
    pass


Expr = (Var | BitLit | IntLit | UnOp | BinOp | Call | Accessor | Index | Slice
        | Concat | Dotted | IfExpr | InExpr | Cast | Discard)


# ---------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------
@dataclass
class IfStmt:
    cond: Expr
    then: list["Stmt"]
    else_: list["Stmt"] = field(default_factory=list)


@dataclass
class ForStmt:
    name: str
    start: Expr
    end: Expr
    body: list["Stmt"]


@dataclass
class LetStmt:
    name: str
    typ: Optional[str]        # e.g. 'bits(datasize)', 'integer{}', 'bit'
    value: Expr


@dataclass
class VarStmt:
    names: list[str]
    typ: Optional[str]


@dataclass
class AssignStmt:
    target: Expr
    value: Expr


@dataclass
class MultiAssignStmt:
    targets: list[Expr]       # (result, -) — the Discard for `-`
    fn: Accessor | Call       # AddWithCarry{datasize}(...)


@dataclass
class ReturnStmt:
    values: list[Expr]        # (result, n::z::c::v) — the items


@dataclass
class CallStmt:
    call: Call | Accessor     # EndOfDecode(Decode_UNDEF); Unreachable();


@dataclass
class CaseStmt:
    expr: Expr
    whens: list[tuple[str, list["Stmt"]]]   # the pattern, the body
    default: list["Stmt"] = field(default_factory=list)


@dataclass
class AssertStmt:
    expr: Expr


@dataclass
class PassStmt:
    pass


Stmt = (IfStmt | LetStmt | VarStmt | AssignStmt | MultiAssignStmt | ReturnStmt
        | CallStmt | CaseStmt | AssertStmt | PassStmt)


@dataclass
class FuncDef:
    """A support function (e.g. AddWithCarry) parsed from shared_pseudocode.xml."""
    name: str
    tparam: Optional[str]         # the {N} parameter name (None if no parameterization)
    params: list[tuple[str, Optional[str]]]   # (name, type)
    rettypes: list[str]           # the => (bits(N), bits(4)) types
    body: list[Stmt]


# ---------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------
_KEYWORDS = {
    'if', 'then', 'elsif', 'else', 'end', 'let', 'var', 'return',
    'case', 'of', 'when', 'assert', 'pass', 'begin', 'func', 'UNREACHABLE',
}

# The MRA dialect: the type-led declarations (bits(datasize) result;) and the
# bare markers of the decoded pseudocode (if shift == '11' then UNDEFINED;).
_TYPE_NAMES = {
    'integer', 'boolean', 'bit', 'bits', 'ShiftType', 'FPRounding',
    'AccessType', 'PrefetchOp',
}
_BARE_MARKERS = {'UNDEFINED', 'UNPREDICTABLE', 'UNALLOCATED', 'SEE'}
_OPS = ['::', '||', '&&', '==', '!=', '<=', '>=', '<<', '>>', '=>',
        '+', '-', '*', '/', '<', '>', '&', '|', '^', '~',
        '.', ',', ':', ';', '(', ')', '[', ']', '{', '}']
_TOKEN_RE = re.compile(
    r"'(?:[01x]+)'"                       # bit pattern literal
    r"|0x[0-9a-fA-F]+|\d+"                # integers
    r"|[A-Za-z_][A-Za-z0-9_]*"            # identifiers
    r"|::|\|\||&&|==|!=|<=|>=|<<|>>|=>"   # multi-char operators
    r"|[+\-*/<>&|^~=.,:;()\[\]{}!]"   # single-char tokens
)


def tokenize(text: str) -> list[tuple[str, str]]:
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if text.startswith('//', i):       # comment to the end of line
            j = text.find('\n', i)
            i = len(text) if j < 0 else j
            continue
        m = _TOKEN_RE.match(text, i)
        if not m:
            raise AslError(f'cannot tokenize: {text[i:i + 40]!r}')
        g = m.group()
        if g[0] == "'":
            kind = 'bitlit'
        elif g[0].isdigit():
            kind = 'int'
        elif not (g[0].isalpha() or g[0] == '_'):
            kind = 'op'          # operators and punctuation
        else:
            kind = 'ident'
        tokens.append((kind, g))
        i = m.end()
    tokens.append(('eof', 'eof'))
    return tokens


# ---------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------
class _P:
    def __init__(self, text: str):
        self.toks = tokenize(text)
        self.pos = 0

    def peek(self, offset: int = 0) -> tuple[str, str]:
        return self.toks[min(self.pos + offset, len(self.toks) - 1)]

    def next(self) -> tuple[str, str]:
        t = self.peek()
        self.pos += 1
        return t

    def at(self, value: str) -> bool:
        return self.peek()[1] == value

    def expect(self, value: str) -> None:
        if not self.at(value):
            raise AslError(f"expected '{value}', got {self.peek()!r}")
        self.next()

    def ident(self) -> str:
        kind, value = self.next()
        if kind != 'ident':
            raise AslError(f'expected identifier, got {value!r}')
        return value

    # -- statements ---------------------------------------------------
    def stmts(self, end_values: set[str]) -> list[Stmt]:
        out = []
        while not self.at('eof') and self.peek()[1] not in end_values:
            out.append(self.stmt())
        return out

    def stmt(self) -> Stmt:
        kind, value = self.peek()
        if value == 'if':
            return self.if_stmt()
        if value == 'let':
            return self.let_stmt()
        if value == 'var':
            return self.var_stmt()
        if value == 'return':
            return self.return_stmt()
        if value == 'case':
            return self.case_stmt()
        if value == 'for':
            return self.for_stmt()
        if value == 'assert':
            return self.assert_stmt()
        if value == 'pass':
            self.next(); self.expect(';')
            return PassStmt()
        if value == '(':
            return self.multi_assign_stmt()
        if kind == 'ident' and (
            value in _TYPE_NAMES or self.peek(1)[0] == 'ident'
        ):
            return self.typed_stmt()
        # identifier-led: an assignment or a call statement
        target = self.postfix()
        if isinstance(target, (Var, Accessor, Index, Slice, Dotted, Call)):
            if self.at('='):
                self.next()
                value = self.expr()
                self.expect(';')
                return AssignStmt(target, value)
        if isinstance(target, (Call, Accessor)):
            self.expect(';')
            return CallStmt(target)
        if isinstance(target, Var) and target.name in _BARE_MARKERS:
            self.expect(';')
            return CallStmt(target)
        raise AslError(f'unsupported statement starting with {target!r}')

    def typed_stmt(self) -> Stmt:
        """A typed declaration: `bits(datasize) result;` / `integer d = ...;`
        / `bits(64) tmask, wmask;` (the MRA multi-name form)."""
        typ = self.type_text()
        names = [self.ident()]
        while self.at(','):
            self.next()
            names.append(self.ident())
        if self.at(';'):
            self.next()
            return VarStmt(names, typ)
        self.expect('=')
        value = self.expr()
        self.expect(';')
        return LetStmt(names[0], typ, value)

    def if_stmt(self) -> IfStmt:
        self.next()                        # if
        cond = self.expr()
        self.expect('then')
        then = self.stmts({'elsif', 'else', 'end'})
        else_: list[Stmt] = []
        if self.at('elsif'):
            else_ = [self.if_stmt()]
        elif self.at('else'):
            self.next()
            else_ = self.stmts({'end'})
        self.expect('end')
        self.expect(';')
        return IfStmt(cond, then, else_)

    def let_stmt(self) -> LetStmt:
        self.next()                        # let
        name = self.ident()
        typ = None
        if self.at(':'):
            self.next()
            typ = self.type_text()
        self.expect('=')
        value = self.expr()
        self.expect(';')
        return LetStmt(name, typ, value)

    def var_stmt(self) -> VarStmt:
        self.next()                        # var
        names = [self.ident()]
        while self.at(','):
            self.next()
            names.append(self.ident())
        typ = None
        if self.at(':'):
            self.next()
            typ = self.type_text()
        self.expect(';')
        return VarStmt(names, typ)

    def return_stmt(self) -> ReturnStmt:
        self.next()                        # return
        values: list[Expr] = []
        if self.at('('):
            self.next()
            values.append(self.expr())
            while self.at(','):
                self.next()
                values.append(self.expr())
            self.expect(')')
        else:
            values.append(self.expr())
            while self.at(','):
                self.next()
                values.append(self.expr())
        self.expect(';')
        return ReturnStmt(values)

    def case_stmt(self) -> CaseStmt:
        self.next()                        # case
        expr = self.case_subject()
        self.expect('of')
        whens: list[tuple[list[str], list[Stmt]]] = []
        default: list[Stmt] = []
        while not self.at('end'):
            self.expect('when')
            patterns = []
            if self.at('('):
                self.next()
                while not self.at(')'):
                    patterns.append(self._pattern())
                    if self.at(','):
                        self.next()
                self.expect(')')
            else:
                patterns.append(self._pattern())
            # The MRA statement-form has no `=>` (the decode-table rows do).
            if self.at('=>'):
                self.next()
            body = self.stmts({'when', 'otherwise', 'end'})
            whens.append((patterns, body))
            if self.at('otherwise'):
                self.next()
                default = self.stmts({'end'})
                break
        self.expect('end')
        self.expect(';')
        return CaseStmt(expr, whens, default)

    def for_stmt(self) -> "ForStmt":
        self.next()                        # for
        name = self.ident()
        self.expect('=')
        start = self.expr()
        self.expect('to')
        end = self.expr()
        body = self.stmts({'end'})
        self.expect('end')
        self.expect(';')
        return ForStmt(name, start, end, body)

    def case_subject(self) -> Expr:
        """The case subject: an expression or a colon-concatenation."""
        subject = self.expr()
        items = [subject]
        while self.at(':'):
            self.next()
            items.append(self.expr())
        if len(items) > 1:
            return Concat(items)
        return subject

    def _pattern(self) -> str:
        """One case pattern: a literal, '_', or a negated pattern."""
        negated = False
        if self.at('!'):
            self.next()
            negated = True
        pat = self.primary()
        if isinstance(pat, (BitLit, IntLit, Var)):
            text = self._pat_text(pat)
            return f'!{text}' if negated else text
        raise AslError(f'unsupported case pattern {pat!r}')

    def assert_stmt(self) -> AssertStmt:
        self.next()                        # assert
        expr = self.expr()
        self.expect(';')
        return AssertStmt(expr)

    def multi_assign_stmt(self) -> MultiAssignStmt:
        self.expect('(')
        targets = []
        while True:
            if self.at('-') and (self.peek(1)[1] in (',', ')')):
                self.next()
                targets.append(Discard())
            else:
                targets.append(self.primary())
            if self.at(','):
                self.next()
                continue
            break
        self.expect(')')
        self.expect('=')
        fn = self.primary()
        if not isinstance(fn, (Accessor, Call)):
            raise AslError(f'unsupported multi-assignment function {fn!r}')
        self.expect(';')
        return MultiAssignStmt(targets, fn)

    @staticmethod
    def _pat_text(pat) -> str:
        if isinstance(pat, BitLit):
            return pat.pattern
        if isinstance(pat, IntLit):
            return str(pat.value)
        return pat.name

    # -- types --------------------------------------------------------
    def type_text(self) -> str:
        kind, value = self.next()
        out = [value]
        if self.at('('):
            self.next()
            out.append('(')
            depth = 1
            while depth:
                t = self.next()
                if t[0] == 'eof':
                    raise AslError('unterminated type')
                out.append(t[1])
                if t[1] == '(':
                    depth += 1
                elif t[1] == ')':
                    depth -= 1
        elif self.at('{'):
            self.next()
            out.append('{')
            while not self.at('}'):
                t = self.next()
                if t[0] == 'eof':
                    raise AslError('unterminated type')
                out.append(t[1])
            self.next()
            out.append('}')
        return ''.join(out)

    # -- expressions --------------------------------------------------
    def expr(self) -> Expr:
        return self.or_expr()

    def or_expr(self) -> Expr:
        e = self.and_expr()
        while self.at('||'):
            self.next()
            e = BinOp('||', e, self.and_expr())
        return e

    def and_expr(self) -> Expr:
        e = self.eq_expr()
        while self.at('&&'):
            self.next()
            e = BinOp('&&', e, self.eq_expr())
        return e

    def eq_expr(self) -> Expr:
        e = self.rel_expr()
        while self.at('==') or self.at('!='):
            op = self.next()[1]
            e = BinOp(op, e, self.rel_expr())
        return e

    def rel_expr(self) -> Expr:
        e = self.bit_or_expr()
        while True:
            value = self.peek()[1]
            if value in ('<', '>', '<=', '>='):
                self.next()
                e = BinOp(value, e, self.bit_or_expr())
            elif value == 'IN':
                self.next()
                self.expect('{')
                pats = []
                while True:
                    pat = self.primary()
                    if not isinstance(pat, (BitLit, IntLit)):
                        raise AslError(f'unsupported IN pattern {pat!r}')
                    pats.append(pat)
                    if self.at(','):
                        self.next()
                        continue
                    break
                self.expect('}')
                e = InExpr(e, pats)
            else:
                break
        return e

    def bit_or_expr(self) -> Expr:
        e = self.bit_xor_expr()
        while self.at('|') or self.peek()[1] == 'OR':
            self.next()
            e = BinOp('|', e, self.bit_xor_expr())
        return e

    def bit_xor_expr(self) -> Expr:
        e = self.bit_and_expr()
        while self.at('^') or self.peek()[1] in ('EOR', 'XOR'):
            self.next()
            e = BinOp('^', e, self.bit_and_expr())
        return e

    def bit_and_expr(self) -> Expr:
        e = self.shift_expr()
        while self.at('&') or self.peek()[1] == 'AND':
            self.next()
            e = BinOp('&', e, self.shift_expr())
        return e

    def shift_expr(self) -> Expr:
        e = self.concat_expr()
        while self.at('<<') or self.at('>>'):
            op = self.next()[1]
            e = BinOp(op, e, self.concat_expr())
        return e

    def concat_expr(self) -> Expr:
        e = self.add_expr()
        if self.at('::') or self.at(':'):
            items = [e]
            while self.at('::') or self.at(':'):
                self.next()
                items.append(self.add_expr())
            return Concat(items)
        return e

    def add_expr(self) -> Expr:
        e = self.mul_expr()
        while self.at('+') or self.at('-'):
            op = self.next()[1]
            e = BinOp(op, e, self.mul_expr())
        return e

    def mul_expr(self) -> Expr:
        e = self.unary()
        while self.peek()[1] in ('*', '/', 'DIV', 'MOD'):
            op = self.next()[1]
            e = BinOp(op, e, self.unary())
        return e

    def unary(self) -> Expr:
        kind, value = self.peek()
        if value in ('NOT', '-', '~', '!') and kind in ('ident', 'op'):
            self.next()
            return UnOp(value, self.unary())
        return self.postfix()

    def postfix(self) -> Expr:
        e = self.primary()
        while True:
            if self.at('['):
                self.next()
                if self.at(']'):         # the MRA empty index: SP[], X[]
                    self.next()
                    if not isinstance(e, Var):
                        raise AslError(f'unsupported empty index on {e!r}')
                    e = Accessor(e.name, None, [])
                    continue
                hi = self.add_expr()
                if self.at(','):
                    args = [hi]
                    while self.at(','):
                        self.next()
                        args.append(self.add_expr())
                    self.expect(']')
                    if not isinstance(e, Var):
                        raise AslError(f'unsupported multi-arg index on {e!r}')
                    e = Accessor(e.name, None, args)
                    continue
                if self.at(':'):
                    self.next()
                    e = Slice(e, hi, self.add_expr())
                else:
                    e = Index(e, hi)
                self.expect(']')
            elif self.at('.'):
                self.next()
                if self.at('['):
                    self.next()
                    fields = [self.ident()]
                    while self.at(','):
                        self.next()
                        fields.append(self.ident())
                    self.expect(']')
                    e = Dotted(e, fields[0], fields)
                else:
                    e = Dotted(e, self.ident())
            elif self.peek()[1] == 'as':
                self.next()
                e = Cast(e, self.type_text())
            else:
                break
        return e

    def primary(self) -> Expr:
        kind, value = self.peek()
        if kind == 'bitlit':
            self.next()
            return BitLit(value[1:-1])
        if kind == 'int':
            self.next()
            return IntLit(int(value))
        if kind == 'eof':
            raise AslError('unexpected end of input')
        if value == '(':
            self.next()
            e = self.expr()
            self.expect(')')
            return e
        if value == 'if':
            self.next()
            cond = self.expr()
            self.expect('then')
            then = self.expr()
            self.expect('else')
            else_ = self.expr()
            return IfExpr(cond, then, else_)
        if value == 'TRUE':
            self.next()
            return IntLit(1)
        if value == 'FALSE':
            self.next()
            return IntLit(0)
        if kind == 'ident' and value in _TYPE_NAMES:
            typ = self.type_text()
            return Cast(self.primary(), typ)
        name = self.ident()
        if self.at('{'):
            self.next()
            param = None if self.at('}') else self.expr()
            self.expect('}')
            if self.at('('):
                self.next()
                args = self.args()
                return Accessor(name, param, args)
            return Accessor(name, param, [])    # e.g. Zeros{12} without args
        if self.at('('):
            self.next()
            return Call(name, self.args())
        return Var(name)

    def args(self) -> list[Expr]:
        args = []
        if not self.at(')'):
            args.append(self.expr())
            while self.at(','):
                self.next()
                args.append(self.expr())
        self.expect(')')
        return args


# ---------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------
def parse_stmts(text: str) -> list[Stmt]:
    """Parse a <pstext> body (the Decode or Execute section)."""
    return _P(text).stmts({'eof'})


def parse_func(text: str) -> FuncDef:
    """Parse a support function.

    Two forms are accepted: the XML `func Name{param}(args) => (rets) begin ... end;`
    and the MRA bare signature `(rets) Name(args) body...`.
    """
    p = _P(text)
    if p.at('func'):
        p.next()
        name = p.ident()
        tparam = None
        if p.at('{'):
            p.next()
            tparam = p.ident()
            p.expect('}')
        p.expect('(')
        params: list[tuple[str, Optional[str]]] = []
        if not p.at(')'):
            while True:
                pname = p.ident()
                p.expect(':')
                ptype = p.type_text()
                params.append((pname, ptype))
                if p.at(','):
                    p.next()
                    continue
                break
        p.expect(')')
        p.expect('=>')
        p.expect('(')
        rettypes: list[str] = []
        if not p.at(')'):
            while True:
                rettypes.append(p.type_text())
                if p.at(','):
                    p.next()
                    continue
                break
        p.expect(')')
        p.expect('begin')
        body = p.stmts({'end'})
        p.expect('end')
        p.expect(';')
        return FuncDef(name, tparam, params, rettypes, body)

    # The MRA bare signature: (bits(N), bits(4)) AddWithCarry(bits(N) x, ...)
    # or the single-return form without the parentheses:
    # bits(N) ShiftReg(integer reg, ShiftType shiftype, integer amount)
    rettypes: list[str] = []
    if p.at('('):
        p.next()
        while not p.at(')'):
            rettypes.append(p.type_text())
            if p.at(','):
                p.next()
        p.expect(')')
    else:
        rettypes.append(p.type_text())
    name = p.ident()
    p.expect('(')
    params: list[tuple[str, Optional[str]]] = []
    if not p.at(')'):
        while True:
            ptype = p.type_text()
            pname = p.ident()
            params.append((pname, ptype))
            if p.at(','):
                p.next()
                continue
            break
    p.expect(')')
    body = p.stmts({'eof'})
    return FuncDef(name, None, params, rettypes, body)
