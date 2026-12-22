# sim/gem5/target/RISC_V/regfile.py

from lib.regfile import regfile_serves

from sim.gem5.regfile import RegFile

regfile_serves("XRegs")(RegFile)
