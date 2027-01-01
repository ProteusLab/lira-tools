"""Minimal pretty-printer for the ASL AST."""

from __future__ import annotations

import dataclasses

_SIMPLE = (str, int, float, bool, type(None))


def dump(node, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if isinstance(node, _SIMPLE):
        return [f"{pad}{node!r}"]
    if not dataclasses.is_dataclass(node):
        return [f"{pad}{node!r}"]
    name = type(node).__name__
    lines = [f"{pad}{name}"]
    for f in dataclasses.fields(node):
        if f.name == "pos":
            continue
        v = getattr(node, f.name)
        if isinstance(v, list):
            if not v:
                lines.append(f"{pad}  {f.name}: []")
                continue
            lines.append(f"{pad}  {f.name}:")
            for item in v:
                if dataclasses.is_dataclass(item) or not isinstance(item, _SIMPLE):
                    lines.extend(dump(item, indent + 2))
                else:
                    lines.append(f"{pad}    {item!r}")
        elif dataclasses.is_dataclass(v) or not isinstance(v, _SIMPLE):
            lines.append(f"{pad}  {f.name}:")
            lines.extend(dump(v, indent + 2))
        else:
            lines.append(f"{pad}  {f.name}: {v!r}")
    return lines


def dump_text(node) -> str:
    return "\n".join(dump(node))
