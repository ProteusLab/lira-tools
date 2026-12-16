# sim/gem5/target/RISC_V/regfile.py

from lib.regfile import regfile_serves

from sim.gem5.regfile import RegFile

regfile_serves("XRegs")(RegFile)

# x1 (ra) and x5 (t0)
LINK_REGISTERS = {1, 5}
