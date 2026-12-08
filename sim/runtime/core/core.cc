#include "core.hh"

namespace prot::core {
Core::Core(uint32_t coreId, std::shared_ptr<Memory> mem,
           std::unique_ptr<ExecEngine> engine)
    : m_coreId(coreId), m_mem(std::move(mem)), m_engine(std::move(engine)) {
  m_harts.push_back(std::make_unique<Hart>(0));
}

void Core::step() {
  for (const auto &hart : m_harts) {
    if (!hart->m_finished) {
      m_engine->step(*hart, *m_mem);
    }
  }
}
} // namespace prot::core
