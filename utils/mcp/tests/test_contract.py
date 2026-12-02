"""Regression probes and the pinned-base MCP authoring workflow."""

import hashlib
from importlib.resources import files
import json
from io import StringIO
from pathlib import Path
import sys

from jsonschema import Draft202012Validator
import pytest
from ruamel.yaml import YAML

from utils.adl import documentation
from utils.adl.native_adl import SUPPORTED_OPS
from utils.mcp import AdlSession, models
from utils.mcp.service import BASE_DIGEST, BASE_ID, MAX_RESPONSE_BYTES, SOURCE_REVISION

ROOT = Path(__file__).resolve().parents[2] / "adl"
BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()
ADD = (ROOT / "examples/XUADD64.yaml").read_text()
SELECT = (ROOT / "examples/XBSEL64.yaml").read_text()


def dump(data):
    stream = StringIO()
    YAML().dump(data, stream)
    return stream.getvalue()


def fixed_fragment(semantic="", encoder="encode_none", encoder_body=None):
    return dump(
        {
            "instructions": [
                {
                    "name": "FIXED",
                    "attributes": [],
                    "operand_sizes": [],
                    "operand_names": [],
                    "encoding": {
                        "encoded_size": 32,
                        "const_mask": 0xFFFFFFFF,
                        "const_encoding_part": 0x00200000,
                        "encode": encoder,
                        "decode": [],
                        "constraint_encode": "",
                        "constraint_decode": "",
                    },
                    "semantic": semantic,
                }
            ],
            "snippets": [
                {
                    "name": encoder,
                    "seq": encoder_body
                    or "1 32 word = dyn_const enc_base;\n1 = output 0 word;",
                }
            ],
        }
    )


@pytest.fixture
def session():
    local = AdlSession()
    base = local.adl_load(BASE)["architecture"]["handle"]
    yield local, base
    local.close()


def test_zero_operand_semantics_are_always_validated_and_compose_is_atomic(session):
    local, base = session
    invalid = fixed_fragment("1 64 x = const 1;\n1 64 y = op missing_64 x;")
    result = local.adl_validate(base, invalid)
    assert result["status"] == "failed"
    assert result["model_validity"]["status"] == "failed"
    assert any("missing_64" in d["message"] for d in result["diagnostics"])
    assert (
        local.adl_compose(base, [{"fragment": ADD}, {"fragment": invalid}])["status"]
        == "failed"
    )
    assert local.adl_artifacts()["usage"]["artifacts"] == 1


@pytest.mark.parametrize("encoder", ["encode_none", "arbitrary_empty_layout_name"])
def test_empty_layout_encoder_is_checked_by_signature_and_behavior(session, encoder):
    local, base = session
    result = local.adl_compose(base, [{"fragment": fixed_fragment(encoder=encoder)}])
    assert result["status"] == "passed", result
    handle = result["architecture"]["handle"]
    assert local.adl_encode(handle, "FIXED", {})["word"] == "0x00200000"
    assert local.adl_execute(handle, ["0x00200000"])["final_state"] == {
        "registers": {},
        "pc": "0x4",
    }
    invalid = fixed_fragment(
        encoder=encoder, encoder_body="1 32 word = const 0;\n1 = output 0 word;"
    )
    assert local.adl_validate(base, invalid)["encoding_checks"]["status"] == "failed"


def interior_fragment():
    data = YAML(typ="safe").load(ADD)
    data["instructions"][0]["encoding"].update(
        constraint_encode="interior_encode", constraint_decode="interior_decode"
    )
    data["snippets"] = [
        {
            "name": "interior_encode",
            "seq": "1 5 rm = input 0;\n1 5 two = const 2;\n1 1 valid = op eq_5 rm two;\n1 = output 0 valid;",
        },
        {
            "name": "interior_decode",
            "seq": "1 32 word = input 0;\n1 32 shift = const 16;\n1 32 shifted = op lsr_32 word shift;\n1 5 rm = op extract_low_32_to_5 shifted;\n1 5 two = const 2;\n1 1 valid = op eq_5 rm two;\n1 = output 0 valid;",
        },
    ]
    data["operations"] = [
        {
            "name": "eq_5",
            "attributes": [],
            "inputs": [5, 5],
            "outputs": [1],
            "semantic_base": "eq",
        },
    ]
    return dump(data)


