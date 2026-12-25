"""ASL lexer: raw tokenizer (SimpleLexer0.mll port)
and offside rule (lexer0.ml port) producing EOL/INDENT/DEDENT tokens.
"""

from __future__ import annotations

from typing import Iterator, Optional

from asl2lira.errors import AslParseError
from asl2lira.asllib.tokens import (
    DIRECTIVES,
    ENDERS,
    KEYWORDS,
    OPERATORS,
    STARTERS,
    Tok,
    Token,
)

_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_CONT = _IDENT_START | set("0123456789")
_DIGITS = set("0123456789")
_HEX = set("0123456789abcdefABCDEF")
_BITS_CHARS = set("01 ")
# ASLv1 mask charset per Lexer.mll: (bit | 'x' | '(' bit+ ')')*
_MASK_CHARS = set("01x ()")


class _RawLexer:
    """Produces raw tokens without layout handling."""

    def __init__(self, text: str):
        self.text = text
        self.n = len(text)
        self.i = 0
        self.line = 1
        self.col = 1

    def _pos(self) -> tuple[int, int]:
        return self.line, self.col

    def _advance(self, k: int = 1) -> None:
        for _ in range(k):
            if self.i < self.n and self.text[self.i] == "\n":
                self.line += 1
                self.col = 1
            else:
                self.col += 1
            self.i += 1

    def _error(self, msg: str, pos: Optional[tuple[int, int]] = None) -> AslParseError:
        return AslParseError(msg, pos or self._pos())

    def _skip_block_comment(self) -> None:
        # Nested /* */ comments, as in SimpleLexer0.mll ("comment 1 lexbuf").
        # The caller positions us at the opening '/*'.
        self._advance(2)
        depth = 1
        while self.i < self.n and depth > 0:
            if self.text.startswith("/*", self.i):
                depth += 1
                self._advance(2)
            elif self.text.startswith("*/", self.i):
                depth -= 1
                self._advance(2)
            else:
                self._advance()
        if depth != 0:
            raise self._error("unterminated block comment")

    def _skip_line_comment(self) -> None:
        while self.i < self.n and self.text[self.i] != "\n":
            self._advance()

    def _read_ident(self) -> str:
        start = self.i
        while self.i < self.n and self.text[self.i] in _IDENT_CONT:
            self.i += 1
        name = self.text[start : self.i]
        self.col += self.i - start
        return name

    def _read_quoted(self) -> str:
        # At opening quote (either ' or "). ASL escapes: \n \t \" \\.
        quote = self.text[self.i]
        self._advance()
        chars: list[str] = []
        while self.i < self.n and self.text[self.i] != quote:
            c = self.text[self.i]
            if c == "\n":
                raise self._error("unterminated string literal")
            if c == "\\":
                self._advance()
                if self.i >= self.n:
                    raise self._error("unterminated escape sequence")
                esc = self.text[self.i]
                if esc == "n":
                    chars.append("\n")
                elif esc == "t":
                    chars.append("\t")
                elif esc == '"':
                    chars.append('"')
                elif esc == "\\":
                    chars.append("\\")
                else:
                    raise self._error(f"invalid escape sequence \\{esc}")
                self._advance()
                continue
            chars.append(c)
            self._advance()
        if self.i >= self.n:
            raise self._error("unterminated string literal")
        self._advance()  # closing quote
        return "".join(chars)

    def tokens(self) -> Iterator[Token]:
        text = self.text
        while self.i < self.n:
            c = text[self.i]
            if c == "\n":
                pos = self._pos()
                self._advance()
                yield Token(Tok.EOL, "\n", pos)
                continue
            if c in " \t":
                self._advance()
                continue
            if text.startswith("//", self.i) or c == "#":
                self._skip_line_comment()
                continue
            if text.startswith("/*", self.i):
                self._skip_block_comment()
                continue
            if c == '"':
                pos = self._pos()
                yield Token(Tok.STRING_LIT, self._read_quoted(), pos)
                continue
            if c == "'":
                pos = self._pos()
                s = self._read_quoted()
                # BITS_LIT first: only 0/1/space; MASK_LIT otherwise (has x).
                if s and all(ch in _BITS_CHARS for ch in s):
                    yield Token(Tok.BITS_LIT, s, pos)
                elif s and all(ch in _MASK_CHARS for ch in s):
                    yield Token(Tok.MASK_LIT, s, pos)
                else:
                    raise self._error(f"invalid bit pattern literal {s!r}", pos)
                continue
            if c in _DIGITS:
                pos = self._pos()
                if text.startswith("0x", self.i):
                    if self.i + 2 >= self.n or text[self.i + 2] not in _HEX:
                        raise self._error("invalid hex literal", pos)
                    self.i += 2
                    start = self.i
                    while self.i < self.n and text[self.i] in _HEX | {"_"}:
                        self.i += 1
                    num = "0x" + text[start : self.i]
                    self.col += self.i - start + 2
                    yield Token(Tok.INT_LIT, num, pos)
                    continue
                start = self.i
                while self.i < self.n and text[self.i] in _DIGITS:
                    self.i += 1
                is_real = False
                if (
                    self.i + 1 < self.n
                    and text[self.i] == "."
                    and text[self.i + 1] in _DIGITS
                ):
                    is_real = True
                    self.i += 1
                    while self.i < self.n and text[self.i] in _DIGITS:
                        self.i += 1
                num = text[start : self.i]
                self.col += self.i - start
                yield Token(Tok.REAL_LIT if is_real else Tok.INT_LIT, num, pos)
                continue
            if c in _IDENT_START:
                pos = self._pos()
                name = self._read_ident()
                tok = KEYWORDS.get(name) or DIRECTIVES.get(name) or Tok.IDENT
                yield Token(tok, name, pos)
                continue
            matched = False
            for op, tok in OPERATORS:
                if text.startswith(op, self.i):
                    pos = self._pos()
                    self._advance(len(op))
                    yield Token(tok, op, pos)
                    matched = True
                    break
            if matched:
                continue
            raise self._error(f"unexpected character {c!r}")
        yield Token(Tok.EOF, "", self._pos())


