# Converts ARM ASL (mra_tools dialect) into LIRA IR.

add_custom_command(
  OUTPUT ${ASL_GEN_FILES}
  DEPENDS
    ${ISA_XML_PACK}
    "${ISA_XML_PACK}/notice.xml"
    ${SYSREG_XML_PACK}
    "${mra_tools_SOURCE_DIR}/bin/instrs2asl.py"
    "${mra_tools_SOURCE_DIR}/bin/reg2asl.py"
  COMMAND ${CMAKE_COMMAND} -E make_directory ${ASL_GEN_DIR}
  COMMAND ${Python3_EXECUTABLE} -W ignore
    ${mra_tools_SOURCE_DIR}/bin/instrs2asl.py
    --demangle
    -o ${ASL_GEN_DIR}/arch
    ${ISA_XML_PACK}
  COMMAND ${Python3_EXECUTABLE} -W ignore
    ${mra_tools_SOURCE_DIR}/bin/reg2asl.py
    -o ${ASL_GEN_DIR}/regs.asl
    ${SYSREG_XML_PACK}
  COMMENT "Generating ASL sources from the 2026 ISA/SysReg XML packs"
)

add_custom_target(gen-asl-src DEPENDS ${ASL_GEN_FILES})

# ---------------------------------------------------------------------------
# Converter inputs.
# ---------------------------------------------------------------------------

set(ASL_ARCH_DIR "" CACHE PATH
    "Directory with the generated mra_tools .asl files")

if(ASL_ARCH_DIR STREQUAL "")
  set(ASL_ARCH_DIR "${ASL_GEN_DIR}")
endif()

set(ASL_FILES "arch.asl,arch_instrs.asl,arch_decode.asl,regs.asl" CACHE STRING
    "Comma-separated .asl files to convert")

set(ASL_INSTRS "" CACHE STRING
    "Comma-separated instruction names to convert (empty = all)")

set(ASL_FUNCS "" CACHE STRING
    "Comma-separated ASL support function names to convert (empty = all)")

set(ASL_INSTRS_DEFAULT
  "A64_dpimm_addsub_imm_ADD_32_addsub_imm,\
A64_dpreg_addsub_shift_ADD_32_addsub_shift,\
A64_dpreg_addsub_carry_ADC_32_addsub_carry,\
A64_dpreg_dp_3src_MADD_32A_dp_3src,\
A64_dpimm_pcreladdr_ADR_only_pcreladdr,\
A64_control_condbranch_BC_only_condbranch,\
A64_control_exception_SVC_EX_exception,\
A64_simd_dp_asisdsame_ADD_asisdsame_only,\
A64_simd_dp_asisdsame_SSHL_asisdsame_only,\
A64_simd_dp_asimdsame_MUL_asimdsame_only,\
A64_simd_dp_asisdshf_SSHR_asisdshf_R,\
A64_simd_dp_asimdins_DUP_asimdins_DR_r,\
A64_simd_dp_asisdone_DUP_asisdone_only,\
A64_simd_dp_asimdsame_AND_asimdsame_only,\
A64_simd_dp_asimdsame_EOR_asimdsame_only,\
A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_0_add_z_p_zz_,\
A64_sve_sve_int_pred_bin_sve_int_bin_pred_arit_2_mul_z_p_zz_,\
A64_sve_sve_int_pred_bin_sve_int_bin_pred_log_eor_z_p_zz_,\
A64_sve_sve_int_pred_shift_sve_int_bin_pred_shift_0_lsl_z_p_zi_,\
A64_sve_sve_int_pred_red_sve_int_movprfx_pred_movprfx_z_p_z_,\
A64_ldst_ldst_immpost_LDR_32_ldst_immpost,\
A64_ldst_ldst_immpost_STR_32_ldst_immpost,\
A64_ldst_ldstpair_post_LDP_32_ldstpair_post,\
A64_ldst_ldstpair_post_STP_32_ldstpair_post,\
A64_dpimm_addsub_imm_SUBS_32S_addsub_imm,\
A64_dpreg_addsub_shift_SUBS_32_addsub_shift,\
A64_dpimm_movewide_MOVZ_32_movewide,\
A64_dpimm_movewide_MOVK_32_movewide,\
A64_dpreg_condcmp_imm_CCMN_32_condcmp_imm,\
A64_control_pstate_MSR_SI_pstate,\
A64_control_branch_imm_B_only_branch_imm,\
A64_control_condbranch_B_only_condbranch,\
A64_dpimm_log_imm_AND_32_log_imm,\
A64_dpreg_log_shift_AND_32_log_shift,\
A64_dpreg_log_shift_ORR_32_log_shift,\
A64_ldst_ldst_immpost_LDR_B_ldst_immpost,\
A64_ldst_ldst_immpost_STR_B_ldst_immpost,\
A64_ldst_ldst_regoff_LDR_32_ldst_regoff,\
A64_control_systemmove_MRS_RS_systemmove,\
A64_control_systemmove_MSR_SR_systemmove")

set(ASL_OUTPUT_NAME "${ARCH_TARGET}.yaml" CACHE STRING
    "Output LIRA IR file name (in ${LIRA_IR_DIR})")

set(LIRA_IR_OUTPUT "${ASL_OUTPUT_NAME}")
set(LIRA_IR_FILE "${LIRA_IR_DIR}/${LIRA_IR_OUTPUT}")
set(LIRA_IR_OUTPUT "${LIRA_IR_OUTPUT}" PARENT_SCOPE)
set(LIRA_IR_FILE "${LIRA_IR_FILE}" PARENT_SCOPE)

file(GLOB_RECURSE CONVERTER_DEPS CONFIGURE_DEPENDS
  "${CMAKE_CURRENT_LIST_DIR}/*.py"
  "${CMAKE_SOURCE_DIR}/lib/attributes.py"
)

set(ASL_GENERATOR_ENV
  ${CMAKE_COMMAND} -E env
  "PYTHONPATH=${CMAKE_SOURCE_DIR}:${CMAKE_SOURCE_DIR}/utils:${LIRA_PYTHON_ROOT}")

if(ASL_INSTRS STREQUAL "")
  set(_asl_ir_instrs "${ASL_INSTRS_DEFAULT}")
else()
  set(_asl_ir_instrs "${ASL_INSTRS}")
endif()

set(_asl_ir_sources "arch.asl,arch_instrs.asl,arch_decode.asl,regs.asl")

set(ASL_IR_DEPENDS ${CONVERTER_DEPS}
  "${ASL_ARCH_DIR}/arch.asl"
  "${ASL_ARCH_DIR}/arch_instrs.asl"
  "${ASL_ARCH_DIR}/regs.asl")

add_custom_command(
  OUTPUT ${LIRA_IR_FILE}
  DEPENDS ${ASL_IR_DEPENDS}
  COMMAND ${CMAKE_COMMAND} -E make_directory ${LIRA_IR_DIR}
  COMMAND ${ASL_GENERATOR_ENV}
    ${Python3_EXECUTABLE} -m asl2lira.main
    --asl-path ${ASL_ARCH_DIR}
    --files ${_asl_ir_sources}
    --instrs "${_asl_ir_instrs}"
    --output ${LIRA_IR_FILE}
  COMMENT "Generating LIRA IR ${LIRA_IR_OUTPUT}"
)

add_custom_target(gen-ir DEPENDS ${LIRA_IR_FILE})
add_dependencies(gen-ir gen-asl-src)
