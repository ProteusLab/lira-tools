"""ASLv1 tokens (modern ASL from Arm ISA XML 2010-2026).

Reference: herdtools7/asllib Lexer.mll (v1) + Parser.mly (v1).
"""

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any


class Tok(Enum):
    EOF = auto()
    EOL = auto()
    INDENT = auto()
    DEDENT = auto()

    # literals
    IDENT = auto()
    INT_LIT = auto()
    REAL_LIT = auto()
    BITS_LIT = auto()
    MASK_LIT = auto()
    STRING_LIT = auto()
    BOOL_LIT = auto()

    # keywords (v1)
    LET = auto()
    VAR = auto()
    FUNC = auto()
    BEGIN = auto()
    END = auto()
    AS = auto()
    ACCESSOR = auto()
    GETTER = auto()
    SETTER = auto()
    IMPDEF = auto()
    IMPLEMENTATION = auto()
    COLLECTION = auto()
    EXCEPTION = auto()
    PASS = auto()
    PRAGMA = auto()
    PRINT = auto()
    PRINTLN = auto()
    PURE = auto()
    READONLY = auto()
    NORETURN = auto()
    RECURSELIMIT = auto()
    LOOPLIMIT = auto()
    STRING = auto()
    ARBITRARY = auto()
    UNREACHABLE = auto()
    AND = auto()
    DIV = auto()
    MOD = auto()
    NOT = auto()
    OR = auto()
    XOR = auto()
    IN = auto()
    IF = auto()
    THEN = auto()
    ELSE = auto()
    ELSIF = auto()
    CASE = auto()
    OF = auto()
    WHEN = auto()
    WHERE = auto()
    OTHERWISE = auto()
    FOR = auto()
    TO = auto()
    DOWNTO = auto()
    DO = auto()
    WHILE = auto()
    REPEAT = auto()
    UNTIL = auto()
    ASSERT = auto()
    RETURN = auto()
    THROW = auto()
    TRY = auto()
    CATCH = auto()
    TYPE = auto()
    ENUMERATION = auto()
    RECORD = auto()
    CONSTANT = auto()
    CONFIG = auto()
    ARRAY = auto()
    INTEGER = auto()
    REAL = auto()
    BOOLEAN = auto()
    BIT = auto()
    BITS = auto()
    DEBUG = auto()

    # operators
    EQ = auto()            # =
    EQ_EQ = auto()         # ==
    NE = auto()            # !=
    LT = auto()            # <
    GT = auto()            # >
    LE = auto()            # <=
    GE = auto()            # >=
    BEQ = auto()           # <=>
    IMPL = auto()          # ==>
    PLUS = auto()          # +
    MINUS = auto()         # -
    MUL = auto()           # *
    RDIV = auto()          # /
    MOD_OP = auto()        # (unused; MOD is keyword)
    DIVRM = auto()         # DIVRM
    SHL = auto()           # <<
    SHR = auto()           # >>
    BNOT = auto()          # !
    BAND = auto()          # &&
    BOR = auto()           # ||
    COLON = auto()         # :
    COLON_COLON = auto()   # ::
    PLUS_COLON = auto()    # +:
    STAR_COLON = auto()    # *:
    PLUS_PLUS = auto()     # ++
    ARROW = auto()         # =>
    POW = auto()           # ^
    SLICING = auto()       # ..
    DOT = auto()           # .
    COMMA = auto()         # ,
    SEMICOLON = auto()     # ;
    LPAR = auto()          # (
    RPAR = auto()          # )
    LBRACKET = auto()      # [
    RBRACKET = auto()      # ]
    LLBRACKET = auto()     # [[
    RRBRACKET = auto()     # ]]
    LBRACE = auto()        # {
    RBRACE = auto()        # }

    # mra_tools directives
    UU_INSTRUCTION = auto()
    UU_ENCODING = auto()
    UU_INSTRUCTION_SET = auto()
    UU_FIELD = auto()
    UU_OPCODE = auto()
    UU_GUARD = auto()
    UU_UNPREDICTABLE_UNLESS = auto()
    UU_DECODE = auto()
    UU_EXECUTE = auto()
    UU_POSTDECODE = auto()
    UU_CONDITIONAL = auto()
    UU_REGISTER = auto()
    UU_NOP = auto()
    UU_UNALLOCATED = auto()
    UU_UNPREDICTABLE = auto()
    UU_EXCEPTION_TAKEN = auto()