def test_boundary_sampling_does_not_prove_empty_valid_domain(session):
    local, base = session
    fragment = interior_fragment()
    validated = local.adl_validate(base, fragment)
    assert validated["status"] == "passed", validated
    assert validated["model_validity"]["status"] == "passed"
    assert validated["encoding_checks"]["status"] == "inconclusive"
    assert validated["encoding_checks"]["accepted_samples"] == 0
    result = local.adl_compose(base, [{"fragment": fragment}])
    handle = result["architecture"]["handle"]
    assert (
        local.adl_encode(handle, "XUADD64", {"Rm": 2, "Rn": 0, "Rd": 0})["word"]
        == "0x00220000"
    )
    assert local.adl_decode(handle, ["0x00220000"])["status"] == "passed"
    assert (
        local.adl_encode(handle, "XUADD64", {"Rm": 1, "Rn": 0, "Rd": 0})["status"]
        == "failed"
    )
    assert local.adl_decode(handle, ["0x00210000"])["status"] == "failed"


@pytest.mark.parametrize("conditional", [False, True])
def test_pc_hooks_are_valid_and_executable(session, conditional):
    local, base = session
    semantic = "1 64 pc = env pc_read;\n1 64 target = const 4096;\n"
    semantic += (
        "1 1 yes = const 1;\n1 = cond_env pc_write yes target;"
        if conditional
        else "1 = env pc_write target;"
    )
    fragment = fixed_fragment(semantic)
    validated = local.adl_validate(base, fragment)
    assert validated["status"] == "passed", validated
    assert validated["execution_support"]["supported"]
    result = local.adl_compose(base, [{"fragment": fragment}])
    handle = result["architecture"]["handle"]
    assert local.adl_execute(handle, ["0x00200000"])["final_state"]["pc"] == "0x1000"


def test_declared_effect_model_composes_without_execution_support(session):
    local, base = session
    data = YAML(typ="safe").load(BASE)
    data["environment_functions"].append(
        {
            "name": "memory_read",
            "attributes": ["mem.read"],
            "inputs": [64],
            "outputs": [64],
        }
    )
    base = local.adl_load(dump(data))["architecture"]["handle"]
    fragment = fixed_fragment(
        "1 64 addr = const 0;\n1 64 value = env memory_read addr;"
    )
    validated = local.adl_validate(base, fragment)
    assert validated["status"] == "passed", validated
    assert (
        validated["model_validity"]["status"]
        == validated["encoding_checks"]["status"]
        == "passed"
    )
    assert not validated["execution_support"]["supported"]
    result = local.adl_compose(base, [{"fragment": fragment}])
    assert result["status"] == "passed"
    assert not result["validation"][0]["execution_support"]["supported"]
    handle = result["architecture"]["handle"]
    assert local.adl_decode(handle, ["0x00200000"])["status"] == "passed"
    assert local.adl_execute(handle, ["0x00200000"])["status"] == "unsupported"


def test_float_reference_model_is_preserved_and_execution_preflights(session):
    local, _ = session
    data = YAML(typ="safe").load(BASE)
    data["float_operations"] = [
        {
            "name": "float_add",
            "attributes": [],
            "inputs": [64, 64],
            "outputs": [64],
            "semantic_base": "add",
        }
    ]
    base = local.adl_load(dump(data))["architecture"]["handle"]
    fragment = fixed_fragment(
        "1 64 zero = const 0;\n1 64 result = fop float_add zero zero;"
    )
    result = local.adl_validate(base, fragment)
    assert result["status"] == "passed", result
    assert result["model_validity"]["status"] == "passed"
    assert not result["execution_support"]["supported"]
    composed = local.adl_compose(base, [{"fragment": fragment}])
    handle = composed["architecture"]["handle"]
    assert local.adl_decode(handle, ["0x00200000"])["status"] == "passed"
    execution = local.adl_execute(handle, ["0x00200000"])
    assert execution["status"] == "unsupported" and execution["completed_steps"] == 0


