#include "machine.hh"

namespace prot::machine {
Machine::Machine(std::shared_ptr<Memory> mem, std::unique_ptr<ExecEngine> engine)
    : m_mem(std::move(mem)) {
  m_cores.push_back(std::make_unique<Core>(0, m_mem, std::move(engine)));
}

void Machine::load(const ElfLoader &loader) {
  loader.loadMemory(*m_mem);
  getPrimaryCore().getPrimaryHart().setPC(loader.getEntryPoint());
}
} // namespace prot::machine
