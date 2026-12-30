import pytest

from lira.arch_ser_yaml import write_arch
from lira.ir import Shape
from lira.ir_ser_txt import serialize_statement_seq
from lira.ir_std import (
    StmtInput,
    StmtKind,
    StmtOp,
    StmtOutput,
    StmtRead,
    StmtSnippet,
    StmtWrite,
)

from conftest import build_arch

TARGETS = [
    "A64_dpimm_addsub_imm_ADD_32_addsub_imm",
    "A64_dpreg_addsub_shift_ADD_32_addsub_shift",
    "A64_dpreg_addsub_carry_ADC_32_addsub_carry",
    "A64_dpreg_dp_3src_MADD_32A_dp_3src",
    "A64_dpimm_pcreladdr_ADR_only_pcreladdr",
    "A64_control_condbranch_BC_only_condbranch",
    "A64_control_exception_SVC_EX_exception",
    "A64_simd_dp_asisdsame_ADD_asisdsame_only",
    "A64_simd_dp_asisdsame_SSHL_asisdsame_only",
    "A64_simd_dp_asimdsame_MUL_asimdsame_only",
    "A64_simd_dp_asisdshf_SSHR_asisdshf_R",
    "A64_simd_dp_asimdins_DUP_asimdins_DR_r",
    "A64_simd_dp_asisdone_DUP_asisdone_only",
    "A64_simd_dp_asimdsame_AND_asimdsame_only",
    "A64_simd_dp_asimdsame_EOR_asimdsame_only",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_0_add_z_p_zz_",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_2_mul_z_p_zz_",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_log_eor_z_p_zz_",
    "A64_sve_sve_int_pred_shift_sve_int_bin_pred_shift_0_lsl_z_p_zi_",
    "A64_sve_sve_int_pred_red_sve_int_movprfx_pred_movprfx_z_p_z_",
    "A64_ldst_ldst_immpost_LDR_32_ldst_immpost",
    "A64_ldst_ldst_immpost_STR_32_ldst_immpost",
    "A64_ldst_ldstpair_post_LDP_32_ldstpair_post",
    "A64_ldst_ldstpair_post_STP_32_ldstpair_post",
]

# NOTE: Instruction variant names
REPRESENTATIVE = [
    "A64_dpimm_addsub_imm_ADD_32_addsub_imm_w32_op0",
    "A64_dpimm_addsub_imm_ADD_32_addsub_imm_w64_op0",
    "A64_dpreg_addsub_shift_ADD_32_addsub_shift_w64_op0",
    "A64_dpreg_addsub_carry_ADC_32_addsub_carry_w64_op0",
    "A64_dpreg_dp_3src_MADD_32A_dp_3src_w64_o00",
    "A64_dpimm_pcreladdr_ADR_only_pcreladdr_op0",
    "A64_control_condbranch_BC_only_condbranch_o01",
    "A64_control_exception_SVC_EX_exception_opc0",
    "A64_simd_dp_asimdsame_ADD_asimdsame_only_e8_w128_U0",
    "A64_simd_dp_asisdsame_ADD_asisdsame_only_e64_w64_U0",
    "A64_simd_dp_asimdsame_SSHL_asimdsame_only_e16_w128_U0",
    "A64_simd_dp_asimdsame_MUL_asimdsame_only_e32_w64_U0",
    "A64_simd_dp_asimdshf_SSHR_asimdshf_R_e16_w64_U0",
    "A64_simd_dp_asimdins_DUP_asimdins_DR_r_e32_w128_op0",
    "A64_simd_dp_asisdone_DUP_asisdone_only_e16_w16_op0",
    "A64_simd_dp_asimdsame_AND_asimdsame_only_w128_U0",
    "A64_simd_dp_asimdsame_EOR_asimdsame_only_w64_U1",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_0_add_z_p_zz__e8_opc0",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_2_mul_z_p_zz__e64_U0",
    "A64_sve_sve_int_pred_bin_sve_int_bin_pred_log_eor_z_p_zz__e32_opc1",
    "A64_sve_sve_int_pred_shift_sve_int_bin_pred_shift_0_lsl_z_p_zi__e16_L1_U1_opc0",
    "A64_sve_sve_int_pred_red_sve_int_movprfx_pred_movprfx_z_p_z__e64_opc0",
    "A64_ldst_ldst_pos_LDR_32_ldst_pos_w32_opc1",
    "A64_ldst_ldst_immpre_STR_32_ldst_immpre_w64_opc0",
    "A64_ldst_ldstpair_off_LDP_32_ldstpair_off_w64_L1_opc2",
    "A64_ldst_ldstpair_off_STP_32_ldstpair_off_w32_L0_opc0",
]

