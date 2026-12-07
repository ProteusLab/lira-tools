#ifndef PROT_EXEC_ENGINE_HH_INCLUDED
#define PROT_EXEC_ENGINE_HH_INCLUDED

#include "hart.hh"
#include "isa.hh"
#include "memory.hh"

namespace prot::engine {
using namespace prot::state;
using namespace prot::isa;
using namespace prot::memory;

struct ExecEngine {
  virtual ~ExecEngine() = default;

  virtual void execute(const Instruction &insn) = 0;

  //! NOTE: The common fetch-decode-execute-advance cycle. 
  //! NOTE: Binds the engine to the given hart for this step
  virtual void step(Hart &hart, Memory &mem);

protected:
  Hart *m_hart{nullptr};
  Memory *m_mem{nullptr};
};
} // namespace prot::engine

#endif // PROT_EXEC_ENGINE_HH_INCLUDED
