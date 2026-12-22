# Shared state and helpers for the native Protea IR (PIR) -> LIRA IR converter

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from lira.arch import EnvironmentFunction, RegisterFile, SnippetKind
from lira.ir_builder import ArchBuilder, SeqBuilder
from lira.ir_ser_txt import serialize_statement_seq


def width_of(ir_type):
    match = re.match(r"[busr](\d+)$", ir_type)
    return int(match.group(1)) if match else 32


def is_signed(ir_type):
    return ir_type.startswith("s")


def is_unsigned(ir_type):
    return ir_type.startswith("u")


@dataclass
class Context:
    builder: ArchBuilder
    reg_files: Dict[str, RegisterFile]  # register-file name -> register file
    pc_regs: Set[str]  # register names marked with the PC attribute
    envs: List[EnvironmentFunction]
    get_pc: EnvironmentFunction
    set_pc: EnvironmentFunction
    used: Dict[str, object] = field(default_factory=dict)  # op name -> instance
    counters: Dict[SnippetKind, int] = field(
        default_factory=lambda: dict((kind, 0) for kind in SnippetKind)
    )
    snippet_cache: Dict[str, str] = field(default_factory=dict)  # body -> name

    def __post_init__(self):
        # Statement kinds that lower to environment calls: every registered
        # env function. The set also contains the synthesized getPC/setPC,
        # which never occur as PIR statement kinds, so the superset is harmless.
        self.interface_names: Set[str] = {env.name for env in self.envs}

    def find_env(self, name, inputs, outputs):
        for env in self.envs:
            if (
                env.name == name
                and list(env.inputs) == inputs
                and list(env.outputs) == outputs
            ):
                return env

        raise ValueError(
            f"no environment function '{name}' with inputs {inputs} and outputs {outputs}"
        )

    def add_snippet(self, snippet, kind: SnippetKind) -> str:
        key = serialize_statement_seq(snippet.seq)
        cached = self.snippet_cache.get(key)
        if cached is not None:
            return cached

        number = self.counters[kind]
        self.counters[kind] = number + 1
        snippet.name = f"{kind.value}_{number}"
        self.builder.add_snippet(snippet)
        self.snippet_cache[key] = snippet.name
        return snippet.name


@dataclass
class Scope:
    ctx: Context
    seq: SeqBuilder
    vars: Dict[str, object] = field(default_factory=dict)
    operand_names: tuple[str, ...] = ()
    fields: Dict[str, object] = field(default_factory=dict)
    raw: Optional[object] = None  # decode input value
