# lib/driver.py

from pathlib import Path
from typing import Dict, List, Type

from lira.arch_ser_yaml import read_arch
from lira.arch_utils import build_arch_index

from lib.builders import CodeBuilder
from lib.instruction import Instruction
from lib.interface import InterfacesRegistry
from lib.regfile import RegFileRegistry


class Driver:
    def __init__(self, ir_path: Path, inst_class: Type[Instruction] = Instruction):
        """inst_class: class of the instructions, a generator may use its
        subclass of Instruction"""
        self.arch = read_arch(ir_path)
        self.index = build_arch_index(self.arch)

        self.reg_files = RegFileRegistry.from_arch(self.arch)
        self.interfaces = InterfacesRegistry.from_arch(self.arch)

        self.insts = self.process_instrs(self.arch.instructions, inst_class)

    def process_instrs(
        self, insns, inst_class: Type[Instruction] = Instruction
    ) -> List[Instruction]:
        insts = list()

        for insn in insns:
            sem = CodeBuilder(
                self.index,
                insn=insn,
                interfaces=self.interfaces,
                reg_files=self.reg_files,
            )
            try:
                snippet = self.index.snippet[insn.semantic]
            except KeyError:
                raise ValueError(
                    f"{insn.name}: semantic snippet '{insn.semantic}' "
                    "not found in the architecture"
                ) from None
            body = sem.build(snippet.seq)
            insts.append(inst_class(body, sem.inputs, insn))
        return insts

    @staticmethod
    def write_artifacts(out_dir: Path, artifacts: Dict[Path, str]) -> None:
        for path, content in artifacts.items():
            out_path = out_dir / path
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("w") as out:
                print(content, file=out, end="")
