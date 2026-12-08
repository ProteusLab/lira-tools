# cpu_sim/runtime/memory/CMakeLists.txt

add_library(memory STATIC memory.cc)

target_include_directories(memory PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}
  ${INTERP_OUT_DIR}
)

target_compile_features(memory PUBLIC cxx_std_20)

add_dependencies(memory gen-interpreter)