@pytest.mark.parametrize(
    "value,valid",
    [(0, True), (255, True), (256, False), (-1, False), (True, False), ("255", False)],
)
def test_table_values_must_fit_the_operation_output_width(session, value, valid):
    local, _ = session
    data = YAML(typ="safe").load(BASE)
    data["tables_int"].append({"name": "tiny", "attributes": [], "values": [0, value]})
    loaded = local.adl_load(dump(data))
    assert loaded["status"] == "passed", loaded
    base = loaded["architecture"]["handle"]
    fragment = YAML(typ="safe").load(
        fixed_fragment("1 8 index = const 0;\n1 8 value = op tiny_lookup index;")
    )
    fragment["operations"] = [
        {
            "name": "tiny_lookup",
            "attributes": [],
            "inputs": [8],
            "outputs": [8],
            "semantic_table": "tiny",
        }
    ]
    fragment = dump(fragment)
    usage = local.adl_artifacts()["usage"]
    validated = local.adl_validate(base, fragment)
    composed = local.adl_compose(base, [{"fragment": fragment}])
    if valid:
        assert validated["status"] == "passed", validated
        assert composed["status"] == "passed", composed
        handle = composed["architecture"]["handle"]
        result = local.adl_evaluate(
            handle, {"kind": "operation", "name": "tiny_lookup"}, [1]
        )
        assert result["outputs"] == [hex(value)]
        assert local.adl_execute(handle, ["0x00200000"])["status"] == "passed"
    else:
        assert validated["status"] == "failed", validated
        assert validated["model_validity"]["status"] == "failed"
        for result in (validated, composed):
            assert result["status"] == "failed", result
            assert any(
                d["code"] == "width" and d["location"].endswith("operation.tiny_lookup")
                for d in result["diagnostics"]
            ), result
        assert local.adl_artifacts()["usage"] == usage


def test_encoding_failure_does_not_skip_model_validation(session):
    local, base = session
    fragment = ADD.replace("add_64", "missing_64").replace(
        "encode_16w5_5w5_0w5", "wrong_encoder"
    )
    result = local.adl_validate(base, fragment)
    assert result["model_validity"]["status"] == "failed"
    assert result["encoding_checks"]["status"] == "failed"


def test_derived_encoding_assertions_and_compatibility_alias(session):
    local, base = session
    result = local.adl_validate(base, ADD)
    expected = {"width": 32, "mask": 0xFFE0FC00, "value": 0x00200000}
    assert result["encoding"] == result["reservation"] == expected
    assert (
        local.adl_validate(base, ADD, expected_encoding=expected)["status"] == "passed"
    )
    assert local.adl_validate(base, ADD, expected)["status"] == "passed"
    bad = local.adl_validate(base, ADD, expected, expected_encoding=expected)
    assert bad["status"] == "failed" and bad["diagnostics"][0]["code"] == "argument"
    bad = local.adl_validate(base, ADD, expected_encoding={**expected, "value": 0})
    assert (
        bad["status"] == "failed"
        and bad["diagnostics"][0]["location"] == "expected_encoding"
    )
    bad = local.adl_compose(base, [{"fragment": ADD, "instruction": "wrong"}])
    assert (
        bad["status"] == "failed" and local.adl_artifacts()["usage"]["artifacts"] == 1
    )
    assert bad["diagnostics"][0]["location"] == "fragments[0].instruction"


def test_all_exact_documentation_topics_and_architecture_bound_instances(session):
    local, base = session
    catalogue = local.adl_describe("operations", base)["documentation"]
    assert (
        catalogue["architecture"]["digest"] == hashlib.sha256(BASE.encode()).hexdigest()
    )
    assert {item["id"] for item in catalogue["instances"]} <= SUPPORTED_OPS
    assert {
        topic.removeprefix("operations.")
        for topic in documentation.topics()
        if topic.startswith("operations.")
    } == SUPPORTED_OPS
    for primitive in SUPPORTED_OPS:
        response = local.adl_describe(f"operations.{primitive}", base)
        models.result(response, models.DescribeSuccess)
        entry = response["documentation"]
        assert entry["text"].count('<a id="') == 1
        assert f'<a id="{primitive}"></a>' in entry["text"]
        assert entry["source_revision"] == SOURCE_REVISION and entry["source_hashes"]
        assert all(instance["id"] == primitive for instance in entry["instances"])
    assert "instances" not in local.adl_describe("operations")["documentation"]
    for topic in (
        "grammar.statement",
        "effects",
        "authoring.integer",
        "example.integer_saturating_add",
        "example.XUADD64",
        "example.XBSEL64",
    ):
        assert local.adl_describe(topic)["documentation"]["text"]
    for topic in (
        "operations.missing",
        "operations.div_u.extra",
        "grammar",
        "examples",
    ):
        result = local.adl_describe(topic)
        assert (
            result["status"] == "failed" and result["diagnostics"][0]["code"] == "topic"
        )
        assert "documentation" not in result
    schema = json.loads(local.adl_describe("schema.fragment")["documentation"]["text"])
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(YAML(typ="safe").load(ADD))


