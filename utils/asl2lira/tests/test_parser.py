"""Parser tests for ASLv1 (2026 ISA pack dialect)."""

from asl2lira.ast import nodes as A
from asl2lira.ast.enums import AslConstraintKind, AslGlobalStorageKind
from asl2lira.asllib.parser import parse


def first_decl(text, cls, name=None):
    f = parse(text)
    for d in f.decls:
        if isinstance(d, cls) and (name is None or d.name == name):
            return d
    raise AssertionError(f"no {cls} {name} in:\n{text}")


def stmt_expr(src):
    """Parse `func _t() => integer begin let d = <src>; end;` and return the init expr."""
    d = first_decl(
        f"""func _t() => integer
begin
    let d : integer = {src};
end;
""",
        A.FuncDecl,
        "_t",
    )
    s = d.body[0]
    assert isinstance(s, A.Decl), s
    return s.init


def stmts_of(src):
    d = first_decl(
        f"""func _t() => integer
begin
{src}
end;
""",
        A.FuncDecl,
        "_t",
    )
    return d.body


ADD_WITH_CARRY = """\
func AddWithCarry{N}(x : bits(N), y : bits(N), carry_in : bit) => (bits(N), bits(4))
begin
    let unsigned_sum : integer = UInt(x) + UInt(y) + UInt(carry_in);
    let signed_sum : integer = SInt(x) + SInt(y) + UInt(carry_in);
    let result : bits(N) = unsigned_sum[N-1:0]; // same value as signed_sum[N-1:0]
    let n : bit = result[N-1];
    let z : bit = if IsZero(result) then '1' else '0';
    let c : bit = if UInt(result) == unsigned_sum then '0' else '1';
    let v : bit = if SInt(result) == signed_sum then '0' else '1';
    return (result, n::z::c::v);
end;
"""

SHIFT_REG = """\
func ShiftReg{N}(reg : integer, shiftype : ShiftType, amount : integer) => bits(N)
begin
    var result : bits(N) = X{}(reg);
    case shiftype of
        when ShiftType_LSL => result = LSL(result, amount);
        when ShiftType_LSR => result = LSR(result, amount);
        when ShiftType_ASR => result = ASR(result, amount);
        when ShiftType_ROR => result = ROR(result, amount);
    end;
    return result;
end;
"""

ZIPQ2 = """\
__instruction A64_sve_sve_perm_quads_b_sve_int_perm_binquads_zipq2_z_zz_
    __encoding A64_sve_sve_perm_quads_b_sve_int_perm_binquads_zipq2_z_zz_
        __instruction_set A64
        __field size 22 +: 2
        __field Zm 16 +: 5
        __field H 10 +: 1
        __field Zn 5 +: 5
        __field Zd 0 +: 5
        __opcode '01000100 xx0xxxxx 11100xxx xxxxxxxx'
        __guard TRUE
        __decode
            if !IsFeatureImplemented(FEAT_SVE2p1) && !IsFeatureImplemented(FEAT_SME2p1) then
                EndOfDecode(Decode_UNDEF);
            end;
            let esize : integer{} = 8 << UInt(size);
            let n : integer = UInt(Zn);
            let m : integer = UInt(Zm);
            let d : integer = UInt(Zd);
            let part : integer = 1;

    __execute
        CheckSVEEnabled();

        let VL : integer{} = CurrentVL();
        let segments : integer = VL DIV 128;
        let elements : integer = 128 DIV esize;
        let pairs : integer = elements DIV 2;
        let operand1 : bits(VL) = Z{}(n);
        let operand2 : bits(VL) = Z{}(m);
        var result : bits(VL);

        for s = 0 to segments-1 do
            let base : integer = s * elements + part * pairs;
            for p = 0 to pairs-1 do
                result[(s * elements + 2 * p + 0)*:esize] = operand1[(base + p)*:esize];
                result[(s * elements + 2 * p + 1)*:esize] = operand2[(base + p)*:esize];
            end;
        end;

        Z{VL}(d) = result;
"""

