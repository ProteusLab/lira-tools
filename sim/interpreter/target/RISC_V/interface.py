# interpreter/target/RISC_V/interface.py

from lib.interface import interface_serves

from sim.interpreter.interface import GetPC, Nop, ReadMem, SetPC, SysCall, WriteMem

# Bindings of the IR environment functions
interface_serves("readMem8")(ReadMem)
interface_serves("readMem16")(ReadMem)
interface_serves("readMem32")(ReadMem)
interface_serves("writeMem8")(WriteMem)
interface_serves("writeMem16")(WriteMem)
interface_serves("writeMem32")(WriteMem)
interface_serves("sysCall")(SysCall)
interface_serves("breakPoint")(Nop)
interface_serves("memBarrier")(Nop)
interface_serves("instBarrier")(Nop)
interface_serves("getPC")(GetPC)
interface_serves("setPC")(SetPC)
