# lib/target/__init__.py

import importlib
from enum import Enum


class ArchTarget(str, Enum):
    RISC_V = "RISC_V"


def import_target_modules(arch_target: str, *packages: str) -> None:
    for package in packages or ("lib",):
        importlib.import_module(f"{package}.target.{arch_target}")