DECODE_TREE = """\
__decode A64
    // A64
    case (31 +: 1, 29 +: 2, 25 +: 4, 0 +: 25) of
        when ('0', _, '0000', _) =>
            // reserved
            case (31 +: 1, 29 +: 2, 25 +: 4, 16 +: 9, 0 +: 16) of
                when (_, '00', _, '000000000', _) => // perm_undef
                    __field imm16 0 +: 16
                    case () of
                        when () => __encoding A64_reserved_perm_undef_UDF_only_perm_undef // UDF_only_perm_undef
                when (_, '00', _, !'000000000', _) => __UNPREDICTABLE
                when (_, !'00', _, _, _) => __UNPREDICTABLE
"""


def test_func_add_with_carry():
    d = first_decl(ADD_WITH_CARRY, A.FuncDecl, "AddWithCarry")
    assert len(d.params) == 1  # {N}
    assert d.params[0].name == "N"
    assert len(d.args) == 3
    assert d.args[0].ty.__class__.__name__ == "TBits"
    assert d.args[2].ty.__class__.__name__ == "TBit"
    assert isinstance(d.return_type, A.TTuple)
    assert len(d.return_type.items) == 2
    assert len(d.body) == 8
    ret = d.body[-1]
    assert isinstance(ret, A.Return)
    assert len(ret.exprs) == 1
    e = ret.exprs[0]
    assert isinstance(e, A.Tuple)
    assert len(e.items) == 2
    # n::z::c::v concat chain
    conc = e.items[1]
    assert isinstance(conc, A.Binop)
    assert conc.op == "BV_CONCAT"


def test_func_shift_reg():
    d = first_decl(SHIFT_REG, A.FuncDecl, "ShiftReg")
    assert len(d.body) == 3
    c = d.body[1]
    assert isinstance(c, A.Case)
    assert len(c.alts) == 4
    assert c.otherwise is None
    # first alt pattern: enum-Var -> PatSingle
    p = c.alts[0].patterns[0]
    assert isinstance(p, A.PatSingle)
    assert isinstance(p.e, A.Var)
    assert p.e.name == "ShiftType_LSL"
    # X{}(reg) accessor call
    decl = d.body[0]
    assert isinstance(decl.init, A.Call)
    assert decl.init.name == "X"
    assert decl.init.params == []
    assert decl.init.args[0].name == "reg"


def test_instruction_zipq2():
    d = first_decl(
        ZIPQ2,
        A.Instruction,
        "A64_sve_sve_perm_quads_b_sve_int_perm_binquads_zipq2_z_zz_",
    )
    assert len(d.encodings) == 1
    enc = d.encodings[0]
    assert enc.instruction_set == "A64"
    assert [(f.name, f.msb, f.width) for f in enc.fields] == [
        ("size", 22, 2),
        ("Zm", 16, 5),
        ("H", 10, 1),
        ("Zn", 5, 5),
        ("Zd", 0, 5),
    ]
    assert enc.opcode == "01000100 xx0xxxxx 11100xxx xxxxxxxx"
    # decode body: If + EndOfDecode + 5 lets
    assert len(enc.decode) == 6
    assert isinstance(enc.decode[0], A.If)
    cs = enc.decode[0].then[0]
    assert isinstance(cs, A.CallStmt)
    assert cs.name == "EndOfDecode"
    # typed let with pending constraint
    esize = enc.decode[1]
    assert isinstance(esize, A.Decl)
    assert esize.ty is not None
    assert len(esize.ty.constraints) == 1
    assert esize.ty.constraints[0].kind == AslConstraintKind.PENDING
    # execute: for loops with *: slices + setter call Z{VL}(d) = result
    ex = d.execute
    assert isinstance(ex[-1], A.Assign)
    lv = ex[-1].lv
    assert isinstance(lv, A.LCall)
    assert lv.call.name == "Z"
    assert lv.call.params[0].name == "VL"
    outer = [s for s in ex if isinstance(s, A.For)][0]
    inner = outer.body[1]
    assert isinstance(inner, A.For)
    inner_assign = inner.body[0]
    sl = inner_assign.lv.slices[0]
    assert isinstance(sl, A.SliceStar)


