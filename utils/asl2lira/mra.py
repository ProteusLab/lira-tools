# utils/asl2lira/mra.py
#
# Read the MRA (mra_tools/arch/*.asl) files: the instruction encodings, the
# decode table, and the shared functions. The MRA dialect is indentation-
# scoped: block if/case statements often omit the trailing `end;` — the
# reader completes them (the _complete_blocks pass) before the ASL parser
# sees the bodies.

import re
from dataclasses import dataclass, field


@dataclass
class Field:
    name: str
    pos: int
    width: int


@dataclass
class Encoding:
    """One __encoding block of arch_instrs.asl."""

    name: str          # the __encoding name
    instr: str         # the enclosing __instruction name
    fields: list[Field]
    opcode: str        # the __opcode pattern
    guard: str         # the __guard expression
    decode: str        # the raw __decode text (the blocks completed)
    execute: str       # the raw __execute text
    postdecode: str    # the raw __postdecode text ('' if absent)


@dataclass
class Variant:
    """One arch_decode.asl leaf row: the variant name + the fixed bits."""

    name: str                 # the // comment (ADD_32_addsub_shift)
    encoding: str             # the __encoding name
    fixed: dict[str, str]     # the field name -> the fixed bit pattern


@dataclass
class RegField:
    """One field of a __register declaration (the name is None for the
    unnamed, reserved fields like the `15:10,` of SPSR)."""

    msb: int
    lsb: int
    name: str | None


@dataclass
class RegisterDecl:
    """One __register declaration of regs.asl.

    Both the scalar (`__register 32 { ... } NZCV;`) and the array
    (`array [0..3] of __register 32 { ... } NAME;`) forms.
    """

    name: str
    size: int
    fields: list[RegField]
    array: tuple[int, int] | None   # the [lo..hi] bounds (None for a scalar)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_block_if(line: str) -> bool:
    """An `if ... then` whose body starts on the following lines."""
    stripped = line.strip()
    return stripped.startswith("if ") and stripped.endswith("then")


def complete_blocks(text: str) -> str:
    """Complete the indentation-scoped if statements with the missing `end;`.

    The MRA files use two if forms: the one-line guards
    (`if shift == '11' then UNDEFINED;` — the `end;` appended to the same line)
    and the block form (the `if cond then` line + the deeper-indented body +
    the `else` at the same indent) — the `end;` inserted at the dedent.
    """
    lines = text.splitlines()
    out: list[str] = []

    def block_body(i: int, base: int) -> int:
        """Emit the body lines deeper than `base`; return the next index."""
        nonlocal out
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                out.append(line)
                i += 1
                continue
            if _indent(line) <= base:
                break
            if _is_block_if(line):
                i = if_block(i)
            elif _is_block_case(line):
                i = case_block(i)
            elif _is_block_for(line):
                i = for_block(i)
            else:
                out.append(line)
                i += 1
        return i

    def if_block(i: int) -> int:
        """An if-line: emit it, its then-body, else-branches, and `end;`."""
        nonlocal out
        line = lines[i]
        base = _indent(line)
        out.append(line)
        i = block_body(i + 1, base)
        while (
            i < len(lines)
            and lines[i].strip()
            and lines[i].strip().startswith(("else", "elsif"))
            and _indent(lines[i]) == base
        ):
            out.append(lines[i])
            i = block_body(i + 1, base)
        out.append(" " * base + "end;")
        return i

    def case_block(i: int) -> int:
        """A case-line: emit it, its when-bodies, and the closing `end;`."""
        nonlocal out
        line = lines[i]
        base = _indent(line)
        out.append(line)
        i = block_body(i + 1, base)
        out.append(" " * base + "end;")
        return i

    def for_block(i: int) -> int:
        """A for-line: emit it, its body, and the closing `end;`."""
        nonlocal out
        line = lines[i]
        base = _indent(line)
        out.append(line)
        i = block_body(i + 1, base)
        out.append(" " * base + "end;")
        return i

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("if ") and " then " in stripped and not _is_block_if(line):
            # The one-line guard: if cond then STMT;  -> add the closing end;
            out.append(line + " end;")
            i += 1
            continue
        if stripped and _is_block_if(line):
            i = if_block(i)
            continue
        if stripped and _is_block_case(line):
            i = case_block(i)
            continue
        if stripped and _is_block_for(line):
            i = for_block(i)
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def _is_block_case(line: str) -> bool:
    """A block case: `case ... of` (the whens follow indented, no `end;`)."""
    stripped = line.strip()
    return stripped.startswith("case ") and stripped.endswith("of")


