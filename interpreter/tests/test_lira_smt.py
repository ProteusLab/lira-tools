import pytest

from lira.arch import (
    Instruction,
    InstructionEncoding,
    Operation,
    Register,
    RegisterFile,
    Snippet,
    TableInt,
)
from lira.ir import Shape, Statement, StatementSeq
from lira.ir_builder import ArchBuilder

from interpreter import Machine

z3 = pytest.importorskip("z3")

from interpreter.lira_smt import (
    OutOfScope,
    Raised,
    SymMachine,
    concrete_step,
    in_scope,
    operand_terms,
)

SCALAR = Shape(1, None)


@pytest.fixture
def arch():
    builder = ArchBuilder("AArch64")
    builder.add_register_file(
        RegisterFile("X", [], Shape(64, None), [Register(f"X{i}") for i in range(32)])
    )
    builder.add_register_file(RegisterFile("NZCV", [], Shape(4, None), [Register("F")]))
    builder.add_operation(Operation("add64", [], [64, 64], [64], semantic_base="add"))
    builder.add_snippet(
        Snippet(
            "enabled",
            StatementSeq(
                [
                    Statement(SCALAR, ["g"], [1], "input", "1", []),
                    Statement(SCALAR, [], [], "output", "0", ["g"]),
                ]
            ),
        )
    )
    return builder.build()


def instruction(name, fields, statements, constraint=""):
    return Instruction(
        name=name,
        attributes=[],
        operand_sizes=[width for _, width in fields],
        operand_names=[field for field, _ in fields],
        encoding=InstructionEncoding(32, 0, 0, [], "", "", constraint),
        semantic=StatementSeq(statements),
    )


def assert_equivalent(actual, expected):
    solver = z3.Solver()
    solver.add(actual != expected)
    assert solver.check() == z3.unsat


def test_register_update_and_operand_constraint(arch):
    ins = instruction(
        "INC",
        [("Rd", 5), ("enable", 1)],
        [
            Statement(SCALAR, ["rd"], [5], "input", "0", []),
            Statement(SCALAR, ["x"], [64], "read", "X", ["rd"]),
            Statement(SCALAR, ["one"], [64], "const", "1", []),
            Statement(SCALAR, ["sum"], [64], "op", "add64", ["x", "one"]),
            Statement(SCALAR, [], [], "write", "X", ["rd", "sum"]),
        ],
        constraint="enabled",
    )
    machine = SymMachine(arch)
    operands = operand_terms(ins, {"Rd": 31})
    assert in_scope(ins)
    assert_equivalent(machine.operand_constraint(ins, operands), operands[1] == 1)
    machine.execute(ins, operands)
    new_sp = machine.written()["SP"]
    assert_equivalent(new_sp, machine.inputs["SP"] + 1)

    concrete = Machine(arch)
    concrete.regs["X"][31] = (1 << 64) - 1
    concrete.execute(ins, [31, 1])
    after_wrap = z3.substitute(
        new_sp, (machine.inputs["SP"], z3.BitVecVal((1 << 64) - 1, 64))
    )
    assert z3.simplify(after_wrap).as_long() == concrete.regs["X"][31] == 0

    with pytest.raises(OutOfScope, match="constant"):
        SymMachine(arch).execute(ins, operand_terms(ins, {}))


def test_conditional_store_load_and_branch(arch):
    ins = instruction(
        "STORE_BRANCH",
        [("guard", 1), ("addr", 64), ("data", 16)],
        [
            Statement(SCALAR, ["g"], [1], "input", "0", []),
            Statement(SCALAR, ["a"], [64], "input", "1", []),
            Statement(SCALAR, ["v"], [16], "input", "2", []),
            Statement(SCALAR, [], [], "cond_env", "mem_write_16", ["g", "a", "v"]),
            Statement(SCALAR, [], [], "cond_env", "pc_write", ["g", "a"]),
            Statement(SCALAR, ["init"], [16], "const", "0", []),
            Statement(
                SCALAR, ["read"], [16], "cond_env", "mem_read_16", ["g", "a", "init"]
            ),
            Statement(SCALAR, [], [], "output", "0", ["read"]),
        ],
    )
    machine = SymMachine(arch)
    guard, addr, data = operand_terms(ins, {})
    assert in_scope(ins)
    assert z3.is_true(machine.operand_constraint(ins, [guard, addr, data]))
    [[read]] = machine.run(ins.semantic, [[guard], [addr], [data]])
    enabled = guard == 1
    assert_equivalent(read, z3.If(enabled, data, 0))
    assert_equivalent(machine.next_pc, z3.If(enabled, addr, machine.inputs["PC"] + 4))
    (write,) = machine.writes
    assert_equivalent(write.guard, enabled)
    assert_equivalent(write.addr, addr)
    assert_equivalent(write.value, data)
    initial = machine.inputs["MEM"]
    stored = z3.Store(initial, addr, z3.Extract(7, 0, data))
    stored = z3.Store(stored, addr + 1, z3.Extract(15, 8, data))
    assert_equivalent(machine.mem, z3.If(enabled, stored, initial))

    # The two bytes straddle the end of the 64-bit address space.
    last = (1 << 64) - 1
    registers = [0] * 32
    for take, next_pc, written in [(0, 4, {}), (1, last, {last: 0xCD, 0: 0xAB})]:
        assert concrete_step(
            arch, ins, [take, last, 0xABCD], registers, 0, 0, lambda addr: 0
        ) == (registers, 0, next_pc, written)


