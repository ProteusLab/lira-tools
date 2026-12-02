"""Authoring workflows: find examples, inspect dependencies, explain and try helpers."""

from __future__ import annotations

import sys
from io import StringIO
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from ruamel.yaml import YAML

from utils.mcp import AdlSession

BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()


def _text(data):
    output = StringIO()
    YAML().dump(data, output)
    return output.getvalue()


def _op(name, inputs, outputs, **implementation):
    return dict(
        name=name, attributes=[], inputs=inputs, outputs=outputs, **implementation
    )


def _snippet(name, seq):
    return {"name": name, "seq": seq}


def _architecture_text():
    data = YAML(typ="safe").load(BASE)
    data["operations"] += [
        _op("extend_zero_6_to_64", [6], [64], semantic_base="extend_zero"),
        _op("pair_64", [1, 6, 6], [64, 64], semantic_func="pair_body"),
        _op("via_pair", [1, 6, 6], [64, 64], semantic_func="via_body"),
        _op("table_lookup", [2], [8], semantic_table="small_table"),
        _op("stateful", [5, 64], [], semantic_func="write_body"),
        _op("loop", [64], [64], semantic_func="loop_body"),
        _op("unused_first", [64, 64], [64], semantic_func="second_only"),
    ]
    data["tables_int"] = [
        {"name": "small_table", "attributes": [], "values": [7, 11, 13, 17]}
    ]
    data["environment_functions"] = [
        {
            "name": "memory_read",
            "attributes": ["mem.read"],
            "inputs": [64],
            "outputs": [64],
        }
    ]
    data["snippets"] += [
        _snippet(
            "pair_body",
            """
1 1 n = input 0;
1 6 first = input 1;
1 6 second = input 2;
1 64 a = op extend_zero_6_to_64 first;
1 64 b = op extend_zero_6_to_64 second;
1 = output 0 a;
1 = output 1 b;
""",
        ),
        _snippet(
            "via_body",
            """
1 1 n = input 0;
1 6 a = input 1;
1 6 b = input 2;
1 64 x 64 y = op pair_64 n a b;
1 = output 0 x;
1 = output 1 y;
""",
        ),
        _snippet(
            "write_body",
            "1 5 i = input 0;\n1 64 value = input 1;\n1 = write X i value;",
        ),
        _snippet(
            "read_body", "1 5 i = input 0;\n1 64 value = read X i;\n1 = output 0 value;"
        ),
        _snippet(
            "memory_body",
            "1 64 address = input 0;\n1 64 value = env memory_read address;\n1 = output 0 value;",
        ),
        _snippet(
            "conditional_memory",
            "1 1 c = input 0;\n1 64 address = input 1;\n1 64 fallback = const 9;\n1 64 value = cond_env memory_read c address fallback;\n1 = output 0 value;",
        ),
        _snippet(
            "loop_body", "1 64 a = input 0;\n1 64 b = op loop a;\n1 = output 0 b;"
        ),
        _snippet("second_only", "1 64 value = input 1;\n1 = output 0 value;"),
        _snippet("constant_body", "1 8 value = const 42;\n1 = output 0 value;"),
        _snippet(
            "bad_width", "1 64 a = input 0;\n1 32 b = op add_64 a a;\n1 = output 0 b;"
        ),
        _snippet("vector_body", "2 8 value = const 1;\n2 = output 0 value;"),
        _snippet(
            "other_dynamic", "1 32 value = dyn_const unknown;\n1 = output 0 value;"
        ),
    ]
    prototype = data["instructions"][0]
    for name, operation, value in [
        ("MAP_FIELDS", "pair_64", 0x92000000),
        ("INDIRECT_MAP", "via_pair", 0x93000000),
    ]:
        data["instructions"].append(
            {
                "name": name,
                "attributes": ["example.mapping"],
                "operand_names": ["N", "immr", "imms"],
                "operand_sizes": [1, 6, 6],
                "encoding": {**prototype["encoding"], "const_encoding_part": value},
                "semantic": f"1 1 n = input 0;\n1 6 r = input 1;\n1 6 s = input 2;\n1 64 a 64 b = op {operation} n s r;\n",
            }
        )
    return _text(data)


