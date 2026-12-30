# cpp/func.py

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from lira.arch import Snippet
from lira.arch_utils import ArchIndex
from lira.ir import Statement
from lira.ir_std import StmtInput, StmtOutput

from lib.builders import CodeBuilder
from lib.interface import InterfacesRegistry
from lib.nodes import Output, render_nodes
from lib.operand import Variable
from lib.regfile import RegFileRegistry

import cpp.nodes

from cpp.context import BaseContext
from cpp.types import OperandType


@dataclass
class Func:
    name: str
    outputs: List[Variable]
    params: List[Variable]
    body: str
    ctx: Optional[BaseContext] = None

    @staticmethod
    def _arg_params(widths: List[int]) -> List[Variable]:
        return [Variable(f"arg{i}", w) for i, w in enumerate(widths)]

    @classmethod
    def from_op(cls, op) -> "Func":
        body_fn = getattr(type(op), "_cpp_body", None)
        if body_fn is None:
            raise ValueError(f"No C++ body defined for operation {op.name}")
        name = op.semantic_func or op.name

        return cls(
            name=name,
            outputs=[Variable(f"_out{i}", w) for i, w in enumerate(op.outputs)],
            params=cls._arg_params(op.inputs),
            body=body_fn(op),
        )

    @classmethod
    def from_env(cls, env) -> "Func":
        outputs = [Variable(f"_out{i}", w) for i, w in enumerate(env.outputs)]
        return cls(
            name=env.name,
            outputs=outputs,
            params=cls._arg_params(env.inputs),
            body="",
        )

    @classmethod
    def _inputs(cls, snippet: Snippet) -> List[Statement]:
        return [stmt for stmt in snippet.seq.stmts if stmt.kind == StmtInput.kind]

    @classmethod
    def _params(cls, snippet: Snippet) -> List[Variable]:
        inputs = cls._inputs(snippet)

        widths = [stmt.outputs_types[0] for stmt in inputs]
        return cls._arg_params(widths)

    @classmethod
    def _build_snippet(
        cls,
        snippet: Snippet,
        index: ArchIndex,
        params: List[Variable],
        ctx: Optional[BaseContext] = None,
        interfaces: Optional[InterfacesRegistry] = None,
        reg_files: Optional[RegFileRegistry] = None,
        name: Optional[str] = None,
    ) -> "Func":
        builder = CodeBuilder(
            index, inputs=params, interfaces=interfaces, reg_files=reg_files
        )
        fname = name or snippet.name
        nodes, output_vals = builder.build(snippet.seq)
        body = render_nodes(
            [node for node in nodes if not isinstance(node, Output)], ctx=ctx
        )

        if output_vals:
            names = ", ".join(v.name for v in output_vals)
            ret_stmt = (
                f"return {names};" if len(output_vals) == 1 else f"return {{{names}}};"
            )
            body = "\n".join(p for p in (body, ret_stmt) if p)

        return cls(
            name=fname,
            outputs=output_vals,
            params=params,
            body=body,
            ctx=ctx,
        )

    @classmethod
    def from_snippet(
        cls,
        snippet: Snippet,
        index: ArchIndex,
        params: Optional[List[Variable]] = None,
        ctx: Optional[BaseContext] = None,
        interfaces: Optional[InterfacesRegistry] = None,
        reg_files: Optional[RegFileRegistry] = None,
        name: Optional[str] = None,
    ) -> "Func":
        if params is None:
            params = cls._params(snippet)
        return cls._build_snippet(
            snippet,
            index,
            params,
            ctx,
            interfaces,
            reg_files,
            name=name,
        )

    def __call__(self, *args: object) -> str:
        return f"{self.name}({', '.join(str(arg) for arg in args)})"

    @property
    def ret_ty(self) -> str:
        if not self.outputs:
            return OperandType.VOID
        if len(self.outputs) == 1:
            return OperandType.gen(self.outputs[0].width)
        return OperandType.tuple_type([v.width for v in self.outputs])

    @property
    def param_list(self) -> str:
        return ", ".join(f"{OperandType.gen(p.width)} {p.name}" for p in self.params)

    @property
    def signature(self) -> str:
        parts = [self.ctx.param] if self.ctx is not None else []
        parts.append(self.param_list)
        return ", ".join(p for p in parts if p)

    @property
    def declaration(self) -> str:
        return f"{self.ret_ty} {self.name}({self.signature});"

    @property
    def definition(self) -> str:
        return f"""
{self.ret_ty} {self.name}({self.signature})
{{
{self.body}
}}
"""


def snippet_func(
    index: ArchIndex,
    snippet_name: str,
    ctx: Optional[BaseContext] = None,
    interfaces: Optional[InterfacesRegistry] = None,
    reg_files: Optional[RegFileRegistry] = None,
    name: Optional[str] = None,
) -> Func:
    return Func.from_snippet(
        snippet=index.snippet[snippet_name],
        index=index,
        ctx=ctx,
        interfaces=interfaces,
        reg_files=reg_files,
        name=name,
    )


def snippet_funcs(
    index: ArchIndex,
    names: Iterable[str],
    ctx: Optional[BaseContext] = None,
    interfaces: Optional[InterfacesRegistry] = None,
    reg_files: Optional[RegFileRegistry] = None,
) -> Dict[str, Func]:
    return {
        name: snippet_func(
            index, name, ctx=ctx, interfaces=interfaces, reg_files=reg_files
        )
        for name in sorted(dict.fromkeys(names))
    }
