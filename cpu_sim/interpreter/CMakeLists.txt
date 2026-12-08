# cpu_sim/interpreter/CMakeLists.txt

set(INTERPRETER_SOURCE_DIR "${CMAKE_CURRENT_LIST_DIR}")

lira_add_generator(interp ${INTERPRETER_SOURCE_DIR}/main.py ${INTERP_OUT_DIR}
  isa.hh hart.hh execute.hh execute.cc
)

CPMAddPackage(
  NAME CLI11
  GITHUB_REPOSITORY CLIUtils/CLI11
  VERSION 2.5.0
  EXCLUDE_FROM_ALL True
)

file(GLOB TARGET_SOURCES CONFIGURE_DEPENDS
  "${INTERPRETER_SOURCE_DIR}/../runtime/target/${ARCH_TARGET}/*.cc"
)

add_executable(interp
  ${INTERP_OUT_DIR}/execute.cc
  ${TARGET_SOURCES}
)
set_target_properties(interp PROPERTIES
  OUTPUT_NAME interpreter
  RUNTIME_OUTPUT_DIRECTORY "${INTERP_OUT_DIR}")

target_include_directories(interp PRIVATE
  ${INTERP_OUT_DIR}
  ${INTERPRETER_SOURCE_DIR}/../runtime/target/${ARCH_TARGET}
)

target_link_libraries(interp PRIVATE
  machine
  core
  exec_engine
  elf_loader
  memory
  base_ops
  elfio
  CLI11
  fmt
)
target_compile_features(interp PRIVATE cxx_std_20)

add_dependencies(interp gen-interp gen-base_ops gen-ir)

add_custom_target(build-interp DEPENDS interp)