@pytest.fixture
def architecture():
    session = AdlSession()
    loaded = session.adl_load(_architecture_text())
    assert loaded["status"] == "passed", loaded
    yield session, loaded["architecture"]["handle"]
    session.close()


def ref(kind, name):
    return {"kind": kind, "name": name}


def test_summary_rejects_malformed_defaults_for_entity_arguments(architecture):
    session, handle = architecture
    for arguments in (
        {"expand_dependencies": None},
        {"include_definition": 0},
        {"offset": False},
        {"limit": 50.0},
        {"transitive": 1},
    ):
        result = session.adl_query(handle, view="summary", **arguments)
        assert result["status"] == "failed"
        assert result["diagnostics"][0]["location"] == "view"


def test_search_examples_by_signature_attributes_and_helper_use(architecture):
    session, handle = architecture
    helpers = session.adl_query(handle, "operation", inputs=[1, 6, 6], outputs=[64, 64])
    assert [item["name"] for item in helpers["items"]] == ["pair_64", "via_pair"]
    direct = session.adl_query(
        handle, uses=ref("operation", "pair_64"), transitive=False
    )
    assert [item["name"] for item in direct["items"]] == ["MAP_FIELDS"]
    examples = session.adl_query(
        handle,
        uses=ref("operation", "pair_64"),
        attributes=["example.mapping"],
        limit=1,
    )
    assert examples["total"] == 2 and examples["next_offset"] == 1
    second = session.adl_query(
        handle, uses=ref("operation", "pair_64"), offset=1, limit=1
    )
    assert second["items"][0]["name"] == "MAP_FIELDS"
    assert (
        session.adl_query(handle, name_contains="indirect")["items"][0]["name"]
        == "INDIRECT_MAP"
    )
    assert session.adl_query(handle, attributes=["absent"])["items"] == []
    assert (
        session.adl_query(handle, "snippet", inputs=[], outputs=[8])["items"][0]["name"]
        == "constant_body"
    )


def test_definition_is_native_and_results_do_not_mutate_artifacts(architecture):
    session, handle = architecture
    definition = session.adl_query(
        handle, "operation", name="pair_64", include_definition=True
    )["items"][0]
    parsed = YAML(typ="safe").load(definition["definition"])
    assert parsed["semantic_func"] == "pair_body" and parsed["outputs"] == [64, 64]
    definition["signatures"][0]["inputs"][0] = 99
    definition["attributes"].append("unwanted")
    again = session.adl_query(handle, "operation", name="pair_64")["items"][0]
    assert again["signatures"][0]["inputs"] == [1, 6, 6]
    assert again["attributes"] == [] and "definition" not in again
    snapshot = session.adl_artifacts()
    session.adl_query(handle, "snippet", include_definition=True)
    assert session.adl_artifacts() == snapshot


def test_dependency_closure_reverse_callers_missing_definitions_and_cycles(
    architecture,
):
    session, handle = architecture
    closure = session.adl_dependencies(handle, ref("instruction", "INDIRECT_MAP"))
    entries = {(item["kind"], item["name"]): item for item in closure["items"]}
    assert entries[("snippet", "via_body")]["distance"] == 2
    assert entries[("operation", "pair_64")]["distance"] == 3
    assert entries[("operation", "extend_zero_6_to_64")]["distance"] == 5
    assert any(not item["exists"] for item in closure["items"])
    missing = session.adl_dependencies(
        handle, ref("operation", "add_with_carry_64"), direction="callers"
    )
    assert missing["items"][0]["name"] == "ADD_64_addsub_imm"
    callers = session.adl_dependencies(
        handle, ref("operation", "pair_64"), direction="callers"
    )
    assert {item["name"] for item in callers["items"]} >= {
        "MAP_FIELDS",
        "INDIRECT_MAP",
        "via_body",
        "via_pair",
    }
    loop = session.adl_dependencies(handle, ref("operation", "loop"))
    assert loop["total"] == 1 and loop["items"][0]["name"] == "loop_body"
    table = session.adl_dependencies(handle, ref("operation", "table_lookup"))
    assert table["items"][0]["kind"] == "table"
    assert table["items"][0]["via"][0]["relation"] == "semantic_table"


