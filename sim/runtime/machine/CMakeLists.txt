# cpu_sim/runtime/machine/CMakeLists.txt

add_library(machine STATIC machine.cc)

target_include_directories(machine PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(machine PUBLIC core exec_engine elf_loader memory)

target_compile_features(machine PUBLIC cxx_std_20)

add_dependencies(machine gen-interpreter)
