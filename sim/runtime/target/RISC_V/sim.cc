#include "execute.hh"
#include "machine.hh"
#include "memory.hh"
#include "riscv_elf_loader.hh"

#include <CLI/CLI.hpp>
#include <fmt/core.h>
#include <fmt/ostream.h>

#include <chrono>
#include <filesystem>
#include <memory>

namespace {
// RISC-V ABI: x2 is the stack pointer.
constexpr std::size_t kSPRegister = 2;
constexpr prot::isa::Addr kDefaultStack = 0x7fffffff;
} // namespace

int main(int argc, const char *argv[]) try {
  std::filesystem::path elfPath;
  prot::isa::Addr stackTop = kDefaultStack;
  bool propagateExit = false;

  CLI::App app{"Generated LIRA simulator (interpreter)"};

  app.add_option("elf", elfPath, "Path to executable ELF file")
      ->required()
      ->check(CLI::ExistingFile);
  app.add_flag("--propagate-exit", propagateExit,
               "Propagate exit code from guest to host");

  CLI11_PARSE(app, argc, argv);

  prot::elf_loader::RiscvElfLoader loader{elfPath};

  std::unique_ptr<prot::engine::ExecEngine> engine =
      std::make_unique<prot::engine::Interpreter>();

  prot::machine::Machine machine{prot::memory::makePlain(4ULL << 30U),
                                 std::move(engine)};
  machine.load(loader);
  machine.getPrimaryCore().getPrimaryHart().setXRegs(kSPRegister, stackTop);

  auto start = std::chrono::high_resolution_clock::now();
  machine.run();
  auto end = std::chrono::high_resolution_clock::now();
  std::chrono::duration<double> duration = end - start;

  fmt::println("icount: {}", machine.getIcount());
  fmt::println("time: {} s", duration.count());
  fmt::println("MIPS: {:.2f}",
               machine.getIcount() / (duration.count() * 1'000'000));

  return propagateExit ? machine.getExitCode() : EXIT_SUCCESS;
} catch (const std::exception &ex) {
  fmt::println(std::cerr, "Caught exception of type {}: {}", typeid(ex).name(),
               ex.what());
  return EXIT_FAILURE;
} catch (...) {
  fmt::println(std::cerr, "Unknown exception caught");
  return EXIT_FAILURE;
}
