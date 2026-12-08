# lira-simgen-lib/interpreter/target/RISC_V/__init__.py

from cpu_sim.interpreter.target.RISC_V import interface, regfile
from cpp.target.RISC_V import base_ops

MODULES = {
    "interface": interface,
    "regfile": regfile,
    "base_ops": base_ops,
}