def test_packaged_documentation_mechanical_sources_match_installed_pin():
    metadata = documentation.topics()["operations"]
    for filename in ("ir_ops.py", "ir_ser_txt.py"):
        digest = hashlib.sha256(
            files("lira").joinpath(filename).read_bytes()
        ).hexdigest()
        assert metadata["source_hashes"][f"python/lira/{filename}"] == digest


def test_batch_projection_and_explicit_dependency_expansion(session):
    local, base = session
    result = local.adl_compose(base, [{"fragment": ADD}])
    handle = result["architecture"]["handle"]
    refs = [
        {"kind": "instruction", "name": "XUADD64"},
        {"kind": "register_file", "name": "X"},
    ]
    response = local.adl_query(
        handle, refs=refs, fields=["operands", "encoding", "execution", "registers"]
    )
    assert response["total"] == 2
    instruction, registers = response["items"]
    assert set(instruction) == {"kind", "name", "operands", "encoding", "execution"}
    assert instruction["operands"][0]["name"] == "Rm"
    assert registers["registers"]["names"][-1] == "sp"
    models.result(response, models.QuerySuccess)
    expanded = local.adl_query(
        handle, refs=refs, fields=[], expand_dependencies=True, limit=2
    )
    assert expanded["total"] > 2 and expanded["next_offset"] == 2
    names = []
    while True:
        names.extend((item["kind"], item["name"]) for item in expanded["items"])
        if expanded["next_offset"] is None:
            break
        expanded = local.adl_query(
            handle,
            refs=refs,
            fields=[],
            expand_dependencies=True,
            offset=expanded["next_offset"],
            limit=2,
        )
    assert len(names) == len(set(names)) and ("operation", "add_64") in names
    expanded = local.adl_query(
        handle, name="XUADD64", fields=["definition"], expand_dependencies=True
    )
    assert all("definition" in item for item in expanded["items"])
    assert (
        local.adl_query(handle, refs=[{"kind": "operation", "name": "missing"}])[
            "status"
        ]
        == "failed"
    )
    assert local.adl_query(handle, fields=["unknown"])["status"] == "failed"
    assert local.adl_query(handle, refs=refs, name="XUADD64")["status"] == "failed"


def test_size_limit_rejects_whole_yaml_and_provides_resource(session):
    local, base = session
    text = BASE + "\n# " + "x" * MAX_RESPONSE_BYTES
    handle = local.adl_load(text)["architecture"]["handle"]
    exported = local.adl_export(handle)
    assert "text" not in exported["architecture"]
    assert exported["resource"]["size"] == len(text.encode())
    assert local.artifact_text(handle) == text
    oversized = local.adl_export(handle, include_text=True)
    assert oversized["status"] == "failed"
    assert (
        oversized["output_bytes"]
        > oversized["max_response_bytes"]
        == MAX_RESPONSE_BYTES
    )
    assert oversized["retrieval"]["uri"] == exported["resource"]["uri"]
    assert "architecture" not in oversized
    models.result(oversized, models.ExportSuccess)
    local.adl_release(handle)
    assert local.adl_export(handle)["status"] == "failed"


@pytest.mark.parametrize(
    "fragment,code,path",
    [
        ("invalid: [", "malformed", "fragment"),
        ("\ud800", "malformed", "fragment"),
        (
            ADD.replace("operand_names:", "unknown_property:"),
            "malformed",
            "fragment.instructions[0].unknown_property",
        ),
        (
            ADD.replace("const_mask: 4292934656", "const_mask: 0"),
            "reservation",
            "fragment.instructions[0].encoding.const_mask",
        ),
    ],
)
def test_fragment_diagnostics_preserve_input_field_paths(session, fragment, code, path):
    local, base = session
    validated = local.adl_validate(base, fragment)
    assert validated["status"] == "failed"
    assert validated["diagnostics"][0]["code"] == code
    assert validated["diagnostics"][0]["location"] == path
    composed = local.adl_compose(base, [{"fragment": ADD}, {"fragment": fragment}])
    assert composed["status"] == "failed"
    assert composed["diagnostics"][0]["code"] == code
    assert composed["diagnostics"][0]["location"] == f"fragments[1].{path}"
    assert local.adl_artifacts()["usage"]["artifacts"] == 1