def test_native_alias_statement_connects_snippets_to_callers(architecture):
    session, _ = architecture
    data = YAML(typ="safe").load(BASE)
    data["snippets"] += [
        _snippet("constant_body", "1 8 value = const 42;\n1 = output 0 value;"),
        _snippet(
            "alias_body",
            "1 8 value = alias constant_body;\n1 8 missing = alias missing_alias;",
        ),
    ]
    caller = ref("instruction", data["instructions"][0]["name"])
    data["instructions"][0]["semantic"] = "1 = alias alias_body;"
    handle = session.adl_load(_text(data))["architecture"]["handle"]

    direct = session.adl_dependencies(handle, caller, transitive=False)
    aliases = [item for item in direct["items"] if item["name"] == "alias_body"]
    assert aliases == [
        {
            **ref("snippet", "alias_body"),
            "exists": True,
            "distance": 1,
            "via": [
                {
                    "source": caller,
                    "target": ref("snippet", "alias_body"),
                    "location": f"instruction.{caller['name']}.semantic.statement[0]",
                    "relation": "alias",
                }
            ],
        }
    ]
    callers = session.adl_dependencies(
        handle, ref("snippet", "constant_body"), direction="callers"
    )
    assert [(item["name"], item["distance"]) for item in callers["items"]] == [
        (caller["name"], 2),
        ("alias_body", 1),
    ]
    matches = session.adl_query(handle, uses=ref("snippet", "missing_alias"))
    assert [item["name"] for item in matches["items"]] == [caller["name"]]


def test_all_declared_decode_references_are_discoverable(architecture):
    session, _ = architecture
    data = YAML(typ="safe").load(BASE)
    instruction = data["instructions"][0]
    decode = instruction["encoding"]["decode"]
    first_extra = len(decode)
    assert first_extra == len(instruction["operand_sizes"])
    decode.extend(("extra_decode", "missing_decode"))
    data["snippets"].append(
        _snippet(
            "extra_decode",
            "1 32 word = input 0;\n1 8 value = const 0;\n1 = output 0 value;",
        )
    )
    handle = session.adl_load(_text(data))["architecture"]["handle"]
    caller = ref("instruction", instruction["name"])

    forward = session.adl_dependencies(handle, caller, transitive=False)
    refs = {item["name"]: item for item in forward["items"]}
    assert refs["extra_decode"]["exists"]
    assert not refs["missing_decode"]["exists"]
    reverse = session.adl_dependencies(
        handle, ref("snippet", "missing_decode"), direction="callers", limit=1
    )
    assert reverse["total"] == 1 and reverse["next_offset"] is None
    assert reverse["items"][0]["via"][0]["relation"] == f"decode[{first_extra + 1}]"
    definition = session.adl_query(handle, "snippet", name="extra_decode")["items"][0]
    assert [
        (sig["inputs"], sig["outputs"], sig["source"])
        for sig in definition["signatures"]
    ] == [([32], [8], "body")]


def test_explain_call_preserves_reordered_arguments_and_multi_outputs(architecture):
    session, handle = architecture
    result = session.adl_explain_call(
        handle, ref("instruction", "MAP_FIELDS"), ref("operation", "pair_64")
    )
    assert result["total"] == 1 and result["callee_exists"]
    call = result["items"][0]
    assert [argument["origin"]["name"] for argument in call["arguments"]] == [
        "N",
        "imms",
        "immr",
    ]
    assert [argument["width"] for argument in call["arguments"]] == [1, 6, 6]
    assert [port["width"] for port in call["results"]] == [64, 64]
    assert call["location"] == "instruction.MAP_FIELDS.semantic.statement[3]"
    nested = session.adl_explain_call(
        handle, ref("snippet", "via_body"), ref("operation", "pair_64")
    )
    assert [a["origin"]["index"] for a in nested["items"][0]["arguments"]] == [0, 1, 2]
    conditional = session.adl_explain_call(
        handle, ref("snippet", "conditional_memory"), ref("environment", "memory_read")
    )["items"][0]
    assert conditional["condition"] == "c"
    assert [argument["value"] for argument in conditional["arguments"]] == ["address"]


