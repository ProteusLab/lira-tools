# Converts the extracted ASL architecture (the mra_tools arch/) into LIRA IR.

set(ASL_ARCH_DIR "" CACHE PATH
    "Directory with the extracted ASL architecture files (mra_tools/arch)")

if(NOT ASL_ARCH_DIR)
  message(FATAL_ERROR
    "ASL_ARCH_DIR is required "
    "(e.g. -DARCH_SOURCE=ASL -DASL_ARCH_DIR=/path/to/mra_tools/arch)")
endif()

file(GLOB_RECURSE ASL_ARCH_DEPS CONFIGURE_DEPENDS
  "${ASL_ARCH_DIR}/*.asl"
)

file(GLOB_RECURSE CONVERTER_DEPS CONFIGURE_DEPENDS
  "${CMAKE_CURRENT_LIST_DIR}/*.py"
)

set(LIRA_IR_OUTPUT "${ARCH_TARGET}.yaml")
set(LIRA_IR_FILE "${LIRA_IR_DIR}/${LIRA_IR_OUTPUT}")

set(LIRA_IR_FILE "${LIRA_IR_FILE}" PARENT_SCOPE)

add_custom_command(
  OUTPUT ${LIRA_IR_FILE}
  DEPENDS ${ASL_ARCH_DEPS} ${CONVERTER_DEPS}
  COMMAND ${CMAKE_COMMAND} -E make_directory ${LIRA_IR_DIR}
  COMMAND ${GENERATOR_ENV}
    ${Python3_EXECUTABLE}
    ${CMAKE_CURRENT_LIST_DIR}/main.py
    ${ASL_ARCH_DIR}
    ${LIRA_IR_FILE}
  COMMENT "Converting the ASL architecture to LIRA IR (${LIRA_IR_OUTPUT})"
)

add_custom_target(gen-ir DEPENDS ${LIRA_IR_FILE})
add_dependencies(gen-ir fetch-asl)