# NOTE: Expected env functions
ENV_NAMES = {
    "PC64",
    "BranchTo_64",
    "BranchNotTaken",
    "AArch64_CallSupervisor",
    "AArch64_AdvSIMDFPAccessTrap",
    "PhysMemRead",
    "PhysMemWrite",
    "CheckSMEEnabled",
    "CheckSPAlignment",
    "SMEAccessTrap",
    "IsFeatureImplemented",
    "CreateAccDescGPR",
    "AddressAdd",
    "BigEndian",
    "ELStateUsingAArch32K",
    "ImplementedSMEVectorLength",
    "ImplementedSVEVectorLength",
    "EL3SDDUndefPriority",
    "BranchTargetCheck",
    "SVEAccessTrap",
}

# NOTE: Helper snippets derived from arch.asl
HELPER_SNIPPETS = {
    "AddWithCarry_32",
    "AddWithCarry_64",
    "ShiftReg_32_w32x32x32",
    "ShiftReg_64_w32x32x32",
    "DecodeShift",
    "ConditionHolds",
}

DERIVED_SNIPPETS = {
    "CurrentVL",
    "CurrentNSVL",
    "CurrentSVL",
    "CheckSVEEnabled",
    "AArch64_CheckFPAdvSIMDEnabled",
    "Halted",
}


@pytest.fixture(scope="module")
def arch(asl_decls, tmp_path_factory):
    return build_arch(asl_decls, TARGETS, tmp_path_factory)


def _snippet(arch, name):
    for s in arch.snippets:
        if s.name == name:
            return s
    return None


def _width_of(seq, value_name):
    """Width of a produced value, from its producing statement."""
    for stmt in seq:
        if value_name in stmt.outputs:
            return stmt.outputs_types[stmt.outputs.index(value_name)]
    raise AssertionError(f"no producer for {value_name}")


def test_instruction_count(arch):
    names = {i.name for i in arch.instructions}
    assert len(names) == 109
    for n in REPRESENTATIVE:
        assert n in names


def test_register_files(arch):
    rfs = {rf.name: rf for rf in arch.register_files}
    assert set(rfs) == {"_R", "SP", "_Z", "_P"}

    # _R: 31 physical GPRs
    assert rfs["_R"].reg_size.lanes_base == 64
    assert len(rfs["_R"].regs) == 31

    # SP_EL0..SP_EL3 (banked stack pointers)
    assert rfs["SP"].reg_size.lanes_base == 64
    assert len(rfs["SP"].regs) == 4
    assert rfs["_Z"].reg_size == Shape(128, "VL_div_128")
    assert len(rfs["_Z"].regs) == 32
    assert rfs["_P"].reg_size == Shape(16, "VL_div_128")
    assert len(rfs["_P"].regs) == 16
    assert arch.pc.width == Shape(64)


def test_env_functions(arch):
    names = {e.name for e in arch.environment_functions}
    assert ENV_NAMES <= names


def test_pstate_system_register(arch):
    # PSTATE is a LIRA SystemRegister
    sr = {s.name: s for s in arch.system_registers}.get("PSTATE")
    assert sr is not None
    fields = {f.name: f for f in sr.fields}
    for name in ("N", "Z", "C", "V"):
        f = fields[name]
        assert f.msb - f.lsb + 1 == 1
    assert fields["EL"].msb - fields["EL"].lsb + 1 == 2
    assert fields["IT"].msb - fields["IT"].lsb + 1 == 8
    assert fields["M"].msb - fields["M"].lsb + 1 == 5
    # ADC reads PSTATE.C through sys_reg.read
    adc = _snippet(
        arch, "A64_dpreg_addsub_carry_ADC_32_addsub_carry_w64_op0" "_semantic"
    )
    assert any(
        s.kind == StmtKind.SYS_REG_READ and s.specifier == "PSTATE.C" for s in adc.seq
    )
    # LDR reads PSTATE.EL through sys_reg.read
    ldr = _snippet(arch, "A64_ldst_ldst_pos_LDR_32_ldst_pos_w64_opc1_semantic")
    assert any(
        s.kind == StmtKind.SYS_REG_READ and s.specifier == "PSTATE.EL" for s in ldr.seq
    )