def test_evaluate_scalar_multi_output_tables_constants_and_native_encoder(architecture):
    session, handle = architecture
    pair = session.adl_evaluate(handle, ref("operation", "via_pair"), [1, 7, 3])
    assert pair["status"] == "passed", pair
    assert pair["outputs"] == ["0x7", "0x3"] and pair["statements_executed"] > 0
    assert (
        session.adl_evaluate(handle, ref("snippet", "pair_body"), [1, 7, 3])["outputs"]
        == pair["outputs"]
    )
    assert session.adl_evaluate(handle, ref("operation", "table_lookup"), [3])[
        "outputs"
    ] == ["0x11"]
    assert session.adl_evaluate(handle, ref("snippet", "constant_body"), [])[
        "outputs"
    ] == ["0x2a"]
    assert session.adl_evaluate(handle, ref("snippet", "second_only"), [0, 7])[
        "outputs"
    ] == ["0x7"]
    encoded = session.adl_evaluate(
        handle, ref("snippet", "encode_16w5_5w5_0w5"), [2, 1, 0], enc_base="0x00200000"
    )
    assert encoded["outputs"] == ["0x220020"]
    assert session.adl_evaluate(
        handle, ref("snippet", "decode_field_16_5"), encoded["outputs"]
    )["outputs"] == ["0x2"]
    assert session.adl_artifacts()["usage"]["artifacts"] == 1


@pytest.mark.parametrize(
    "target,inputs,code",
    [
        (ref("operation", "stateful"), [0, 99], "unsupported_effect"),
        (ref("snippet", "read_body"), [0], "unsupported_effect"),
        (ref("snippet", "memory_body"), [0], "unsupported_effect"),
        (ref("snippet", "vector_body"), [], "unsupported_shape"),
        (ref("operation", "loop"), [0], "helper_cycle"),
        (ref("snippet", "bad_width"), [1], "width"),
        (ref("snippet", "other_dynamic"), [], "unsupported_constant"),
        (ref("operation", "pair_64"), [1, 64, 0], "value"),
        (ref("operation", "pair_64"), [1, 0], "signature"),
        (ref("operation", "missing"), [], "reference"),
        (ref("instruction", "MAP_FIELDS"), [], "argument"),
    ],
)
def test_invalid_or_effectful_helpers_are_rejected_without_state(
    architecture, target, inputs, code
):
    session, handle = architecture
    before = session.adl_export(handle)
    result = session.adl_evaluate(handle, target, inputs)
    assert result["status"] in ("failed", "unsupported"), result
    assert any(d["code"] == code for d in result["diagnostics"]), result
    assert session.adl_export(handle) == before


def test_invalid_queries_and_expired_handles_have_actionable_diagnostics(architecture):
    session, handle = architecture
    for kwargs in [
        {"kind": "unknown"},
        {"limit": 0},
        {"offset": True},
        {"inputs": [False]},
        {"uses": {"name": "pair_64"}},
        {"transitive": 1},
    ]:
        assert (
            session.adl_query(handle, **kwargs)["diagnostics"][0]["code"] == "argument"
        )
    assert (
        session.adl_evaluate(handle, ref("snippet", "encode_16w5_5w5_0w5"), [0, 0, 0])[
            "diagnostics"
        ][0]["location"]
        == "enc_base"
    )
    assert (
        session.adl_evaluate(handle, ref("operation", "add_64"), [True, 0])[
            "diagnostics"
        ][0]["location"]
        == "inputs[0]"
    )
    assert (
        session.adl_dependencies(handle, ref("operation", "add_64"), direction="wrong")[
            "diagnostics"
        ][0]["location"]
        == "direction"
    )
    session.adl_release(handle)
    for result in [
        session.adl_query(handle),
        session.adl_dependencies(handle, ref("operation", "add_64")),
        session.adl_evaluate(handle, ref("operation", "add_64"), [0, 0]),
    ]:
        assert result["diagnostics"][0]["code"] == "handle"