def test_composition_resolves_helpers_in_order_and_retains_independent_artifact(
    session,
):
    local, base = session
    first = ADD + (
        "\noperations:\n  - name: fragment_add_64\n    attributes: []\n"
        "    inputs: [64, 64]\n    outputs: [64]\n    semantic_base: add\n"
    )
    second = SELECT.replace("op orr_64 left right", "op fragment_add_64 left right")
    fragments = [{"fragment": first}, {"fragment": second}]
    before = local.adl_artifacts()
    rejected = local.adl_compose(base, list(reversed(fragments)))
    assert rejected["status"] == "failed"
    assert any(
        d["code"] == "reference" and d["location"].startswith("fragments[0].fragment.")
        for d in rejected["diagnostics"]
    )
    assert local.adl_artifacts() == before

    composed = local.adl_compose(base, fragments, include_text=True)
    assert composed["status"] == "passed", composed
    assert [r["instruction"] for r in composed["validation"]] == ["XUADD64", "XBSEL64"]
    handle = composed["architecture"]["handle"]
    text = composed["architecture"]["text"]
    assert "fragment_add_64" in text
    assert local.adl_load(text)["architecture"]["handle"] == handle
    assert local.adl_compose(base, fragments)["architecture"]["handle"] == handle
    assert local.adl_validate(base, first)["status"] == "passed"
    assert local.adl_validate(base, second)["status"] == "failed"
    assert local.artifact_text(base) == BASE

    local.adl_release(base)
    assert local.artifact_text(handle) == text
    assert local.adl_artifacts()["usage"]["artifacts"] == 1


def test_composed_text_above_artifact_limit_is_a_capacity_failure(session, monkeypatch):
    local, base = session
    before = local.adl_artifacts()
    monkeypatch.setattr("utils.mcp.service.MAX_TEXT", len(BASE.encode()))

    composed = local.adl_compose(base, [{"fragment": ADD}])
    assert composed["status"] == "failed"
    assert composed["diagnostics"][0]["code"] == "artifact_limit"
    assert composed["diagnostics"][0]["location"] == "fragments"
    assert models.result(
        composed, models.ComposeSuccess, models.CapacityFailure, findings=True
    ).is_error
    assert local.adl_artifacts() == before