def test_sysregs_regs_asl(arch, has_regs):
    # System registers from regs.asl (__register declarations generated
    # from the SysReg XML pack) are registered as SystemRegisters.
    if not has_regs:
        pytest.skip("regs.asl not present in ASL dir")
    srs = {s.name: s for s in arch.system_registers}
    for name in ("NZCV", "ELR_EL1", "SPSR_EL1"):
        assert name in srs
    spsr = srs["SPSR_EL1"]
    fields = {f.name: f for f in spsr.fields}
    for name in ("N", "Z", "C", "V"):
        f = fields[name]
        assert f.msb - f.lsb + 1 == 1


def test_helper_snippets_wellformed(arch):
    snip_names = {s.name for s in arch.snippets}
    assert HELPER_SNIPPETS <= snip_names

    awc = _snippet(arch, "AddWithCarry_64")
    seq = awc.seq
    ins = [s for s in seq if s.kind == StmtInput.kind]
    assert [s.outputs_types[0] for s in ins] == [64, 64, 1]
    outs = [s for s in seq if s.kind == StmtOutput.kind]
    assert len(outs) == 2
    assert [_width_of(seq, s.inputs[0]) for s in outs] == [64, 4]

    sr = _snippet(arch, "ShiftReg_64_w32x32x32")
    seq = sr.seq
    ins = [s for s in seq if s.kind == StmtInput.kind]
    assert [s.outputs_types[0] for s in ins] == [32, 32, 32]
    outs = [s for s in seq if s.kind == StmtOutput.kind]
    assert [_width_of(seq, s.inputs[0]) for s in outs] == [64]

    ds = _snippet(arch, "DecodeShift")
    seq = ds.seq
    ins = [s for s in seq if s.kind == StmtInput.kind]
    assert [s.outputs_types[0] for s in ins] == [2]
    outs = [s for s in seq if s.kind == StmtOutput.kind]
    assert [_width_of(seq, s.inputs[0]) for s in outs] == [32]


def test_alias_calls(arch):
    def aliases(name):
        s = _snippet(arch, name)
        return [
            (st.specifier, st.outputs_types)
            for st in s.seq
            if st.kind == StmtSnippet.kind
        ]

    # ADD imm: SP{}/X{} accessor aliases + AddWithCarry{datasize} +
    # SP{}/X{} setter aliases (the result write)
    assert aliases("A64_dpimm_addsub_imm_ADD_32_addsub_imm_w64_op0_semantic") == [
        ("SP_64", [64]),
        ("X_64", [64]),
        ("AddWithCarry_64", [64, 4]),
        ("SP_set_64", []),
        ("X_set_64", []),
    ]
    # ADD shifted: X{} read + ShiftReg + AddWithCarry + X{} setter
    assert aliases("A64_dpreg_addsub_shift_ADD_32_addsub_shift_w64_op0_semantic") == [
        ("X_64", [64]),
        ("ShiftReg_64_w32x32x32", [64]),
        ("AddWithCarry_64", [64, 4]),
        ("X_set_64", []),
    ]
    # ADC: AddWithCarry with PSTATE.C as carry input
    assert aliases("A64_dpreg_addsub_carry_ADC_32_addsub_carry_w64_op0_semantic") == [
        ("X_64", [64]),
        ("X_64", [64]),
        ("AddWithCarry_64", [64, 4]),
        ("X_set_64", []),
    ]
    # ShiftReg alias appears in the decode snippet (shift_type operand);
    # EndOfDecode is now a snippet (its Undefined() body is a no-op)
    assert aliases("A64_dpreg_addsub_shift_ADD_32_addsub_shift_w64_op0_decode") == [
        ("EndOfDecode", []),
        ("EndOfDecode", []),
        ("DecodeShift", [32]),
    ]