# v1 keywords (lowercase / uppercase per Lexer.mll tr_name)
KEYWORDS = {
    "let": Tok.LET,
    "var": Tok.VAR,
    "func": Tok.FUNC,
    "begin": Tok.BEGIN,
    "end": Tok.END,
    "as": Tok.AS,
    "accessor": Tok.ACCESSOR,
    "getter": Tok.GETTER,
    "setter": Tok.SETTER,
    "impdef": Tok.IMPDEF,
    "implementation": Tok.IMPLEMENTATION,
    "collection": Tok.COLLECTION,
    "exception": Tok.EXCEPTION,
    "pass": Tok.PASS,
    "pragma": Tok.PRAGMA,
    "print": Tok.PRINT,
    "println": Tok.PRINTLN,
    "pure": Tok.PURE,
    "readonly": Tok.READONLY,
    "noreturn": Tok.NORETURN,
    "recurselimit": Tok.RECURSELIMIT,
    "looplimit": Tok.LOOPLIMIT,
    "string": Tok.STRING,
    "ARBITRARY": Tok.ARBITRARY,
    "unreachable": Tok.UNREACHABLE,
    "AND": Tok.AND,
    "DIV": Tok.DIV,
    "DIVRM": Tok.DIVRM,
    "MOD": Tok.MOD,
    "NOT": Tok.NOT,
    "OR": Tok.OR,
    "XOR": Tok.XOR,
    "IN": Tok.IN,
    "if": Tok.IF,
    "then": Tok.THEN,
    "else": Tok.ELSE,
    "elsif": Tok.ELSIF,
    "case": Tok.CASE,
    "of": Tok.OF,
    "when": Tok.WHEN,
    "where": Tok.WHERE,
    "otherwise": Tok.OTHERWISE,
    "for": Tok.FOR,
    "to": Tok.TO,
    "downto": Tok.DOWNTO,
    "do": Tok.DO,
    "while": Tok.WHILE,
    "repeat": Tok.REPEAT,
    "until": Tok.UNTIL,
    "assert": Tok.ASSERT,
    "return": Tok.RETURN,
    "throw": Tok.THROW,
    "try": Tok.TRY,
    "catch": Tok.CATCH,
    "type": Tok.TYPE,
    "enumeration": Tok.ENUMERATION,
    "record": Tok.RECORD,
    "constant": Tok.CONSTANT,
    "config": Tok.CONFIG,
    "array": Tok.ARRAY,
    "integer": Tok.INTEGER,
    "real": Tok.REAL,
    "boolean": Tok.BOOLEAN,
    "bit": Tok.BIT,
    "bits": Tok.BITS,
    "TRUE": Tok.BOOL_LIT,
    "FALSE": Tok.BOOL_LIT,
    "__DEBUG__": Tok.DEBUG,
    "__debug__": Tok.DEBUG,
}

# mra_tools directives (v0 census: only these occur)
DIRECTIVES = {
    "__instruction": Tok.UU_INSTRUCTION,
    "__encoding": Tok.UU_ENCODING,
    "__instruction_set": Tok.UU_INSTRUCTION_SET,
    "__field": Tok.UU_FIELD,
    "__opcode": Tok.UU_OPCODE,
    "__guard": Tok.UU_GUARD,
    "__unpredictable_unless": Tok.UU_UNPREDICTABLE_UNLESS,
    "__decode": Tok.UU_DECODE,
    "__execute": Tok.UU_EXECUTE,
    "__postdecode": Tok.UU_POSTDECODE,
    "__conditional": Tok.UU_CONDITIONAL,
    "__register": Tok.UU_REGISTER,
    "__NOP": Tok.UU_NOP,
    "__UNALLOCATED": Tok.UU_UNALLOCATED,
    "__UNPREDICTABLE": Tok.UU_UNPREDICTABLE,
    "__ExceptionTaken": Tok.UU_EXCEPTION_TAKEN,
}

# operators, longest first
OPERATORS = [
    ("<=>", Tok.BEQ),
    ("==>", Tok.IMPL),
    ("[[", Tok.LLBRACKET),
    ("]]", Tok.RRBRACKET),
    ("::", Tok.COLON_COLON),
    ("*:", Tok.STAR_COLON),
    ("+:", Tok.PLUS_COLON),
    ("++", Tok.PLUS_PLUS),
    ("=>", Tok.ARROW),
    ("==", Tok.EQ_EQ),
    ("!=", Tok.NE),
    ("<=", Tok.LE),
    (">=", Tok.GE),
    ("<<", Tok.SHL),
    (">>", Tok.SHR),
    ("&&", Tok.BAND),
    ("||", Tok.BOR),
    ("..", Tok.SLICING),
    ("=", Tok.EQ),
    ("<", Tok.LT),
    (">", Tok.GT),
    ("+", Tok.PLUS),
    ("-", Tok.MINUS),
    ("*", Tok.MUL),
    ("/", Tok.RDIV),
    ("^", Tok.POW),
    ("!", Tok.BNOT),
    (":", Tok.COLON),
    (".", Tok.DOT),
    (",", Tok.COMMA),
    (";", Tok.SEMICOLON),
    ("(", Tok.LPAR),
    (")", Tok.RPAR),
    ("[", Tok.LBRACKET),
    ("]", Tok.RBRACKET),
    ("{", Tok.LBRACE),
    ("}", Tok.RBRACE),
]

# tokens that increase/decrease the paren depth counter (suppress EOL)
STARTERS = (Tok.LPAR, Tok.LBRACKET, Tok.LLBRACKET, Tok.LBRACE)
ENDERS = (Tok.RPAR, Tok.RBRACKET, Tok.RRBRACKET, Tok.RBRACE)


@dataclass
class Token:
    tok: Tok
    value: Any
    pos: tuple  # (line, col) 1-based

    def __repr__(self):
        return f"Token({self.tok.name}, {self.value!r}, {self.pos})"
