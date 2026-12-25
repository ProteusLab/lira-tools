#!/usr/bin/env python3

# Loads the LIRA IR and emits the gem5 ISA description

import argparse
import importlib
from pathlib import Path

from lib.driver import Driver
from lib.target import import_target_modules

from sim.gem5.emitter import Gem5Emitter
from sim.gem5.instruction import Gem5Instruction


def main() -> None:
    ap = argparse.ArgumentParser(description="gem5 ISA description generator")
    ap.add_argument("--ir-path", required=True, type=Path, help="Path to LIRA IR")
    ap.add_argument(
        "--out-dir",
        required=True,
        type=Path,
        help="Directory for the generated sources",
    )
    ap.add_argument(
        "--arch-target",
        required=True,
        help="Target architecture name",
    )
    args = ap.parse_args()

    import_target_modules(args.arch_target, "lib", "sim.gem5")
    target = importlib.import_module(f"sim.gem5.target.{args.arch_target}")

    emitter = Gem5Emitter(
        Driver(args.ir_path, Gem5Instruction),
        isa=target.ISA,
    )
    Driver.write_artifacts(args.out_dir, emitter.artifacts())


if __name__ == "__main__":
    main()