def _is_block_for(line: str) -> bool:
    """A block for: `for name = start to end` (the body follows indented)."""
    stripped = line.strip()
    return stripped.startswith("for ") and " to " in stripped


def parse_instrs(text: str) -> dict[str, Encoding]:
    """Extract the __encoding blocks of arch_instrs.asl (the A64 set only)."""
    out: dict[str, Encoding] = {}
    instr = None
    enc: Encoding | None = None
    section: str | None = None
    section_lines: list[str] = []
    is_a64 = True

    def flush_section() -> None:
        nonlocal section, section_lines
        if enc is None or section is None:
            return
        body = "\n".join(section_lines).strip()
        if section == "decode":
            enc.decode = complete_blocks(body)
        elif section == "execute":
            enc.execute = complete_blocks(body)
        elif section == "postdecode":
            enc.postdecode = complete_blocks(body)
        section = None
        section_lines = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("__instruction "):
            flush_section()
            instr = stripped[len("__instruction "):]
            enc = None
            section = None
            is_a64 = False
            pending = None
            continue
        if stripped.startswith("__instruction_set "):
            is_a64 = stripped == "__instruction_set A64"
            if pending and is_a64:
                name = pending
                if name not in out:
                    out[name] = Encoding(
                        name, instr or "", [], "", "", "", "", ""
                    )
                enc = out[name]
            pending = None
            continue
        if stripped.startswith("__encoding ") and _indent(line) == 4:
            flush_section()
            pending = stripped[len("__encoding "):]
            enc = None
            section = None
            continue
        if enc is None:
            continue
        m = re.match(r"__field (\w+) (\d+) \+: (\d+)", stripped)
        if m:
            f = Field(m.group(1), int(m.group(2)), int(m.group(3)))
            if not any(
                e.name == f.name and e.pos == f.pos and e.width == f.width
                for e in enc.fields
            ):
                enc.fields.append(f)
            continue
        m = re.match(r"__opcode '([01x ]+)'", stripped)
        if m:
            enc.opcode = m.group(1).replace(" ", "")
            continue
        m = re.match(r"__guard (.*)", stripped)
        if m:
            enc.guard = m.group(1)
            continue
        if stripped in ("__decode", "__execute", "__postdecode"):
            flush_section()
            section = stripped[2:]
            continue
        if section is not None:
            section_lines.append(line)
            continue
    flush_section()
    return out


