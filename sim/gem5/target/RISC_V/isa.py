# sim/gem5/target/RISC_V/isa.py
# RISC-V in gem5. The generated sources are placed in src/arch/riscv/lira/,
# next to the isa/ directory of gem5; the paths below are relative to it.

from sim.gem5.isa import Gem5ISADescCtx

ISA = Gem5ISADescCtx(
    namespace="RiscvISA",
    base_class="RiscvStaticInst",
    include_dir="arch/riscv/lira",
    global_includes=["../isa/includes.isa"],
    # The isa_parser needs the operand maps to define any instruction
    ns_includes=["../isa/operands.isa", "../isa/formats/unknown.isa"],
)