class TokenStream:
    """Adds EOL/INDENT/DEDENT layout tokens (port of lexer0.ml)."""

    def __init__(self, text: str):
        self._raw = iter(_RawLexer(text).tokens())
        self._stack: list[int] = [0]
        self._parens = 0
        self._newline = False
        self._next: Optional[Token] = None
        self._eof: Optional[Token] = None
        self._done = False

    def _raw_next(self) -> Token:
        tok = next(self._raw)
        if tok.tok == Tok.EOF:
            self._eof = tok
        return tok

    def _use_token(self) -> Token:
        tok = self._next if self._next is not None else self._raw_next()
        if tok.tok in STARTERS:
            self._parens += 1
        elif self._parens > 0 and tok.tok in ENDERS:
            self._parens -= 1
        self._next = None if tok.tok == Tok.EOF else self._raw_next()
        if tok.tok == Tok.EOF:
            self._done = True
        return tok

    def next_token(self) -> Token:
        if self._done:
            eof = self._eof
            assert eof is not None  # captured when the raw stream ended
            return eof
        if self._parens > 0:
            # Inside parentheses: skip EOL tokens entirely.
            while self._next is not None and self._next.tok == Tok.EOL:
                self._use_token()
            return self._use_token()
        if self._next is not None and self._next.tok == Tok.EOF:
            if len(self._stack) > 1:
                self._stack.pop()
                return Token(Tok.DEDENT, "", self._next.pos)
            return self._use_token()
        if self._next is not None and self._next.tok == Tok.EOL:
            pos = self._next.pos
            while self._next is not None and self._next.tok == Tok.EOL:
                self._newline = True
                self._use_token()
            return Token(Tok.EOL, "\n", pos)
        if self._newline:
            tok = self._next
            prev_col = self._stack[-1]
            new_col = tok.pos[1] - 1
            if new_col > prev_col:
                self._newline = False
                self._stack.append(new_col)
                return Token(Tok.INDENT, "", tok.pos)
            if new_col == prev_col:
                self._newline = False
                return self._use_token()
            self._stack.pop()
            target = self._stack[-1]
            self._newline = new_col != target
            return Token(Tok.DEDENT, "", tok.pos)
        return self._use_token()
