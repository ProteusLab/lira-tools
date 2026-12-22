# sim/gem5/flags.py
# gem5 StaticInst flags. Mirrors gem5 (26.0)
#   - src/cpu/StaticInstFlags.py (Flag);

from enum import StrEnum


class Flag(StrEnum):
    IsNop = "IsNop"  # Is a no-op (no effect at all).
    IsInteger = "IsInteger"  # References integer regs.
    IsFloating = "IsFloating"  # References FP regs.
    IsVector = "IsVector"  # References Vector regs.
    IsVectorElem = "IsVectorElem"  # References Vector reg elems.
    IsMatrix = "IsMatrix"  # References Matrix regs.
    IsLoad = "IsLoad"  # Reads from memory (load or prefetch).
    IsStore = "IsStore"  # Writes to memory.
    IsAtomic = "IsAtomic"  # Does atomic RMW to memory.
    IsStoreConditional = "IsStoreConditional"  # Store conditional instruction.
    IsInstPrefetch = "IsInstPrefetch"  # Instruction-cache prefetch.
    IsDataPrefetch = "IsDataPrefetch"  # Data-cache prefetch.
    IsControl = "IsControl"  # Control transfer instruction.
    IsDirectControl = "IsDirectControl"  # PC relative control transfer.
    IsIndirectControl = "IsIndirectControl"  # Register indirect control transfer.
    IsCondControl = "IsCondControl"  # Conditional control transfer.
    IsUncondControl = "IsUncondControl"  # Unconditional control transfer.
    IsCall = "IsCall"  # Subroutine call.
    IsReturn = "IsReturn"  # Subroutine return.
    IsSerializing = "IsSerializing"  # Serializes pipeline: won't execute until all
    # older instructions have committed.
    IsSerializeBefore = "IsSerializeBefore"
    IsSerializeAfter = "IsSerializeAfter"
    IsWriteBarrier = "IsWriteBarrier"  # Is a write barrier
    IsReadBarrier = "IsReadBarrier"  # Is a read barrier
    IsNonSpeculative = "IsNonSpeculative"  # Should not be executed speculatively
    IsQuiesce = "IsQuiesce"  # Is a quiesce instruction
    IsUnverifiable = "IsUnverifiable"  # Can't be verified by a checker
    IsPseudo = "IsPseudo"  # Is a gem5 pseudo-op
    IsSyscall = "IsSyscall"  # Causes a system call to be emulated in syscall
    # emulation mode.
    # Flags for microcode
    IsMacroop = "IsMacroop"  # Is a macroop containing microops
    IsMicroop = "IsMicroop"  # Is a microop
    IsDelayedCommit = "IsDelayedCommit"  # This microop doesn't commit right away
    IsLastMicroop = "IsLastMicroop"  # This microop ends a microop sequence
    IsFirstMicroop = "IsFirstMicroop"  # This microop begins a microop sequence
    IsSquashAfter = "IsSquashAfter"  # Squash all uncommitted state after executed
    # hardware transactional memory
    IsHtmStart = "IsHtmStart"  # Starts a HTM transaction
    IsHtmStop = "IsHtmStop"  # Stops (commits) a HTM transaction
    IsHtmCancel = "IsHtmCancel"  # Explicitely aborts a HTM transaction
    IsInvalid = "IsInvalid"  # An invalid instruction
