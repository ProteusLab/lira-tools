#!/usr/bin/env python3

# Loads the LIRA IR and emits the gem5 ISA description

import argparse
from pathlib import Path

from lib.driver import Driver
from lib.target import ArchTarget, import_target_modules

from sim.gem5.emitter import GEM5_ARCHS, Gem5Emitter
from sim.gem5.instruction import Gem5Instruction


def main() -> None:
    ap = argparse.ArgumentParser(description="gem5 ISA description generator")
    ap.add_argument("--ir-path", required=True, type=Path, help="Path to LIRA IR")
    ap.add_argument(
        "--gem5-path",
        required=True,
        type=Path,
        help="Path to gem5, the generated sources are placed in its source tree",
    )
    ap.add_argument(
        "--arch-target",
        required=True,
        choices=[target.value for target in ArchTarget],
        help="Target architecture",
    )
    args = ap.parse_args()

    arch_target = ArchTarget(args.arch_target)

    arch_dir = args.gem5_path / "src" / "arch" / GEM5_ARCHS[arch_target]
    if not arch_dir.is_dir():
        ap.error(f"--gem5-path: {arch_dir} does not exist")

    import_target_modules(args.arch_target, "lib", "sim.gem5")

    emitter = Gem5Emitter(Driver(args.ir_path, Gem5Instruction), arch_target)
    Driver.write_artifacts(arch_dir / "lira", emitter.artifacts())


if __name__ == "__main__":
    main()
