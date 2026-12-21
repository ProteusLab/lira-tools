# Fetches the third-party ASL inputs for ARCH_SOURCE=ASL:
#   * mra_tools (CPM) — the XML-to-ASL extraction scripts
#   * the official 2026 ISA XML pack — the A64 instruction descriptions
#   * the official 2026 system-registers XML pack

CPMAddPackage(
  NAME mra_tools
  GITHUB_REPOSITORY alastairreid/mra_tools
  GIT_TAG 8178953
)

# Official A64 ISA XML package (2026-09).
set(ISA_XML_URL
  "https://developer.arm.com/-/cdn-downloads/permalink/Exploration-Tools-A64-ISA/ISA_A64/ISA_A64_xml_A_profile-2026-09_md.tar.gz")
set(ISA_XML_TAR "${CMAKE_BINARY_DIR}/_deps/ISA_A64_xml.tar.gz")
set(ISA_XML_DIR "${CMAKE_BINARY_DIR}/_deps/isa_xml")
set(ISA_XML_PACK "${ISA_XML_DIR}/ISA_A64_xml_A_profile-2026-09_md")

if(NOT EXISTS ${ISA_XML_TAR})
  file(DOWNLOAD ${ISA_XML_URL} ${ISA_XML_TAR} STATUS _dl_status)
  list(GET _dl_status 0 _dl_rc)
  if(NOT _dl_rc EQUAL 0)
    list(GET _dl_status 1 _dl_msg)
    message(FATAL_ERROR "Failed to download ${ISA_XML_URL}: ${_dl_msg}")
  endif()
endif()

file(MAKE_DIRECTORY ${ISA_XML_DIR})
if(NOT EXISTS ${ISA_XML_PACK})
  execute_process(COMMAND ${CMAKE_COMMAND} -E tar xzf ${ISA_XML_TAR}
    WORKING_DIRECTORY ${ISA_XML_DIR}
    RESULT_VARIABLE _tar_rc)
  if(NOT _tar_rc EQUAL 0)
    message(FATAL_ERROR "Failed to extract ${ISA_XML_TAR}")
  endif()
endif()

# instrs2asl.py expects notice.xml in the input XML dir;.
if(NOT EXISTS ${ISA_XML_PACK}/notice.xml)
  file(COPY ${mra_tools_SOURCE_DIR}/v8.6/ISA_A64_xml_v86A-2019-12/notice.xml
    DESTINATION ${ISA_XML_PACK})
endif()

# Official system-registers XML package (2026-09)
set(SYSREG_XML_URL
  "https://developer.arm.com/-/cdn-downloads/permalink/Exploration-Tools-Arm-Architecture-System-Registers/SysReg/SysReg_xml_A_profile-2026-09_md.tar.gz")
set(SYSREG_XML_TAR "${CMAKE_BINARY_DIR}/_deps/SysReg_xml.tar.gz")
set(SYSREG_XML_DIR "${CMAKE_BINARY_DIR}/_deps/sysreg_xml")
set(SYSREG_XML_PACK "${SYSREG_XML_DIR}/SysReg_xml_A_profile-2026-09_md")

if(NOT EXISTS ${SYSREG_XML_TAR})
  file(DOWNLOAD ${SYSREG_XML_URL} ${SYSREG_XML_TAR} STATUS _dl_status)
  list(GET _dl_status 0 _dl_rc)
  if(NOT _dl_rc EQUAL 0)
    list(GET _dl_status 1 _dl_msg)
    message(FATAL_ERROR "Failed to download ${SYSREG_XML_URL}: ${_dl_msg}")
  endif()
endif()

file(MAKE_DIRECTORY ${SYSREG_XML_DIR})
if(NOT EXISTS ${SYSREG_XML_PACK})
  execute_process(COMMAND ${CMAKE_COMMAND} -E tar xzf ${SYSREG_XML_TAR}
    WORKING_DIRECTORY ${SYSREG_XML_DIR}
    RESULT_VARIABLE _tar_rc)
  if(NOT _tar_rc EQUAL 0)
    message(FATAL_ERROR "Failed to extract ${SYSREG_XML_TAR}")
  endif()
endif()

# Generate the mra_tools-style ASL sources.
set(ASL_GEN_DIR "${CMAKE_BINARY_DIR}/_deps/mra_tools-src/arch")
set(ASL_GEN_FILES
  "${ASL_GEN_DIR}/arch.asl"
  "${ASL_GEN_DIR}/arch.tag"
  "${ASL_GEN_DIR}/arch_decode.asl"
  "${ASL_GEN_DIR}/arch_instrs.asl"
  "${ASL_GEN_DIR}/regs.asl")