def test_guarded_exception_order_and_immediate(arch):
    ins = instruction(
        "CHECK_AND_TRAP",
        [("guard", 1), ("addr", 64), ("imm", 16)],
        [
            Statement(SCALAR, ["g"], [1], "input", "0", []),
            Statement(SCALAR, ["a"], [64], "input", "1", []),
            Statement(SCALAR, ["imm"], [16], "input", "2", []),
            Statement(SCALAR, ["size"], [8], "const", "4", []),
            Statement(SCALAR, ["exclusive"], [1], "const", "1", []),
            Statement(
                SCALAR,
                [],
                [],
                "cond_env",
                "check_alignment",
                ["g", "a", "size", "exclusive"],
            ),
            Statement(SCALAR, [], [], "cond_env", "supervisor_call", ["g", "imm"]),
        ],
    )
    machine = SymMachine(arch)
    guard, addr, imm = operand_terms(ins, {})
    machine.execute(ins, [guard, addr, imm])
    alignment, svc = machine.exceptions
    assert alignment.kind == "alignment"
    assert alignment.imm is None
    assert_equivalent(alignment.cond, z3.And(guard == 1, z3.Extract(1, 0, addr) != 0))
    assert svc.kind == "svc"
    assert_equivalent(svc.cond, guard == 1)
    assert_equivalent(svc.imm, imm)

    for address, expected in [(1, ("alignment", None)), (4, ("svc", 7))]:
        result = concrete_step(arch, ins, [1, address, 7], [0] * 32, 0, 0, lambda a: 0)
        assert isinstance(result, Raised)
        assert (result.kind, result.imm) == expected


@pytest.mark.parametrize("kind,spec", [("fop", "fadd"), ("env", "unmodeled_hook")])
def test_unsupported_semantics(arch, kind, spec):
    ins = instruction("UNSUPPORTED", [], [Statement(SCALAR, [], [], kind, spec, [])])
    assert not in_scope(ins)
    with pytest.raises(OutOfScope):
        SymMachine(arch).execute(ins, [])


@pytest.mark.parametrize(
    "base,arguments,result_width",
    [
        ("add_overflow", [0x7F, 1], 1),
        ("sub_overflow", [0x80, 1], 1),
        ("asr", [0x80, 8], 8),
        ("ror", [0x81, 9], 8),
        ("div_s", [0x80, 0xFF, 0], 8),
        ("div_u", [0xFF, 0, 0xAB], 8),
        ("rem_s", [0xF9, 3], 8),
        ("clz", [0], 8),
        ("ctz", [0x80], 8),
    ],
)
def test_integer_operations_match_reference(arch, base, arguments, result_width):
    op = Operation(base, [], [8] * len(arguments), [result_width], semantic_base=base)
    terms = [z3.BitVec(f"arg{i}", 8) for i in range(len(arguments))]
    [term] = SymMachine(arch).run_op(op, terms)
    substitution = [(t, z3.BitVecVal(v, 8)) for t, v in zip(terms, arguments)]
    result = z3.simplify(z3.substitute(term, *substitution)).as_long()
    assert [result] == Machine(arch).run_op(op, arguments)


def test_gather_with_narrow_index(arch):
    seq = StatementSeq(
        [
            Statement(Shape(4, None), ["items"], [8], "input", "0", []),
            Statement(SCALAR, ["index"], [1], "input", "1", []),
            Statement(SCALAR, ["default"], [8], "const", "99", []),
            Statement(
                SCALAR, ["value"], [8], "gather", "", ["items", "index", "default"]
            ),
            Statement(SCALAR, [], [], "output", "0", ["value"]),
        ]
    )
    values = [11, 22, 33, 44]
    index = z3.BitVec("index", 1)
    [[value]] = SymMachine(arch).run(
        seq, [[z3.BitVecVal(v, 8) for v in values], [index]]
    )
    assert_equivalent(
        value, z3.If(index == 0, z3.BitVecVal(11, 8), z3.BitVecVal(22, 8))
    )


def test_table_with_narrow_index(arch):
    arch.tables_int.append(TableInt("items", [], [11, 22, 33, 44]))
    op = Operation("lookup", [], [1], [8], semantic_table="items")
    index = z3.BitVec("index", 1)
    [value] = SymMachine(arch).run_op(op, [index])
    assert_equivalent(
        value, z3.If(index == 0, z3.BitVecVal(11, 8), z3.BitVecVal(22, 8))
    )
