# cpu_sim/runtime/elf_loader/CMakeLists.txt

CPMAddPackage(
  NAME elfio
  GITHUB_REPOSITORY serge1/ELFIO
  GIT_TAG Release_3.12
  EXCLUDE_FROM_ALL True
)

add_library(elf_loader STATIC elf_loader.cc)

target_include_directories(elf_loader PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(elf_loader PUBLIC memory PRIVATE elfio)

target_compile_features(elf_loader PUBLIC cxx_std_20)

add_dependencies(elf_loader gen-interpreter)
