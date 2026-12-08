#ifndef PROT_CORE_HH_INCLUDED
#define PROT_CORE_HH_INCLUDED

#include <cstdint>
#include <memory>
#include <vector>

#include "exec_engine.hh"
#include "memory.hh"

namespace prot::core {
using namespace prot::state;
using namespace prot::engine;
using namespace prot::memory;

class Core {
public:
  Core(uint32_t coreId, std::shared_ptr<Memory> mem,
       std::unique_ptr<ExecEngine> engine);

  // Steps every active hardware thread of this core.
  void step();

  [[nodiscard]] uint32_t getCoreId() const { return m_coreId; }

  Hart &getPrimaryHart() { return *m_harts.front(); }
  const Hart &getPrimaryHart() const { return *m_harts.front(); }

private:
  uint32_t m_coreId;
  std::shared_ptr<Memory> m_mem;
  std::unique_ptr<ExecEngine> m_engine;
  
  //! NOTE: The hardware threads of this core
  std::vector<std::unique_ptr<Hart>> m_harts;
};
} // namespace prot::core

#endif // PROT_CORE_HH_INCLUDED
