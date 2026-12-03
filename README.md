# lira-simgen-lib
LIRA-driven simulator generator framework

## Symbolic execution with Z3

`interpreter.lira_smt` translates a single integer AArch64 instruction into Z3
expressions for the registers, next PC, byte-addressed memory, and synchronous
exceptions. Z3 is available through the `z3` package extra.

This example checks that adding one to the initial value of X1 puts the result
in X0. It assumes a sibling checkout of the
[`aarch64` branch of LIRA](https://github.com/ProteusLab/LIRA/tree/6ece7b041c9552c9d5201e99a1dd10d62438ac8c/archs/aarch64).
From the root of this repository, install its matching SDK and the solver.

```sh
python -m pip install ../LIRA/python '.[z3]'
```

```python
from pathlib import Path

import z3
from lira.arch_ser_yaml import read_arch
from interpreter.lira_smt import SymMachine, operand_terms

arch = read_arch(Path("../LIRA/archs/aarch64/aarch64.yaml"))
ins = next(i for i in arch.instructions if i.name == "ADD_64_addsub_imm")
operands = operand_terms(ins, {"Rd": 0, "Rn": 1, "sh": 0})
machine = SymMachine(arch)
machine.execute(ins, operands)

solver = z3.Solver()
solver.add(machine.operand_constraint(ins, operands))
solver.add(z3.BitVec("imm12", 12) == 1)
solver.add(machine.written()["X0"] != machine.inputs["X1"] + 1)
assert solver.check() == z3.unsat
```

Use a fresh machine for each instruction. Register numbers must be concrete.
Other encoding fields can stay symbolic, as can X0–X30, SP, NZCV, PC, and
initial memory. `in_scope(ins)` screens instructions by register file,
environment hook, and floating-point use. The machine records guarded exceptions
in execution order. Register, memory, and PC results describe paths on which
none of those exceptions fire.
