# ARM ASL to LIRA IR converter

Converts the ARM ASL architecture description (the mra_tools dialect of the official ISA XML) into LIRA IR.

## CMake

The `gen-ir` target downloads the official 2026 ISA and system-register XML
packs, extracts the ASL sources with mra_tools, and generates the LIRA IR:

```bash
cmake --preset ARM-ASL-Release
cmake --build build/ARM-ASL-Release --target gen-ir
```

The LIRA IR is written to `build/ARM-ASL-Release/lira_ir/A64.yaml`.

## Python3

```bash
python3 asl2lira.py \
  --asl-path build/_deps/mra_tools-src/arch \
  --output build/lira_ir/A64.yaml
```

| Argument | Description |
|---|---|
| `--asl-path` | directory with the generated mra_tools `.asl` files |
| `--files` | comma-separated `.asl` files to convert (default: `arch.asl,arch_instrs.asl,arch_decode.asl,regs.asl`) |
| `--instrs` | comma-separated instruction names to convert (default: the demo instruction set) |
| `--funcs` | comma-separated ASL support function names to convert |
| `--stats` | print conversion statistics |
| `--output` | path of the generated LIRA IR |