def test_size_limit_applies_to_queries_composition_and_traces(session, monkeypatch):
    from utils.mcp import service

    local, base = session
    monkeypatch.setattr(service, "MAX_RESPONSE_BYTES", 2048)
    result = local.adl_query(base, kind="snippet", include_definition=True, limit=200)
    assert (
        result["status"] == "failed"
        and result["diagnostics"][0]["code"] == "response_size"
    )
    assert result["retrieval"]["arguments"]["architecture"] == base
    assert (
        local.adl_query(base, kind="snippet", fields=[], limit=1)["status"] == "passed"
    )
    composed = local.adl_compose(base, [{"fragment": ADD}])
    assert composed["status"] == "passed", composed
    handle = composed["architecture"]["handle"]
    assert "text" not in composed["architecture"]
    oversized = local.adl_compose(base, [{"fragment": ADD}], include_text=True)
    assert oversized["diagnostics"][0]["code"] == "response_size"
    assert oversized["retrieval"]["arguments"]["architecture"] == handle
    word = local.adl_encode(handle, "XUADD64", {"Rm": 0, "Rn": 0, "Rd": 0})["word"]
    oversized = local.adl_execute(
        handle, [word] * 8, {"registers": {"X": {"x0": 1}}}, trace_mode="full"
    )
    assert oversized["diagnostics"][0]["code"] == "response_size"
    assert oversized["retrieval"]["tool"] == "adl_execute"
    quiet = local.adl_execute(**oversized["retrieval"]["arguments"])
    assert quiet["status"] == "passed" and quiet["completed_steps"] == 8
    assert quiet["final_state"]["registers"]["X"][0] == "0x100"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_mcp_pinned_base_topics_compose_test_and_download():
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
        templates = (await client.list_resource_templates()).resource_templates
        assert (
            templates[0].uri_template
            == "adl://artifacts/{architecture}/architecture.yaml"
        )
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert not tools["adl_open"].annotations.read_only_hint
        assert (
            tools["adl_compose"].input_schema["properties"]["include_text"]["default"]
            is False
        )
        assert (
            tools["adl_execute"].input_schema["properties"]["trace_mode"]["default"]
            == "changes"
        )
        assert "reservation" not in tools["adl_validate"].input_schema["required"]

        async def call(name, **args):
            result = await client.call_tool(name, args)
            Draft202012Validator(tools[name].output_schema).validate(
                result.structured_content
            )
            assert json.loads(result.content[0].text) == result.structured_content
            return result

        overview = (await call("adl_describe")).structured_content
        base_info = overview["bases"][0]
        assert base_info == {
            "base_id": BASE_ID,
            "digest": BASE_DIGEST,
            "source_revision": SOURCE_REVISION,
        }
        assert (
            await call("adl_open", base_id="missing", expected_digest=BASE_DIGEST)
        ).is_error
        assert (
            await call("adl_open", base_id=BASE_ID, expected_digest="0" * 64)
        ).is_error
        opened = (
            await call("adl_open", base_id=BASE_ID, expected_digest=BASE_DIGEST)
        ).structured_content
        assert opened["summary"]["instructions"] == 4138
        base = opened["architecture"]["handle"]
        assert "text" not in opened["architecture"]
        duplicate = (
            await call("adl_open", base_id=BASE_ID, expected_digest=BASE_DIGEST)
        ).structured_content
        assert (
            duplicate["architecture"]["handle"] == base
            and duplicate["usage"]["artifacts"] == 1
        )
        for topic in (
            "operations",
            "authoring.integer",
            "grammar.statement",
            "effects",
            "operations.div_u",
        ):
            response = (
                await call("adl_describe", topic=topic, architecture=base)
            ).structured_content
            assert response["documentation"]["topic"] == topic
            if topic == "operations.div_u":
                assert response["documentation"]["text"].count('<a id="') == 1
        assert (
            await call("adl_describe", topic="operations.missing", architecture=base)
        ).is_error
        selected = (
            await call(
                "adl_query",
                architecture=base,
                refs=[
                    {"kind": "operation", "name": "add_64"},
                    {"kind": "register_file", "name": "X"},
                ],
                fields=["definition", "signatures"],
            )
        ).structured_content
        assert selected["total"] == 2 and all(
            "definition" in item for item in selected["items"]
        )
        expanded = await call(
            "adl_query",
            architecture=base,
            refs=[{"kind": "instruction", "name": "ADD_64_addsub_imm"}],
            fields=["operands", "encoding", "execution"],
            expand_dependencies=True,
            limit=200,
        )
        assert expanded.structured_content["total"] > 1
        validated = await call("adl_validate", base=base, fragment=ADD)
        assert validated.structured_content["model_validity"]["status"] == "passed"
        bad = await call(
            "adl_validate",
            base=base,
            fragment=ADD,
            expected_encoding={"width": 32, "mask": "0xffe0fc00", "value": "0x0"},
        )
        assert not bad.is_error and bad.structured_content["status"] == "failed"
        composed = await call("adl_compose", base=base, fragments=[{"fragment": ADD}])
        assert not composed.is_error
        handle = composed.structured_content["architecture"]["handle"]
        assert "text" not in composed.structured_content["architecture"]
        encoded = (
            await call(
                "adl_encode",
                architecture=handle,
                instruction="XUADD64",
                operands={"Rm": 2, "Rn": 1, "Rd": 0},
            )
        ).structured_content
        result = await call(
            "adl_execute",
            architecture=handle,
            words=[encoded["word"]],
            initial_state={"registers": {"X": {"x1": 5, "x2": 7}}},
        )
        assert result.structured_content["final_state"] == {
            "registers": {"X": {"x0": "0xc"}},
            "pc": "0x4",
        }
        exported = await call("adl_export", architecture=handle)
        assert exported.content[1].type == "resource_link"
        downloaded = await client.read_resource(
            exported.structured_content["resource"]["uri"]
        )
        text = downloaded.contents[0].text
        assert (
            hashlib.sha256(text.encode()).hexdigest()
            == composed.structured_content["architecture"]["digest"]
        )
        oversized = await call("adl_export", architecture=handle, include_text=True)
        assert (
            oversized.is_error
            and oversized.structured_content["diagnostics"][0]["code"]
            == "response_size"
        )
        await call("adl_release", architecture=base)
        assert (
            await call("adl_execute", architecture=handle, words=[encoded["word"]])
        ).structured_content["status"] == "passed"
