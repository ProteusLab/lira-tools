"""CBEQ_64_regs behavior against the Arm encoding and scalar branch contract."""

from pathlib import Path

import pytest

from utils.mcp import AdlSession
from utils.mcp.service import BASE_DIGEST, BASE_ID

FRAGMENT = (
    Path(__file__).resolve().parents[2] / "adl/examples/CBEQ_64_regs.yaml"
).read_text()
MASK64 = (1 << 64) - 1
INSTRUCTION = "CBEQ_64_regs"


@pytest.fixture(scope="module")
def composed():
    session = AdlSession()
    opened = session.adl_open(BASE_ID, BASE_DIGEST)
    assert opened["status"] == "passed", opened
    base = opened["architecture"]["handle"]
    assert session.adl_query(base, name_contains="CBEQ")["total"] == 0
    result = session.adl_compose(
        base,
        [
            {
                "fragment": FRAGMENT,
                "expected_encoding": {
                    "width": 32,
                    "mask": 0xFFE0C000,
                    "value": 0xF4C00000,
                },
            }
        ],
    )
    assert result["status"] == "passed", result
    checks = result["validation"][0]
    assert checks["model_validity"]["status"] == "passed"
    assert checks["encoding_checks"]["status"] == "passed"
    assert checks["execution_support"]["supported"]
    yield session, result["architecture"]["handle"]
    session.close()


def encode(session, handle, rt, rm, imm9):
    result = session.adl_encode(handle, INSTRUCTION, {"Rt": rt, "Rm": rm, "imm9": imm9})
    assert result["status"] == "passed", result
    expected = 0xF4C00000 | (rm << 16) | (imm9 << 5) | rt
    assert int(result["word"], 16) == expected
    return result["word"]


@pytest.mark.parametrize(
    "rt,rm,xt,xm,offset,pc",
    [
        (0, 1, 42, 42, 16, 0x1000),
        (0, 1, 42, 43, 16, 0x1000),
        (0, 1, MASK64, MASK64, -4, 0x1000),
        (0, 1, 1 << 32, 0, 16, 0x1000),
        (31, 1, 0, 0, 16, 0x1000),
        (0, 31, 0, 0, -4, 0x1000),
        (31, 31, 0, 0, -1024, 0x1000),
        (31, 1, 0, 0x1234, 16, 0x1000),
        (0, 31, 0x1234, 0, 16, 0x1000),
        (5, 5, 1 << 63, 1 << 63, 1020, 0x1000),
        (0, 1, 1, 1, 0, 0x1000),
        (0, 1, 1, 1, 16, MASK64 - 7),
        (0, 1, 1, 1, -4, 0),
        (0, 1, 0, 1, -1024, MASK64 - 3),
    ],
)
def test_branch_and_preserved_architectural_state(composed, rt, rm, xt, xm, offset, pc):
    session, handle = composed
    registers = {f"x{i}": hex(0x100 + i) for i in range(31)}
    registers["sp"] = "0x1234"
    if rt != 31:
        registers[f"x{rt}"] = hex(xt)
    if rm != 31:
        registers[f"x{rm}"] = hex(xm)
    left = 0 if rt == 31 else int(registers[f"x{rt}"], 16)
    right = 0 if rm == 31 else int(registers[f"x{rm}"], 16)
    initial = {
        "registers": {
            "X": registers,
            "NZCV": {"nzcv": "0xb"},
            "V": {"v3": "0x123456789abcdef0123456789abcdef"},
        },
        "pc": hex(pc),
    }
    word = encode(session, handle, rt, rm, (offset // 4) & 511)
    result = session.adl_execute(handle, [word], initial, trace_mode="none")
    assert result["status"] == "passed", result
    assert result["trace_state"] == []
    assert result["completed_steps"] == 1
    state = result["final_state"]
    assert int(state["pc"], 16) == (pc + (offset if left == right else 4)) & MASK64
    assert state["registers"]["X"] == [registers[f"x{i}"] for i in range(31)] + [
        registers["sp"]
    ]
    assert state["registers"]["NZCV"] == ["0xb"]
    assert state["registers"]["V"][3] == initial["registers"]["V"]["v3"]


def test_all_512_offsets_roundtrip_and_execute(composed):
    session, handle = composed
    for raw in range(512):
        word = encode(session, handle, 0, 1, raw)
        decoded = session.adl_decode(handle, [word])
        assert decoded["status"] == "passed", decoded
        assert decoded["decoded"][0]["instruction"] == INSTRUCTION
        assert decoded["decoded"][0]["operands"] == {
            "Rm": "0x1",
            "imm9": hex(raw),
            "Rt": "0x0",
        }
        offset = (raw if raw < 256 else raw - 512) * 4
        for equal in (True, False):
            initial = {
                "registers": {
                    "X": {
                        "x0": "0x8000000000000000",
                        "x1": "0x8000000000000000" if equal else "0x0",
                        "sp": "0xfeed",
                    },
                    "NZCV": {"nzcv": "0xd"},
                },
                "pc": "0x1000",
            }
            result = session.adl_execute(handle, [word], initial)
            assert result["status"] == "passed", (raw, equal, result)
            assert result["final_state"]["registers"] == {}
            assert (
                int(result["final_state"].get("pc", "0x1000"), 16)
                == (0x1000 + (offset if equal else 4)) & MASK64
            )


@pytest.mark.parametrize("rt,rm", [(0, 31), (31, 0), (31, 31), (30, 29), (5, 5)])
def test_register_field_boundaries(composed, rt, rm):
    session, handle = composed
    word = encode(session, handle, rt, rm, 511)
    decoded = session.adl_decode(handle, [word])
    assert decoded["status"] == "passed", decoded
    assert decoded["decoded"][0]["operands"] == {
        "Rm": hex(rm),
        "imm9": "0x1ff",
        "Rt": hex(rt),
    }