def test_neon_vector_shapes(arch):
    s = _snippet(arch, "A64_simd_dp_asimdsame_ADD_asimdsame_only_e8_w128_U0_semantic")
    seq = s.seq
    reads = [st for st in seq if st.kind == StmtRead.kind and st.specifier == "_Z"]
    assert len(reads) == 2
    assert reads[0].shape == Shape(16, None)
    assert reads[0].outputs_types == [8]
    adds = [st for st in seq if st.kind == StmtOp.kind and st.specifier == "add_8"]
    assert len(adds) == 1
    assert adds[0].shape == Shape(16, None)
    writes = [st for st in seq if st.kind == StmtWrite.kind]
    assert writes[0].shape == Shape(16, None)


def test_sve_dynamic_vector_shapes(arch):
    s = _snippet(
        arch,
        "A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_0_add_z_p_zz_"
        "_e8_opc0_semantic",
    )
    seq = s.seq
    p_reads = [st for st in seq if st.kind == StmtRead.kind and st.specifier == "_P"]
    assert p_reads[0].shape == Shape(16, "VL_div_128")
    assert p_reads[0].outputs_types == [1]
    z_reads = [st for st in seq if st.kind == StmtRead.kind and st.specifier == "_Z"]
    assert z_reads[0].shape == Shape(16, "VL_div_128")
    assert z_reads[0].outputs_types == [8]
    sels = [st for st in seq if st.specifier == "select_8"]
    assert sels[0].shape == Shape(16, "VL_div_128")
    writes = [st for st in seq if st.kind == StmtWrite.kind]
    assert writes[0].shape == Shape(16, "VL_div_128")


def test_svc_semantic(arch):
    s = _snippet(arch, "A64_control_exception_SVC_EX_exception_opc0_semantic")
    text = serialize_statement_seq(s.seq)
    assert "snippet AArch64_CheckForSVCTrap" in text
    assert "env AArch64_CallSupervisor" in text


def test_bcond_semantic(arch):
    s = _snippet(arch, "A64_control_condbranch_BC_only_condbranch_o01_semantic")
    text = serialize_statement_seq(s.seq)
    assert "snippet ConditionHolds" in text
    assert "cond.env BranchTo_64" in text
    assert "env PC64" in text


def test_condition_holds_snippet(arch):
    s = _snippet(arch, "ConditionHolds")
    assert s is not None
    seq = s.seq
    ins = [st for st in seq if st.kind == StmtInput.kind]
    assert [i.outputs_types for i in ins] == [[4]]
    outs = [st for st in seq if st.kind == StmtOutput.kind]
    assert len(outs) == 1
    assert any(st.kind == StmtKind.SYS_REG_READ for st in seq)


def test_ldr_mem_access(arch):
    s = _snippet(arch, "A64_ldst_ldst_pos_LDR_32_ldst_pos_w64_opc1_semantic")
    text = serialize_statement_seq(s.seq)
    assert "env PhysMemRead" in text


def test_stp_mem_access(arch):
    s = _snippet(arch, "A64_ldst_ldstpair_off_STP_32_ldstpair_off_w32_L0_opc0_semantic")
    text = serialize_statement_seq(s.seq)
    assert "env PhysMemWrite" in text


def test_decode_outputs_match_operands(arch):
    for instr in arch.instructions:
        assert len(instr.encoding.decode) == 1
        s = _snippet(arch, instr.encoding.decode[0])
        n_out = len([st for st in s.seq if st.kind == StmtOutput.kind])
        assert n_out == len(instr.operand_names), instr.name
        assert len(instr.operand_sizes) == len(instr.operand_names), instr.name


def test_constraint_snippet_shared(arch):
    # Now all constraint decode snippets have the identical generic body
    names = {i.encoding.constraint_decode for i in arch.instructions}
    assert len(names) == 1, names
    assert names == {"constraint_decode_0"}, names
    s = _snippet(arch, names.pop())
    assert StmtKind.DYN_CONST in {st.kind for st in s.seq}


def test_round_trip(arch, tmp_path):
    round_path = tmp_path / "round.yaml"
    write_arch(arch, str(round_path))
    from lira.arch_ser_yaml import read_arch

    arch2 = read_arch(str(round_path))
    assert len(arch2.instructions) == len(arch.instructions)
    assert len(arch2.snippets) == len(arch.snippets)
    assert len(arch2.operations) == len(arch.operations)
