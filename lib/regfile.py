# lib/regfile.py

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import ClassVar, Dict, Optional

from lira.arch import Arch, RegisterFile, Snippet

from lib.operand import Operand, Variable
from lib.serves import serves

logger = logging.getLogger(__name__)


class IRegFile(ABC):
    def __init__(self, rf: Optional[RegisterFile] = None):
        self.rf: Optional[RegisterFile] = rf

    @property
    def read_port(self) -> str:
        return f"get{self.rf.name}"

    @property
    def write_port(self) -> str:
        return f"set{self.rf.name}"

    @abstractmethod
    def read(self, reg: Register) -> str:
        pass

    @abstractmethod
    def write(self, reg: Register, value: Variable) -> str:
        pass


class Register(Operand):
    def __init__(
        self,
        name: str,
        width: int,
        snippet: Snippet,
        src_pos: Optional[int] = None,
        dst_pos: Optional[int] = None,
        rf: Optional[IRegFile] = None,
    ):
        super().__init__(name, width, snippet)
        self.src_pos: Optional[int] = src_pos
        self.dst_pos: Optional[int] = dst_pos
        self.rf: Optional[IRegFile] = rf

    def read(self) -> str:
        return self.rf.read(self)

    def write(self, value: Variable) -> str:
        return self.rf.write(self, value)


class SysReg(Register):
    def __init__(self, name: str, width: int):
        super().__init__(name, width, None)

    def read(self) -> str:
        return f"// sys_reg.read {self.name}: not modeled"

    def write(self, value: Variable) -> str:
        return f"// sys_reg.write {self.name} {value}: not modeled"


class RegFileRegistry:
    registry: ClassVar[Dict[str, type]] = {}

    def __init__(self):
        self.reg_files: Dict[str, IRegFile] = {}

    def __getitem__(self, name: str) -> IRegFile:
        return self.reg_files[name]

    def __iter__(self):
        return iter(self.reg_files)

    def get(self, name: str, default=None):
        return self.reg_files.get(name, default)

    def values(self):
        return self.reg_files.values()

    @classmethod
    def from_arch(cls, arch: Arch) -> "RegFileRegistry":
        reg = cls()

        for rf in arch.register_files:
            model_cls = cls.registry.get(rf.name)
            if model_cls is None:
                logger.warning(
                    "no register-file model registered for '%s'; skipping", rf.name
                )
                continue
            reg.reg_files[rf.name] = model_cls(rf)

        for name in cls.registry:
            if name not in reg.reg_files:
                logger.warning(
                    "register-file model '%s' is registered but not present in the IR register files",
                    name,
                )
        return reg


regfile_serves = serves(RegFileRegistry.registry)
