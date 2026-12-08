#include "exec_engine.hh"

#include "decoder.hh"

#include <fmt/core.h>
#include <stdexcept>

namespace prot::engine {
using namespace prot::state;
using namespace prot::isa;
using namespace prot::memory;

void ExecEngine::step(Hart &hart, Memory &mem) {
  m_hart = &hart;
  m_mem = &mem;

  const auto bytes = m_mem->read<uint32_t>(m_hart->getPC());
  auto instr_opt = decoder::decode(bytes);
  if (instr_opt) {
    const auto oldPC = m_hart->getPC();
    execute(*instr_opt);
    if (!isTerminator(instr_opt->m_opc)) {
      m_hart->setPC(oldPC + getILen(instr_opt->m_opc));
    }
    m_hart->increaseICount();
  } else {
    fmt::println("DECODE FAIL hart={} pc={:#010x} inst={:#010x}",
                 m_hart->getHartId(), m_hart->getPC(), bytes);
    throw std::runtime_error{"decode failure"};
  }
}
} // namespace prot::engine
