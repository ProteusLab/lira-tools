# sim/gem5/CMakeLists.txt

set(GEM5_PATH "" CACHE PATH "Path to gem5, required by gen-gem5")

add_custom_target(gen-gem5
  COMMAND ${GENERATOR_ENV} ${Python3_EXECUTABLE}
    ${CMAKE_CURRENT_LIST_DIR}/main.py
    --ir-path ${LIRA_IR_FILE}
    --arch-target ${ARCH_TARGET}
    --gem5-path "${GEM5_PATH}"
  COMMENT "Generating gem5 sources"
  VERBATIM
)

add_dependencies(gen-gem5 gen-ir gen-decoder gen-base_ops)