def test_decode_tree():
    d = first_decl(DECODE_TREE, A.DecodeTree, "A64")
    assert len(d.body) == 1
    c = d.body[0]
    assert isinstance(c, A.Case)
    assert len(c.alts) == 1
    # subject tuple of +: fields
    assert isinstance(c.subject, A.Tuple)
    f0 = c.subject.items[0]
    assert isinstance(f0, A.Binop)
    assert f0.op == "FIELD"
    # first alt: 1 tuple pattern of 4 atoms, nested case with 3 arms
    a0 = c.alts[0]
    assert len(a0.patterns) == 1
    assert isinstance(a0.patterns[0], A.PatTuple)
    assert len(a0.patterns[0].items) == 4
    nested = a0.stmts[0]
    assert isinstance(nested, A.Case)
    assert len(nested.alts) == 3
    # arm 2 has a negated mask pattern '000000000'
    pt = nested.alts[1].patterns[0]
    assert isinstance(pt, A.PatTuple)
    p = pt.items[3]
    assert isinstance(p, A.PatSingle)
    assert isinstance(p.e, A.Unop)
    assert isinstance(a0.patterns[0].items[1], A.PatAll)
    # inner arm with __field + empty-tuple case
    arm = nested.alts[0].stmts
    assert isinstance(arm[0], A.DirectiveStmt)
    assert arm[0].name == "__field"
    empty_case = arm[1]
    assert isinstance(empty_case, A.Case)
    assert len(empty_case.subject.items) == 0
    assert len(empty_case.alts[0].patterns[0].items) == 0
    assert isinstance(empty_case.alts[0].stmts[0], A.DirectiveStmt)
    assert empty_case.alts[0].stmts[0].name == "__encoding"
    assert isinstance(nested.alts[1].stmts[0], A.DirectiveStmt)
    assert nested.alts[1].stmts[0].name == "__UNPREDICTABLE"


def test_expr_concat():
    e = stmt_expr("a :: b :: c")
    assert isinstance(e, A.Binop)
    assert e.op == "BV_CONCAT"
    assert e.left.op == "BV_CONCAT"


def test_expr_call_with_params():
    e = stmt_expr("Zeros{12}")
    assert isinstance(e, A.Call)
    assert e.name == "Zeros"
    assert e.params[0].value == "12"


def test_expr_call_elided_params():
    e = stmt_expr("AddWithCarry{, '0'}(x, y, c)")
    assert isinstance(e, A.Call)
    assert len(e.params) == 1
    assert e.params[0].value == "0"


def test_expr_slice_star():
    e = stmt_expr("operand1[(base + p)*:esize]")
    assert isinstance(e, A.Slice)
    assert isinstance(e.slices[0], A.SliceStar)


def test_expr_get_array():
    e = stmt_expr("_R[[n]]")
    assert isinstance(e, A.GetArray)
    assert e.idx.name == "n"


def test_expr_in_pattern():
    e = stmt_expr("el IN {EL0, EL1}")
    assert isinstance(e, A.Pattern)
    assert len(e.pats) == 2
    assert not e.negative


def test_expr_in_negative_pattern():
    e = stmt_expr("cc IN !{CC_PASS, CC_FAIL}")
    assert isinstance(e, A.Pattern)
    assert e.negative


def test_expr_as_type():
    e = stmt_expr("x as integer{4}")
    assert isinstance(e, A.ATC)
    assert isinstance(e.ty, A.TInt)


def test_expr_record_ctor():
    e = stmt_expr("EndOfInstructionException{reason=EndReason}")
    assert isinstance(e, A.Record)
    assert e.fields[0][0] == "reason"


def test_expr_empty_record_ctor():
    e = stmt_expr("UnimplementedException{-}")
    assert isinstance(e, A.Record)
    assert e.fields == []


def test_expr_mask_pattern():
    e = stmt_expr("opc == '00x'")
    assert isinstance(e, A.Pattern)
    assert isinstance(e.pats[0], A.PatMask)


