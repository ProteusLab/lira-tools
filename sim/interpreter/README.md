# Interpreter

LIRA-driven generator of a simple C++ interpreter.

**Layout:**

- [target](target) — target-specific implementation details.
- [templates](templates) — Jinja2 templates for `hart.hh` and `execute.hh/cc`

## Build

From the repository root:

```bash
cmake --preset Default-Release [OPTIONS]
cmake --build build/Default-Release --target gen-interpreter # code generation
cmake --build build/Default-Release --target interpreter     # simulator build
```

The generated interpreter sources and the interpreter binary are placed
into `build/Default-Release/sim/interpreter` (override via `INTERP_OUT_DIR`);
the LIRA IR is generated into `build/Default-Release/lira_ir`.

## Options

| Option               | Default                             | Description                                               |
| -------------------- | ----------------------------------- | --------------------------------------------------------- |
| `ARCH_TARGET`      | *(required)*                      | Target architecture (interpreter `Target/${ARCH_TARGET}` package); set by the presets to `RISC_V` |
| `ARCH_SOURCE`      | *(required)*                      | Architecture description source (`Protea`, `ASL`); set by the presets to `Protea` |
| `INTERP_OUT_DIR`   | `${CMAKE_BINARY_DIR}/sim/interpreter` | Directory for the generated interpreter sources and binary |
| `CMAKE_BUILD_TYPE` | via preset (`Release`)            | Build type (`Release` / `Debug` / `RelWithDebInfo`) |

