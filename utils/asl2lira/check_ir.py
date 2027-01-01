#!/usr/bin/env python3

import argparse
from pathlib import Path

from lira.arch_ser_yaml import read_arch


def main() -> None:
    ap = argparse.ArgumentParser(description="Verify the generated ASL LIRA IR")
    ap.add_argument("--ir-path", required=True, type=Path, help="Path to LIRA IR")
    args = ap.parse_args()

    arch = read_arch(args.ir_path)
    assert len(arch.instructions) == 162
    assert len(arch.snippets) == 415
    assert len(arch.operations) == 235
    assert len(arch.environment_functions) == 29
    print(
        f"IR OK: {len(arch.instructions)} instructions, "
        f"{len(arch.snippets)} snippets, {len(arch.operations)} ops, "
        f"{len(arch.environment_functions)} envs"
    )


if __name__ == "__main__":
    main()
