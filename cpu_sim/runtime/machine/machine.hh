#ifndef PROT_MACHINE_HH_INCLUDED
#define PROT_MACHINE_HH_INCLUDED

#include <cstdint>
#include <memory>
#include <vector>

#include "core.hh"
#include "elf_loader.hh"
#include "memory.hh"

namespace prot::machine {
using namespace prot::core;
using namespace prot::elf_loader;
using namespace prot::engine;
using namespace prot::memory;

class Machine {
public:
  Machine(std::shared_ptr<Memory> mem, std::unique_ptr<ExecEngine> engine);

  void load(const ElfLoader &loader);

  void run() {
    while (!getPrimaryCore().getPrimaryHart().m_finished) {
      getPrimaryCore().step();
    }
  }

  [[nodiscard]] auto getIcount() const {
    return getPrimaryCore().getPrimaryHart().m_icount;
  }

  [[nodiscard]] auto getExitCode() const {
    return getPrimaryCore().getPrimaryHart().m_code;
  }

  Core &getPrimaryCore() { return *m_cores.front(); }
  const Core &getPrimaryCore() const { return *m_cores.front(); }

private:
  std::shared_ptr<Memory> m_mem;
  
  //! NOTE: The physical cores of this machine 
  //! NOTE: Now it's single
  std::vector<std::unique_ptr<Core>> m_cores;
};
} // namespace prot::machine

#endif // PROT_MACHINE_HH_INCLUDED
