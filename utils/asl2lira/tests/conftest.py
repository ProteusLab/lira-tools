import os
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO / "utils"))

from asl2lira.ast import nodes as A

_DEFAULT_DIR = _REPO / "build" / "_deps" / "mra_tools-src" / "arch"
ASL_DIR = Path(os.environ.get("ASL_ARCH_DIR", str(_DEFAULT_DIR)))


def _read(name):
    path = ASL_DIR / name
    if not path.is_file():
        raise pytest.skip(f"{path} missing (set ASL_ARCH_DIR)")
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def asl_decls():
    from asl2lira.asllib.parser import parse

    decls = parse(_read("arch.asl"), "arch.asl").decls
    decls += parse(_read("arch_instrs.asl"), "arch_instrs.asl").decls
    decls += parse(_read("arch_decode.asl"), "arch_decode.asl").decls
    if (ASL_DIR / "regs.asl").is_file():
        decls += parse(_read("regs.asl"), "regs.asl").decls
    return decls


@pytest.fixture(scope="session")
def has_regs():
    return (ASL_DIR / "regs.asl").is_file()


def build_arch(decls, targets, tmp_path_factory):
    from asl2lira import main as ASL_MAIN
    from lira.arch_ser_yaml import read_arch

    decls = [d for d in decls
             if not isinstance(d, A.Instruction) or d.name in targets]
    if not any(isinstance(d, A.Instruction) for d in decls):
        pytest.skip("no target instructions in ASL dir")
    yaml_path = tmp_path_factory.mktemp("lira") / "arch.yaml"
    ASL_MAIN._generate(decls, str(yaml_path))
    return read_arch(str(yaml_path))