def test_ambiguous_snippet_requires_an_explicit_owning_operation():
    data = YAML(typ="safe").load(BASE)
    data["operations"] += [
        _op("owner_8", [8], [8], semantic_func="shared_body"),
        _op("owner_16", [16], [8], semantic_func="shared_body"),
    ]
    data["snippets"].append(
        _snippet("shared_body", "1 8 x = input 0;\n1 = output 0 x;")
    )
    session = AdlSession()
    handle = session.adl_load(_text(data))["architecture"]["handle"]
    signatures = session.adl_query(handle, "snippet", name="shared_body")["items"][0][
        "signatures"
    ]
    assert {tuple(item["inputs"]) for item in signatures} == {(8,), (16,)}
    ambiguous = session.adl_evaluate(handle, ref("snippet", "shared_body"), [1])
    assert ambiguous["status"] == "failed"
    assert "ambiguous" in ambiguous["diagnostics"][0]["message"]
    assert session.adl_evaluate(handle, ref("operation", "owner_8"), [1])[
        "outputs"
    ] == ["0x1"]
    assert (
        session.adl_evaluate(handle, ref("operation", "owner_16"), [1])["status"]
        == "failed"
    )


def test_evaluation_statement_budget_is_enforced(architecture, monkeypatch):
    from utils.adl import evaluation

    session, handle = architecture
    monkeypatch.setattr(evaluation, "MAX_STATEMENTS", 3)
    result = session.adl_evaluate(handle, ref("operation", "via_pair"), [1, 7, 3])
    assert result["status"] == "failed"
    assert "statement execution limit" in result["diagnostics"][0]["message"]


@pytest.mark.parametrize("depth", [64, 65])
@pytest.mark.parametrize("shared", [False, True])
def test_evaluation_helper_depth_boundary(depth, shared):
    data = YAML(typ="safe").load(BASE)
    for n in range(depth):
        data["operations"].append(
            _op(f"deep_{n}", [64], [64], semantic_func=f"deep_body_{n}")
        )
        body = "1 64 x = input 0;\n"
        if shared and n == 0:
            body += f"1 64 shortcut = op deep_{depth - 2} x;\n"
        if n + 1 < depth:
            body += f"1 64 y = op deep_{n + 1} x;\n1 = output 0 y;"
        else:
            body += "1 = output 0 x;"
        data["snippets"].append(_snippet(f"deep_body_{n}", body))
    session = AdlSession()
    handle = session.adl_load(_text(data))["architecture"]["handle"]
    result = session.adl_evaluate(handle, ref("operation", "deep_0"), [7])
    if depth == 64:
        assert result["status"] == "passed" and result["outputs"] == ["0x7"], result
    else:
        assert (
            result["status"] == "failed"
            and result["diagnostics"][0]["code"] == "helper_depth"
        )


def test_evaluation_does_not_initialize_unrelated_register_aliases():
    data = YAML(typ="safe").load(BASE)
    for n in range(sys.getrecursionlimit() + 1):
        data["register_files"].append(
            {
                "name": f"alias_{n}",
                "attributes": [] if n == 0 else [f"alias.alias_{n - 1}@0+1"],
                "reg_size": {"lanes_base": 1, "lanes_mult": None},
                "regs": [{"name": "a", "attributes": []}],
            }
        )
    session = AdlSession()
    handle = session.adl_load(_text(data))["architecture"]["handle"]
    result = session.adl_evaluate(handle, ref("operation", "add_64"), [4, 5])
    assert result["status"] == "passed" and result["outputs"] == ["0x9"], result


