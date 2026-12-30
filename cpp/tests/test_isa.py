# cpp/tests/test_isa.py

from pathlib import Path
from types import SimpleNamespace

from cpp.isa import IsaEmitter


def test_isa_emitter_init():
    emitter = IsaEmitter(None)
    assert emitter._driver is None


def test_isa_emitter_artifacts():
    driver = SimpleNamespace(
        insts=[SimpleNamespace(name="ADD", ilen=4, operands=[0, 0], sem=[])]
    )
    out = IsaEmitter(driver).artifacts()
    assert set(out) == {Path("isa.hh")}
    text = out[Path("isa.hh")]
    assert "GENERATED_LIRA_ISA_HH_INCLUDED" in text
    assert "enum class Opcode" in text
    assert "  kUnknown,\n  };" in text
    assert "Opcode m_opc{Opcode::kUnknown};" in text
    assert "kADD," in text
    assert "uint32_t operand0;" in text
    assert "uint32_t operand1;" in text
    assert "case Opcode::kADD: return 4;" in text
    assert "case Opcode::kADD: return false;" in text