def parse_table(text: str) -> list[Variant]:
    """Walk the arch_decode.asl decode tree; collect the leaf variant rows."""
    lines = text.splitlines()
    variants: list[Variant] = []
    fields: dict[str, Field] = {}

    def subject_elements(subject: str) -> list[str]:
        inner = subject.strip()
        if inner.startswith("("):
            inner = inner[1:-1]
        return [part.strip() for part in inner.split(",") if part.strip()]

    def element_pos(element: str) -> tuple[str, int, int] | None:
        """Map a case-subject element to (field, pos, width)."""
        m = re.match(r"(\d+) \+: (\d+)", element)
        if m:
            pos, width = int(m.group(1)), int(m.group(2))
            for f in fields.values():
                if f.pos == pos and f.width == width:
                    return (f.name, pos, width)
            return (None, pos, width)
        if element in fields:
            f = fields[element]
            return (f.name, f.pos, f.width)
        return None

    def walk_case(i: int, subject: str, constraints: dict[str, str]) -> int:
        """One `case SUBJECT of`; returns the index past its when-rows."""
        elements = subject_elements(subject)
        i += 1
        row_level = None
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            stripped = line.strip()
            if not stripped.startswith("when "):
                break
            if row_level is None:
                row_level = _indent(line)
            elif _indent(line) != row_level:
                break
            row_indent = _indent(line)
            m = re.match(
                r"when \((.*)\)\s*=>\s*(.*?)(?:\s*//\s*(\w+))?\s*$", stripped
            )
            if not m:
                raise ValueError(f"cannot parse table row: {line.strip()!r}")
            pats = [p.strip().strip("'") for p in m.group(1).split(",")]
            target = m.group(2).strip()
            name = m.group(3)
            merged = dict(constraints)
            for element, pat in zip(elements, pats):
                mapped = element_pos(element)
                if mapped is None:
                    continue
                fname, pos, width = mapped
                if fname and width == len(pat) and all(
                    c in "01" for c in pat
                ):
                    merged[fname] = pat
                elif fname and width == 1 and pat in ("0", "1"):
                    merged[fname] = pat
            if target.startswith("__encoding "):
                enc = target[len("__encoding "):]
                variants.append(Variant(name or enc, enc, merged))
                i += 1
                continue
            if target.startswith("__"):
                i += 1  # __UNALLOCATED / __UNPREDICTABLE
                continue
            # A group: the deeper block (the __field decls + a nested case).
            i += 1
            saved: dict[str, Field | None] = {}
            while i < len(lines):
                line2 = lines[i]
                if not line2.strip():
                    i += 1
                    continue
                if _indent(line2) <= row_indent:
                    break
                stripped = line2.strip()
                mf = re.match(r"__field (\w+) (\d+) \+: (\d+)", stripped)
                if mf:
                    name = mf.group(1)
                    saved.setdefault(name, fields.get(name))
                    fields[name] = Field(
                        name, int(mf.group(2)), int(mf.group(3))
                    )
                    i += 1
                    continue
                if stripped.startswith("case "):
                    subject2 = stripped[len("case "):]
                    subject2 = subject2[: subject2.rindex(" of")]
                    i = walk_case(i, subject2, merged)
                    continue
                i += 1
            for name, old in saved.items():
                if old is None:
                    fields.pop(name, None)
                else:
                    fields[name] = old
        return i

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("__field "):
            m = re.match(r"__field (\w+) (\d+) \+: (\d+)", stripped)
            fields[m.group(1)] = Field(
                m.group(1), int(m.group(2)), int(m.group(3))
            )
            i += 1
            continue
        if stripped.startswith("case "):
            subject = stripped[len("case "):]
            subject = subject[: subject.rindex(" of")]
            i = walk_case(i, subject, {})
            continue
        i += 1
    return variants


def _split_signature(line: str) -> tuple[str, str, str] | None:
    """Split the MRA bare signature `(rets) Name(params)` — the parens balanced."""

    def read_parens(pos: int) -> tuple[str, int] | None:
        depth = 0
        start = pos
        while pos < len(line):
            if line[pos] == "(":
                depth += 1
            elif line[pos] == ")":
                depth -= 1
                if depth == 0:
                    return line[start : pos + 1], pos + 1
            pos += 1
        return None

    pos = 0
    if line.startswith("("):
        rets = read_parens(pos)
        if rets is None:
            return None
        rets_text, pos = rets
        while pos < len(line) and line[pos].isspace():
            pos += 1
        m = re.match(r"(\w+)", line[pos:])
        if m is None:
            return None
        name = m.group(1)
        pos += len(name)
        while pos < len(line) and line[pos].isspace():
            pos += 1
    else:
        # The single-return form without the parentheses:
        # `ShiftType DecodeShift(bits(2) op)`
        m = re.match(r"(\S+)\s+(\w+)\s*", line)
        if m is None:
            return None
        rets_text, name = m.group(1), m.group(2)
        pos = m.end()
    params = read_parens(pos)
    if params is None:
        return None
    text, pos = params
    if line[pos:].strip():
        return None
    return name, rets_text, text


