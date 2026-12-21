from lira.arch import (EnvironmentFunction, Register, RegisterFile, Shape,
                       SystemRegister, SystemRegisterField)

from lib.attributes import PC_ATTR

VL = "VL"
VL_MULT = f"{VL}_div_128"  # VL / 128 (VL = 128 * VL_div_128)
MAX_VL = 2048  #: architectural maximum vector length (bits) for SVE

R_RF = RegisterFile(
    name="_R",
    attributes=[],
    reg_size=Shape(lanes_base=64),
    regs=[Register(name=f"_R{i}", width=Shape(lanes_base=64))
          for i in range(31)],
)

Z_RF = RegisterFile(
    name="_Z",
    attributes=[],
    reg_size=Shape(lanes_base=128, lanes_mult=VL_MULT),
    regs=[Register(name=f"_Z{i}", width=Shape(lanes_base=128,
                                              lanes_mult=VL_MULT))
          for i in range(32)],
)

#: SVE predicate register file: VL/8 bits = 16 * VL_div_128 bits.
P_RF = RegisterFile(
    name="_P",
    attributes=[],
    reg_size=Shape(lanes_base=16, lanes_mult=VL_MULT),
    regs=[Register(name=f"_P{i}", width=Shape(lanes_base=16,
                                              lanes_mult=VL_MULT))
          for i in range(16)],
)

#: Banked stack pointers (SP_EL0..SP_EL3).
SP_RF = RegisterFile(
    name="SP",
    attributes=[],
    reg_size=Shape(lanes_base=64),
    regs=[Register(name=f"SP_EL{i}", width=Shape(lanes_base=64))
          for i in range(4)],
)

REGISTER_FILES = [R_RF, SP_RF, Z_RF, P_RF]

RF_BY_NAME = {rf.name: rf for rf in REGISTER_FILES}

SP_BANKED = {reg.name: i for i, reg in enumerate(SP_RF.regs)}

VECTOR_ACCESSOR_RF = {"Z": Z_RF, "V": Z_RF, "P": P_RF}

# --- PSTATE and system registers ----------------------------------------------
#
def pack_fields(name: str, fields: list) -> SystemRegister:
    """Build a SystemRegister from ``(field_name, width)`` pairs."""
    sys_fields = []
    lsb = 0
    for fname, width in fields:
        sys_fields.append(SystemRegisterField(name=fname, attributes=[],
                                               lsb=lsb, msb=lsb + width - 1))
        lsb += width
    return SystemRegister(name=name, attributes=[], size=lsb,
                          fields=sys_fields)

# --- PC ----------------------------------------------------------------------

PC_REG = Register(
    name="_PC",
    width=Shape(lanes_base=64),
    attributes=[PC_ATTR],
)

# --- environment functions ---------------------------------------------------
#
# * ``impdef``/``implementation`` functions and accessors are
#   implementation-dependent by definition -> env functions.
#
# PhysMem data path: hardcoded to 128 bits, the widest type the C++
# backend supports. TODO(wide ints): decide how to handle wider accesses.

CONTRACT_ENVS: dict[str, EnvironmentFunction] = {
    name: EnvironmentFunction(name=name, attributes=[], inputs=ins, outputs=outs)
    for name, (ins, outs) in {
        "PhysMemRead": ([64, 32, 32], [128]),
        "PhysMemWrite": ([64, 32, 32, 128], []),
        "IsFeatureImplemented": ([32], [1]),
    }.items()
}
