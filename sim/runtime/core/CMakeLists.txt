# cpu_sim/runtime/core/CMakeLists.txt

add_library(core STATIC core.cc)

target_include_directories(core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(core PUBLIC exec_engine memory)

target_compile_features(core PUBLIC cxx_std_20)

add_dependencies(core gen-interpreter)
