# Fetches the mra-tools and unpacks the Arm ASL architecture.
#
# The pipeline: the mra-tools clone (the third-party tooling) + the Arm ASL
# XML release download + `make all` (the bin/instrs2asl.py + reg2asl.py
# extraction) producing the ${ASL_ARCH_DIR} with arch_instrs.asl,
# arch_decode.asl, arch.asl and regs.asl.

if(NOT ARCH_TARGET STREQUAL "AArch64")
  message(FATAL_ERROR
    "ARCH_SOURCE=ASL currently supports only ARCH_TARGET=AArch64 "
    "(got '${ARCH_TARGET}')")
endif()

include(FetchContent)

FetchContent_Declare(mra_tools
  GIT_REPOSITORY https://github.com/alastairreid/mra_tools.git
  GIT_TAG 81789536d7d2b036e588ec4f3d65bd635ff3e4c4
)
FetchContent_GetProperties(mra_tools)
if(NOT mra_tools_POPULATED)
  FetchContent_Populate(mra_tools)
endif()

find_program(MAKE_EXECUTABLE make REQUIRED)
find_program(CURL_EXECUTABLE curl REQUIRED)

set(ASL_XML_VERSION "v86A-2019-12")
set(ASL_XML_DIR "${mra_tools_SOURCE_DIR}/v8.6")

set(ASL_ARCH_DIR "${mra_tools_SOURCE_DIR}/arch" CACHE PATH
    "Directory with the extracted ASL architecture files")

file(MAKE_DIRECTORY ${ASL_XML_DIR})

set(_asl_arm_base
  "https://developer.arm.com/-/media/developer/products/architecture/armv8-a-architecture/2019-12")

add_custom_command(
  OUTPUT ${ASL_XML_DIR}/ISA_A64_xml_${ASL_XML_VERSION}
  COMMAND ${CURL_EXECUTABLE} -fsSL -o ${ASL_XML_DIR}/A64.tar.gz
          "${_asl_arm_base}/A64_ISA_xml_${ASL_XML_VERSION}.tar.gz"
  COMMAND ${CURL_EXECUTABLE} -fsSL -o ${ASL_XML_DIR}/A32.tar.gz
          "${_asl_arm_base}/AArch32_ISA_xml_${ASL_XML_VERSION}.tar.gz"
  COMMAND ${CURL_EXECUTABLE} -fsSL -o ${ASL_XML_DIR}/SysReg.tar.gz
          "${_asl_arm_base}/SysReg_xml_${ASL_XML_VERSION}.tar.gz"
  COMMAND ${CMAKE_COMMAND} -E tar xzf ${ASL_XML_DIR}/A64.tar.gz
  COMMAND ${CMAKE_COMMAND} -E tar xzf ${ASL_XML_DIR}/A32.tar.gz
  COMMAND ${CMAKE_COMMAND} -E tar xzf ${ASL_XML_DIR}/SysReg.tar.gz
  WORKING_DIRECTORY ${ASL_XML_DIR}
  COMMENT "Downloading the Arm ASL XML (${ASL_XML_VERSION})"
  VERBATIM
)

add_custom_command(
  OUTPUT ${ASL_ARCH_DIR}/arch_instrs.asl
  DEPENDS ${ASL_XML_DIR}/ISA_A64_xml_${ASL_XML_VERSION}
  COMMAND ${MAKE_EXECUTABLE} all
  WORKING_DIRECTORY ${mra_tools_SOURCE_DIR}
  COMMENT "Unpacking the ASL architecture into ${ASL_ARCH_DIR}"
  VERBATIM
)

add_custom_target(fetch-asl DEPENDS ${ASL_ARCH_DIR}/arch_instrs.asl)