def test_queries_cover_float_bindings_aliases_and_all_definition_kinds():
    data = YAML(typ="safe").load(BASE)
    for name, attributes, reg_attributes, multiplier in [
        ("CONTROL", [], ["fpu.control"], None),
        ("STATUS", [], ["fpu.status"], None),
        ("V", [], [], None),
        ("Z", ["alias.V@0+128"], [], "VQ"),
    ]:
        data["register_files"].append(
            {
                "name": name,
                "attributes": attributes,
                "reg_size": {"lanes_base": 128, "lanes_mult": multiplier},
                "regs": [{"name": "r0", "attributes": reg_attributes}],
            }
        )
    data["float_operations"] = [
        _op("float_add", [64, 64, 3], [64], semantic_base="fadd")
    ]
    session = AdlSession()
    handle = session.adl_load(_text(data))["architecture"]["handle"]
    floating = session.adl_query(handle, "float_operation", include_definition=True)
    assert floating["items"][0]["name"] == "float_add"
    bindings = session.adl_dependencies(handle, ref("float_operation", "float_add"))
    assert {item["name"] for item in bindings["items"]} == {"CONTROL", "STATUS"}
    assert {item["via"][0]["relation"] for item in bindings["items"]} == {
        "implicit_control",
        "implicit_status",
    }
    aliases = session.adl_dependencies(handle, ref("register_file", "Z"))
    assert aliases["items"][0]["name"] == "V"
    assert aliases["items"][0]["via"][0]["relation"] == "alias"
    assert session.adl_query(handle, "system_register")["items"] == []


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_exploration_over_stdio_has_typed_results_and_recoverable_errors():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with (
        stdio_client(
            StdioServerParameters(
                command=sys.executable, args=["-m", "utils.mcp.server"]
            )
        ) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        for name in (
            "adl_query",
            "adl_dependencies",
            "adl_explain_call",
            "adl_evaluate",
        ):
            assert tools[name].annotations.read_only_hint
            Draft202012Validator.check_schema(tools[name].input_schema)
            Draft202012Validator.check_schema(tools[name].output_schema)
        loaded = await client.call_tool("adl_load", {"text": _architecture_text()})
        handle = loaded.structured_content["architecture"]["handle"]
        base = await client.call_tool("adl_load", {"text": BASE})
        base_identity = base.structured_content["architecture"]

        async def call(name, **arguments):
            result = await client.call_tool(name, {"architecture": handle, **arguments})
            if result.structured_content is not None:
                Draft202012Validator(tools[name].output_schema).validate(
                    result.structured_content
                )
            return result

        summary = await call("adl_query", view="summary")
        assert not summary.is_error
        assert (
            summary.structured_content["base_digest"]
            == loaded.structured_content["architecture"]["digest"]
        )
        assert summary.structured_content["summary"] == {
            "name": "AArch64",
            "instructions": 3,
            "operations": 19,
            "snippets": 18,
            "register_files": {"X": 32, "NZCV": 1},
        }
        assert summary.structured_content["items"] == []
        assert summary.structured_content["next_offset"] is None
        base_summary = await call(
            "adl_query", architecture=base_identity["handle"], view="summary"
        )
        assert not base_summary.is_error
        assert base_summary.structured_content["base_digest"] == base_identity["digest"]
        assert base_summary.structured_content["summary"]["instructions"] == 1

        query = await call(
            "adl_query", uses=ref("operation", "pair_64"), include_definition=True
        )
        assert not query.is_error and query.structured_content["total"] == 2
        assert "summary" not in query.structured_content
        assert "semantic:" in query.structured_content["items"][0]["definition"]
        dependencies = await call(
            "adl_dependencies", target=ref("instruction", "INDIRECT_MAP")
        )
        assert not dependencies.is_error
        explained = await call(
            "adl_explain_call",
            caller=ref("instruction", "MAP_FIELDS"),
            callee=ref("operation", "pair_64"),
        )
        assert not explained.is_error
        evaluated = await call(
            "adl_evaluate", target=ref("operation", "pair_64"), inputs=[1, 7, 3]
        )
        assert not evaluated.is_error and evaluated.structured_content["outputs"] == [
            "0x7",
            "0x3",
        ]
        for name, arguments in [
            (
                "adl_evaluate",
                {"target": ref("operation", "stateful"), "inputs": [0, 7]},
            ),
            (
                "adl_evaluate",
                {"target": ref("operation", "pair_64"), "inputs": [True, 0, 0]},
            ),
            ("adl_query", {"limit": 0}),
            ("adl_query", {"view": "summary", "kind": "operation"}),
            ("adl_query", {"view": "summary", "max_bytes": 2048}),
            ("adl_query", {"view": "summary", "cursor": "unused"}),
            ("adl_dependencies", {"target": ref("operation", "missing")}),
        ]:
            assert (await call(name, **arguments)).is_error
        assert not (
            await call("adl_evaluate", target=ref("operation", "add_64"), inputs=[2, 3])
        ).is_error
