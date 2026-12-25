# lira-simgen-lib

LIRA-driven toolchain generator framework

**Layout:**

- [lib](lib) — shared lira-tools library to load & process LIRA IR.
- [cpp](cpp/) — shared C++ renderers and code generators.
- [decoder](decoder/) — instruction decoder code generation.
- [encoder](encoder/) — instruction encoder code generation.
- [sim/interpreter](sim/interpreter) — C++ CPU interpreter consumer.
- [sim/runtime](sim/runtime/) -- C++ CPU simulation runtime.
- [sim/gem5](sim/gem5/) — gem5 ISA description generation.
- [Converter protea2lira](utils/protea2lira) — native Protea IR (PIR) → LIRA IR converter

## Configure and build

```bash
cmake --preset Default-Release [PROJECT_OPTIONS]
cmake --build build/Default-Release --target interpreter 
```

Available project configuration options:

| Option               | Default                  | Description                                               |
| -------------------- | ------------------------ | --------------------------------------------------------- |
| `ARCH_TARGET`      | *(required)*           | Target architecture |
| `ARCH_SOURCE`      | *(required)*           | Architecture description source (`Protea`, `ASL`) |
| `LIRA_IR_DIR`      | `${CMAKE_BINARY_DIR}/lira_ir` | Directory for the generated LIRA IR (`RISC_V.yaml`) |
| `CPP_OUT_DIR`      | `${CMAKE_BINARY_DIR}/cpp` | Directory for the generated base operation and snippet sources |
| `DECODER_OUT_DIR`  | `${CMAKE_BINARY_DIR}/decoder` | Directory for the generated decoder sources |
| `ENCODER_OUT_DIR`  | `${CMAKE_BINARY_DIR}/encoder` | Directory for the generated encoder sources |
| `INTERP_OUT_DIR`   | `${CMAKE_BINARY_DIR}/sim/interpreter` | Directory for the generated interpreter sources and the interpreter binary |
| `GEM5_OUT_DIR`     | `${CMAKE_BINARY_DIR}/sim/gem5` | Directory for the generated gem5 ISA description |
| `CMAKE_BUILD_TYPE` | via preset (`Release`) | Build type (`Release` / `Debug` / `RelWithDebInfo`) |

CMake build presets are defined in [CMakePresets.json](CMakePresets.json) (e.g. `Default-Release`, `Default-Debug`).

## Code-generation targets

The C++ sources are produced by six independent generators, each reading
the LIRA IR produced by the converter:

| Target          | Generates                                          |
| --------------- | -------------------------------------------------- |
| `gen-ir`        | the LIRA IR                                        |
| `gen-base_ops`  | `base_ops.hh/cc`                                   |
| `gen-decoder`   | `isa.hh`, `decoder.hh/cc`                          |
| `gen-encoder`   | `isa.hh`, `encoder.hh/cc`                          |
| `gen-interpreter` | `execute.hh/cc`, `hart.hh`                       |
| `gen-gem5`      | `main.isa`, `formats.isa`, `decoder.isa`           |

The IR is generated as part of every target above. 
`isa.hh` is header-only and generated independently by both the decoder and the encoder: each
component writes an identical copy into its own output directory.

## Build targets

Generated sources land in dedicated directories under the build tree
(`build/Default-Release/{lira_ir,cpp,decoder,encoder,sim/interpreter}`), and the
decoder/encoder are packaged as static libraries usable on their own:

| Target          | Produces                                                 |
| --------------- | -------------------------------------------------------- |
| `base_ops`      | `base_ops` static library |
| `decoder`       | `decoder` static library |
| `encoder`       | `encoder` static library |
| `interpreter`   | the compiled `interpreter` executable |

There is no build target for gem5: the output of `gen-gem5` is compiled as a part
of gem5, see [sim/gem5](sim/gem5/README.md).
