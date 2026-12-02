import pytest

from utils.adl import fragment_schema, parse_arch, parse_fragment
from utils.adl.native_schema import NativeSchemaError


def test_native_documents(base_data, fragment_data, to_yaml):
    assert fragment_schema()["properties"]["instructions"]["maxItems"] == 1
    assert parse_arch(to_yaml(base_data)).register_files[0].name == "X"
    instructions, snippets, operations = parse_fragment(to_yaml(fragment_data))
    assert instructions[0].encoding.encode == snippets[0].name
    assert operations == []


def test_malformed_native_statements_have_a_validation_error(
    base_data, fragment_data, to_yaml
):
    fragment_data["instructions"][0]["semantic"] = "1 32 = const 1;"
    with pytest.raises(NativeSchemaError) as error:
        parse_fragment(to_yaml(fragment_data))
    assert error.value.location == "fragment.instructions[0].semantic"
    with pytest.raises(ValueError, match="invalid architecture"):
        parse_arch(to_yaml({**base_data, **fragment_data}))


@pytest.mark.parametrize("names", [[""], ["a", "a"]])
def test_bad_operand_names_are_rejected_on_both_paths(
    base_data, fragment_data, names, to_yaml
):
    fragment_data["instructions"][0].update(
        operand_names=names, operand_sizes=[1] * len(names)
    )
    with pytest.raises(NativeSchemaError) as error:
        parse_fragment(to_yaml(fragment_data))
    assert error.value.location.endswith(".operand_names")
    with pytest.raises(ValueError, match="operand names"):
        parse_arch(to_yaml({**base_data, **fragment_data}))


def test_duplicate_registers_and_float_operations_are_rejected(base_data, to_yaml):
    registers = base_data["register_files"][0]["regs"]
    registers.append(registers[0].copy())
    with pytest.raises(ValueError):
        parse_arch(to_yaml(base_data))
    registers.pop()
    fop = dict(
        name="float_add", attributes=[], semantic_base="fadd", inputs=[], outputs=[]
    )
    base_data["float_operations"] = [fop, fop.copy()]
    with pytest.raises(ValueError, match="float_operations"):
        parse_arch(to_yaml(base_data))


@pytest.mark.parametrize(
    "alias", ["alias.MISSING@0+32", "alias.W@0+16", "alias.W@1+32", "alias.X@0+64"]
)
def test_invalid_aliases_fail_on_load(base_data, alias, to_yaml):
    base_data["register_files"][0]["attributes"] = [alias]
    with pytest.raises(ValueError, match="alias"):
        parse_arch(to_yaml(base_data))


def test_valid_alias_can_precede_or_follow_its_owner(base_data, to_yaml):
    base_data["register_files"][0]["attributes"] = ["alias.W@0+32"]
    for _ in range(2):
        assert parse_arch(to_yaml(base_data)).name == "Test"
        base_data["register_files"].reverse()


@pytest.mark.parametrize("value", [{}, ""])
def test_architecture_collection_must_be_a_sequence(base_data, value, to_yaml):
    base_data["system_registers"] = value
    with pytest.raises(NativeSchemaError) as error:
        parse_arch(to_yaml(base_data))
    assert error.value.location == "architecture.system_registers"


def test_architecture_preserves_table_scalars_for_lookup_validation(base_data, to_yaml):
    values = [True, "255", 256, -1, 0.5, None]
    base_data["tables_int"] = [dict(name="tiny", attributes=[], values=values)]
    parsed = parse_arch(to_yaml(base_data)).tables_int[0].values
    assert parsed == values
    assert parsed[0] is True


@pytest.mark.parametrize("values,suffix", [("255", ""), ([{}], "[0]"), ([[]], "[0]")])
def test_architecture_table_values_must_be_a_list_of_scalars(
    base_data, values, suffix, to_yaml
):
    base_data["tables_int"] = [dict(name="tiny", attributes=[], values=values)]
    with pytest.raises(NativeSchemaError) as error:
        parse_arch(to_yaml(base_data))
    assert error.value.location == f"architecture.tables_int[0].values{suffix}"


def test_architecture_statements_require_text(base_data, fragment_data, to_yaml):
    fragment_data["instructions"][0]["semantic"] = {"stmts": {}}
    with pytest.raises(NativeSchemaError) as error:
        parse_arch(to_yaml({**base_data, **fragment_data}))
    assert error.value.location == "architecture.instructions[0].semantic"


def test_architecture_operation_signature_must_match_native_operation(
    base_data, to_yaml
):
    op = dict(
        name="add32", attributes=[], inputs=[32, 32], outputs=[8], semantic_base="add"
    )
    base_data["operations"] = [op]
    with pytest.raises(ValueError, match="invalid operation signature: add32"):
        parse_arch(to_yaml(base_data))
    op["outputs"] = [32]
    assert parse_arch(to_yaml(base_data)).operations[0].outputs == [32]


def test_fragment_encoding_size_must_be_an_integer(fragment_data, to_yaml):
    fragment_data["instructions"][0]["encoding"]["encoded_size"] = "32"
    with pytest.raises(NativeSchemaError) as error:
        parse_fragment(to_yaml(fragment_data))
    assert error.value.location == "fragment.instructions[0].encoding.encoded_size"


def test_fragment_list_bounds_are_checked_before_elements(fragment_data, to_yaml):
    fragment_data["snippets"] = [None] * 129
    with pytest.raises(NativeSchemaError) as error:
        parse_fragment(to_yaml(fragment_data))
    assert error.value.location == "fragment.snippets"


def test_fragment_statement_budget_is_checked_before_parsing(fragment_data, to_yaml):
    fragment_data["instructions"][0]["semantic"] = "invalid statement;" * 4097
    with pytest.raises(ValueError, match="too many native statements"):
        parse_fragment(to_yaml(fragment_data))