def parse_funcs(text: str) -> dict[str, str]:
    """Extract the shared functions of arch.asl: the name -> the body text.

    The MRA functions are the bare typed signatures
    `(bits(N), bits(4)) AddWithCarry(bits(N) x, ...)` followed by the
    indentation-scoped body; the body ends at the next declaration.
    """
    out: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        sig = None
        if stripped and not stripped.startswith("//") and _indent(lines[i]) == 0:
            sig = _split_signature(stripped)
        if sig is not None:
            name = sig[0]
            body = [lines[i]]
            i += 1
            while i < len(lines):
                line = lines[i]
                if line.strip() and _indent(line) == 0:
                    break
                body.append(line)
                i += 1
            out[name] = complete_blocks("\n".join(body)).strip()
            continue
        i += 1
    return out


_ENUM_RE = re.compile(
    r"enumeration\s+(\w+)\s*\{([^}]*)\};"
)

_CONSTANT_RE = re.compile(
    r"^constant\s+\w+\s+(\w+)\s*=\s*([^;]+);", re.MULTILINE
)


def parse_enums(text: str) -> dict[str, int]:
    """Extract the `enumeration NAME {A, B, ...};` values (the 0-based order)."""
    out: dict[str, int] = {}
    for match in _ENUM_RE.finditer(text):
        members = [name.strip() for name in match.group(2).split(",") if name.strip()]
        for index, member in enumerate(members):
            out[member] = index
    return out


def parse_constants(text: str) -> dict[str, int]:
    """Extract the `constant TYPE NAME = VALUE;` declarations.

    The values are the bit patterns ('11'), the decimal, or the hex integers;
    the symbolic values (the references to the other constants) are skipped.
    """
    out: dict[str, int] = {}
    for match in _CONSTANT_RE.finditer(text):
        name, value = match.group(1), match.group(2).strip()
        if value.startswith("'") and value.endswith("'"):
            out[name] = int(value[1:-1], 2)
        elif value.isdigit():
            out[name] = int(value)
        elif value.startswith("0x"):
            out[name] = int(value, 16)
    return out


_REG_DECL_RE = re.compile(
    r"(?:array\s+\[(\d+)\.\.(\d+)\]\s+of\s+)?"
    r"__register\s+(\d+)\s*\{\s*([^}]*)\}\s*(\w+)\s*;"
)

_REG_FIELD_RE = re.compile(r"(\d+):(\d+)(?:\s+(\w+))?")


def parse_registers(text: str) -> dict[str, RegisterDecl]:
    """Extract the __register declarations of regs.asl: name -> RegisterDecl.

    The declarations are single-line (`__register 32 { 31:31 N, 30:30 Z, ... }
    NZCV;`); the unnamed fields (the reserved bits) keep the None name and are
    skipped by the consumers.
    """
    out: dict[str, RegisterDecl] = {}
    for match in _REG_DECL_RE.finditer(text):
        lo, hi, size, fields_text, name = match.groups()
        fields: list[RegField] = []
        for part in fields_text.split(","):
            fm = _REG_FIELD_RE.match(part.strip())
            if fm is None:
                continue
            msb, lsb, fname = fm.group(1), fm.group(2), fm.group(3)
            fields.append(RegField(int(msb), int(lsb), fname))
        out[name] = RegisterDecl(
            name,
            int(size),
            fields,
            (int(lo), int(hi)) if lo is not None else None,
        )
    return out