def test_expr_cmp_chain_nested_parens():
    e = stmt_expr("(el IN {EL0, EL1} || ELIsInHost(el))")
    # v1: parens around a single expr make a 1-tuple
    assert isinstance(e, A.Tuple)
    inner = e.items[0]
    assert isinstance(inner, A.Binop)
    assert inner.op == "BOR"


def test_expr_int_constraint_range():
    e = stmt_expr("x")
    assert isinstance(e, A.Var)
    d = first_decl(
        """func _t() => integer
begin
    let a : integer{30, 34} = 1;
end;""",
        A.FuncDecl,
        "_t",
    )
    ty = d.body[0].ty
    assert len(ty.constraints) == 2
    assert ty.constraints[0].kind == "exact"


def test_stmt_tuple_decl_item():
    ss = stmts_of("""    let (a, b) : (integer, integer) = (1, 2);""")
    s = ss[0]
    assert isinstance(s, A.Decl)
    assert s.names == ["a", "b"]


def test_stmt_tuple_decl_item_with_discard():
    ss = stmts_of("""    let (result, -) = AddWithCarry(x, y, c);""")
    s = ss[0]
    assert s.names == ["result", None]


def test_stmt_multi_var_decl():
    ss = stmts_of("""    var a, b : bits(64);""")
    s = ss[0]
    assert isinstance(s, A.Decl)
    assert s.kind == AslGlobalStorageKind.VAR
    assert s.names == ["a", "b"]
    assert s.init is None


def test_stmt_setter_call_assign():
    ss = stmts_of("""    Z{VL}(d) = result;""")
    s = ss[0]
    assert isinstance(s, A.Assign)
    assert isinstance(s.lv, A.LCall)


def test_stmt_if_end_block():
    ss = stmts_of("""    if sub_op then
        operand2 = NOT(operand2);
        carry_in = '1';
    else
        carry_in = '0';
    end;""")
    s = ss[0]
    assert isinstance(s, A.If)
    assert len(s.then) == 2
    assert len(s.else_) == 1


def test_stmt_case_where():
    ss = stmts_of("""    case n of
        when '0', '1' where cond => r = '1';
        otherwise => r = '0';
    end;""")
    s = ss[0]
    assert isinstance(s, A.Case)
    assert len(s.alts[0].patterns) == 2
    assert s.alts[0].where is not None
    assert s.otherwise is not None


def test_stmt_throw_record():
    ss = stmts_of("""    throw UnimplementedException{-};""")
    s = ss[0]
    assert isinstance(s, A.Throw)
    assert isinstance(s.e, A.Record)


def test_stmt_while_looplimit():
    ss = stmts_of("""    while i < n looplimit 100 do
        i = i + 1;
    end;""")
    s = ss[0]
    assert isinstance(s, A.While)
    assert s.limit is not None


def test_top_decl_constant():
    d = first_decl("""constant EL3 : bits(2) = '11';""", A.GlobalStorage, "EL3")
    assert d.kind == AslGlobalStorageKind.CONSTANT
    assert isinstance(d.init, A.Literal)


def test_top_decl_type_enum():
    d = first_decl(
        """type ShiftType of enumeration {ShiftType_LSL, ShiftType_LSR};""",
        A.TypeDecl,
        "ShiftType",
    )
    assert isinstance(d.ty, A.TEnum)
    assert d.ty.items == ["ShiftType_LSL", "ShiftType_LSR"]


def test_top_decl_accessor():
    src = """\
accessor TRBSR_EL(el : bits(2)) <=> value : TRBSRType
begin
    getter
        return TRBSR_EL1();
    end;
    setter
        TRBSR_EL1() = value;
        return;
    end;
end;
"""
    d = first_decl(src, A.AccessorDecl, "TRBSR_EL")
    assert len(d.args) == 1
    assert d.setter_arg == "value"
    assert d.getter is not None
    assert d.setter is not None


def test_top_decl_impdef_func():
    d = first_decl(
        """impdef func TraceUnitFlush()
begin
    return;
end;""",
        A.FuncDecl,
        "TraceUnitFlush",
    )
    assert d.override == "impdef"
    assert d.return_type is None
