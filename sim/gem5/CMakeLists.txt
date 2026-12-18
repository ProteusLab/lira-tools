# sim/gem5/CMakeLists.txt

set(GEM5_OUT_DIR "${CMAKE_BINARY_DIR}/sim/gem5"
    CACHE PATH "Directory for the generated gem5 ISA description")

lira_add_generator(gem5 ${CMAKE_CURRENT_LIST_DIR}/main.py ${GEM5_OUT_DIR}
  main.isa formats.isa decoder.isa
)

add_dependencies(gen-gem5 gen-decoder gen-base_ops)
