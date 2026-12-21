# interpreter/target/RISC_V/interface.py

from lib.interface import interface_serves

from sim.interpreter.interface import (
    CpuHook,
    GetPC,
    ReadMem,
    SetPC,
    SysCall,
    WriteMem,
)

# Protea ADL bindings
interface_serves("readMem8")(ReadMem)
interface_serves("readMem16")(ReadMem)
interface_serves("readMem32")(ReadMem)
interface_serves("writeMem8")(WriteMem)
interface_serves("writeMem16")(WriteMem)
interface_serves("writeMem32")(WriteMem)
interface_serves("sysCall")(SysCall)
interface_serves("getPC")(GetPC)
interface_serves("setPC")(SetPC)
interface_serves("breakPoint")(CpuHook)
interface_serves("memBarrier")(CpuHook)
interface_serves("instBarrier")(CpuHook)
