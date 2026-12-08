#!/usr/bin/env python3
# cpu_sim/interpreter/run_tests.py
"""Run the riscv-tests binaries through the interpreter, printing passed/failed."""

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the riscv-tests binaries through the interpreter "
        "and report the pass/fail status of each test."
    )
    parser.add_argument("interpreter", type=Path, help="path to the interpreter binary")
    parser.add_argument(
        "tests_dir", type=Path, help="path to the riscv-tests binaries directory"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="per-test timeout in seconds (default: 120)",
    )
    args = parser.parse_args()

    tests = sorted(args.tests_dir.glob("rv32u*/rv32u*-u-*"))
    if not tests:
        parser.error(f"no test binaries found under {args.tests_dir}")

    passed = 0
    for elf in tests:
        try:
            result = subprocess.run(
                [str(args.interpreter), str(elf), "--propagate-exit"],
                timeout=args.timeout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            ok = result.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        passed += ok
        print(f"{elf.name}: {'passed' if ok else 'failed'}")

    print(f"{passed}/{len(tests)} passed")
    return 0 if passed == len(tests) else 1


if __name__ == "__main__":
    sys.exit(main())
