# sim/gem5/flags.py
# gem5 StaticInst flags and op classes. Mirrors gem5 (26.0)
#   - src/cpu/StaticInstFlags.py (Flag);
#   - OpClass enum of src/cpu/FuncUnit.py (OpClass)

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


class OpClass(StrEnum):
    No_OpClass = "No_OpClass"
    IntAlu = "IntAluOp"
    IntMult = "IntMultOp"
    IntDiv = "IntDivOp"
    FloatAdd = "FloatAddOp"
    FloatCmp = "FloatCmpOp"
    FloatCvt = "FloatCvtOp"
    FloatMult = "FloatMultOp"
    FloatMultAcc = "FloatMultAccOp"
    FloatDiv = "FloatDivOp"
    FloatMisc = "FloatMiscOp"
    FloatSqrt = "FloatSqrtOp"
    SimdAdd = "SimdAddOp"
    SimdAddAcc = "SimdAddAccOp"
    SimdAlu = "SimdAluOp"
    SimdCmp = "SimdCmpOp"
    SimdCvt = "SimdCvtOp"
    SimdMisc = "SimdMiscOp"
    SimdMult = "SimdMultOp"
    SimdMultAcc = "SimdMultAccOp"
    SimdMatMultAcc = "SimdMatMultAccOp"
    SimdShift = "SimdShiftOp"
    SimdShiftAcc = "SimdShiftAccOp"
    SimdDiv = "SimdDivOp"
    SimdSqrt = "SimdSqrtOp"
    SimdFloatAdd = "SimdFloatAddOp"
    SimdFloatAlu = "SimdFloatAluOp"
    SimdFloatCmp = "SimdFloatCmpOp"
    SimdFloatCvt = "SimdFloatCvtOp"
    SimdFloatDiv = "SimdFloatDivOp"
    SimdFloatMisc = "SimdFloatMiscOp"
    SimdFloatMult = "SimdFloatMultOp"
    SimdFloatMultAcc = "SimdFloatMultAccOp"
    SimdFloatMatMultAcc = "SimdFloatMatMultAccOp"
    SimdFloatSqrt = "SimdFloatSqrtOp"
    SimdReduceAdd = "SimdReduceAddOp"
    SimdReduceAlu = "SimdReduceAluOp"
    SimdReduceCmp = "SimdReduceCmpOp"
    SimdFloatReduceAdd = "SimdFloatReduceAddOp"
    SimdFloatReduceCmp = "SimdFloatReduceCmpOp"
    SimdAes = "SimdAesOp"
    SimdAesMix = "SimdAesMixOp"
    SimdSha1Hash = "SimdSha1HashOp"
    SimdSha1Hash2 = "SimdSha1Hash2Op"
    SimdSha256Hash = "SimdSha256HashOp"
    SimdSha256Hash2 = "SimdSha256Hash2Op"
    SimdShaSigma2 = "SimdShaSigma2Op"
    SimdShaSigma3 = "SimdShaSigma3Op"
    SimdSha512Hash = "SimdSha512HashOp"
    SimdSha3 = "SimdSha3Op"
    SimdSm3 = "SimdSm3Op"
    SimdSm4e = "SimdSm4eOp"
    SimdCrc = "SimdCrcOp"
    SimdPredAlu = "SimdPredAluOp"
    SimdDotProd = "SimdDotProdOp"
    Matrix = "MatrixOp"
    MatrixMov = "MatrixMovOp"
    MatrixOP = "MatrixOPOp"
    MemRead = "MemReadOp"
    MemWrite = "MemWriteOp"
    FloatMemRead = "FloatMemReadOp"
    FloatMemWrite = "FloatMemWriteOp"
    InstPrefetch = "InstPrefetchOp"
    SimdUnitStrideLoad = "SimdUnitStrideLoadOp"
    SimdUnitStrideStore = "SimdUnitStrideStoreOp"
    SimdUnitStrideMaskLoad = "SimdUnitStrideMaskLoadOp"
    SimdUnitStrideMaskStore = "SimdUnitStrideMaskStoreOp"
    SimdStridedLoad = "SimdStridedLoadOp"
    SimdStridedStore = "SimdStridedStoreOp"
    SimdIndexedLoad = "SimdIndexedLoadOp"
    SimdIndexedStore = "SimdIndexedStoreOp"
    SimdWholeRegisterLoad = "SimdWholeRegisterLoadOp"
    SimdWholeRegisterStore = "SimdWholeRegisterStoreOp"
    SimdUnitStrideFaultOnlyFirstLoad = "SimdUnitStrideFaultOnlyFirstLoadOp"
    SimdUnitStrideSegmentedLoad = "SimdUnitStrideSegmentedLoadOp"
    SimdUnitStrideSegmentedStore = "SimdUnitStrideSegmentedStoreOp"
    SimdUnitStrideSegmentedFaultOnlyFirstLoad = (
        "SimdUnitStrideSegmentedFaultOnlyFirstLoadOp"
    )
    SimdStrideSegmentedLoad = "SimdStrideSegmentedLoadOp"
    SimdStrideSegmentedStore = "SimdStrideSegmentedStoreOp"
    SimdExt = "SimdExtOp"
    SimdFloatExt = "SimdFloatExtOp"
    SimdConfig = "SimdConfigOp"
    SimdBf16Add = "SimdBf16AddOp"
    SimdBf16Cmp = "SimdBf16CmpOp"
    SimdBf16Cvt = "SimdBf16CvtOp"
    SimdBf16DotProd = "SimdBf16DotProdOp"
    SimdBf16MatMultAcc = "SimdBf16MatMultAccOp"
    SimdBf16Mult = "SimdBf16MultOp"
    SimdBf16MultAcc = "SimdBf16MultAccOp"
    Bf16Cvt = "Bf16CvtOp"
    System = "SystemOp"
