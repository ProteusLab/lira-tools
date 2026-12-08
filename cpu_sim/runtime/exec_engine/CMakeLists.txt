# cpu_sim/runtime/exec_engine/CMakeLists.txt

CPMAddPackage(
  NAME fmt
  GITHUB_REPOSITORY fmtlib/fmt
  GIT_TAG 12.0.0
  EXCLUDE_FROM_ALL True
)

add_library(exec_engine STATIC exec_engine.cc)

target_include_directories(exec_engine PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}
  ${INTERP_OUT_DIR}
)

target_link_libraries(exec_engine PUBLIC memory decoder PRIVATE fmt)

target_compile_features(exec_engine PUBLIC cxx_std_20)

add_dependencies(exec_engine gen-interpreter gen-ir gen-decoder)
