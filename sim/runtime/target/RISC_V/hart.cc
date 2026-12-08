#include "hart.hh"

#include <fmt/format.h>
#include <stdexcept>

namespace prot::state {

Hart::Hart(uint32_t hartId) : m_hartId(hartId) {}

void Hart::doExit(isa::Word code) {
  m_finished = true;
  m_code = code;
  fmt::println("Hart {} exiting with code {}...", m_hartId, code);
}

void Hart::sysCall() {
  switch (const auto syscallNum = getXRegs<isa::Word>(17)) {
  case 93:
    doExit(getXRegs<isa::Word>(10));
    break;
  default:
    throw std::runtime_error{
        fmt::format("Unknown syscall w/ num {}", syscallNum)};
  }
}

} // namespace prot::state
