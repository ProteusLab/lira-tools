"""Agent documentation, bounded retrieval and MCP argument-error contracts."""

from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import re
import sys

from jsonschema import Draft202012Validator
import pytest
from ruamel.yaml import YAML

from utils.adl import documentation
from utils.adl.native_adl import parse_fragment
from utils.mcp import AdlSession, models
from utils.mcp.retrieval import mcp_result_bytes

ROOT = Path(__file__).resolve().parents[2] / "adl"
BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()
ADD = (ROOT / "examples/XUADD64.yaml").read_text()
CBEQ = (ROOT / "examples/CBEQ_64_regs.yaml").read_text()


def dump(value):
    stream = StringIO()
    YAML().dump(value, stream)
    return stream.getvalue()


@pytest.fixture
def session():
    local = AdlSession()
    base = local.adl_load(BASE)["architecture"]["handle"]
    composed = local.adl_compose(base, [{"fragment": ADD}])
    assert composed["status"] == "passed", composed
    yield local, base, composed["architecture"]["handle"]
    local.close()


def large_architecture():
    value = YAML(typ="safe").load(BASE)
    value["snippets"].append(
        {
            "name": "large_helper",
            "seq": "\n".join(f"1 64 v{n} = const {n};" for n in range(500))
            + "\n1 = output 0 v0;\n",
        }
    )
    return dump(value)


def token_from(uri):
    return uri.split("/")[-2]


def test_documentation_index_and_all_links_resolve():
    local = AdlSession()
    known = set(local.adl_describe()["topics"])
    index = local.adl_describe("index")
    models.result(index, models.DescribeSuccess)
    assert {entry["topic"] for entry in index["documentation"]["entries"]} == known
    for entry in index["documentation"]["entries"]:
        assert entry["summary"] and set(entry["related_topics"]) <= known
        response = local.adl_describe(entry["topic"])
        assert response["status"] == "passed", response
        models.result(response, models.DescribeSuccess)
        assert set(response["documentation"].get("related_topics", [])) <= known
    registers = local.adl_describe("authoring.registers")["documentation"]["text"]
    assert "index 31" in registers and "SP storage" in registers
    assert (
        "decode_field_<offset>_<width>"
        in local.adl_describe("authoring.encoding")["documentation"]["text"]
    )


def test_documented_helper_examples_parse_and_execute():
    local = AdlSession()
    for topic in ("authoring.integer", "example.integer_saturating_add"):
        entry = local.adl_describe(topic)["documentation"]
        assert entry["adaptations"]
        text = entry["text"]
        example = (
            re.search(r"```yaml\n(.*?)```", text, re.S).group(1)
            if "```yaml" in text
            else text
        )
        fragment = YAML(typ="safe").load(example)
        assert all("attributes" not in snippet for snippet in fragment["snippets"])
        architecture = YAML(typ="safe").load(BASE)
        for key in ("operations", "snippets"):
            architecture[key].extend(fragment[key])
        loaded = local.adl_load(dump(architecture))
        assert loaded["status"] == "passed", loaded
        result = local.adl_evaluate(
            loaded["architecture"]["handle"],
            {"kind": "operation", "name": "saturating_add_8"},
            [250, 7],
        )
        assert result["status"] == "passed", result
        assert result["outputs"] == ["0xff"]
    assert documentation.adapt_topics(documentation.topics()) == documentation.topics()


def test_entity_documentation_declares_roles_without_guessing(session):
    local, base, _ = session
    result = local.adl_query(
        base,
        refs=[
            {"kind": "operation", "name": "eq_5"},
            {"kind": "snippet", "name": "decode_field_0_5"},
        ],
        fields=["signatures", "documentation"],
    )
    models.result(result, models.QuerySuccess)
    documented, missing = result["items"]
    assert documented["documentation"]["input_roles"] == ["left", "right"]
    assert documented["documentation"]["effects"] == []
    assert documented["documentation"]["topics"] == ["operations.eq"]
    assert missing["documentation"] == {
        "available": False,
        "role_source": "unknown",
        "topics": [],
    }
    documented["documentation"]["input_roles"][0] = "changed"
    again = local.adl_query(
        base, name="eq_5", kind="operation", fields=["documentation"]
    )
    assert again["items"][0]["documentation"]["input_roles"][0] == "left"


def test_operand_semantics_require_matching_instruction_definition():
    instruction = parse_fragment(CBEQ)[0][0]
    metadata = documentation.operand_interpretations(instruction)
    assert metadata["imm9"] == {
        "kind": "pc_relative_offset",
        "signed": True,
        "scale": 4,
        "pc_basis": "instruction_address",
    }
    assert metadata["Rt"]["register_31"] == "zero"
    changed = deepcopy(instruction)
    changed.encoding.const_encoding_part ^= 1 << 21
    assert documentation.operand_interpretations(changed) == {}
    local = AdlSession()
    value = YAML(typ="safe").load(BASE)
    value["instructions"].append(YAML(typ="safe").load(CBEQ)["instructions"][0])
    handle = local.adl_load(dump(value))["architecture"]["handle"]
    inspected = local.adl_inspect(handle, "CBEQ_64_regs")
    models.result(inspected, models.InspectSuccess)
    operands = {
        operand["name"]: operand for operand in inspected["encodings"][0]["operands"]
    }
    assert operands["imm9"]["maximum"] == 511
    assert operands["imm9"]["interpretation"] == metadata["imm9"]
    queried = local.adl_query(handle, name="CBEQ_64_regs", fields=["operands"])
    assert queried["items"][0]["operands"] == inspected["encodings"][0]["operands"]


def test_budgeted_query_continuation_preserves_filters_and_complete_definitions(
    session,
):
    local, _, handle = session
    request = dict(kind="operation", fields=["definition", "documentation"], limit=200)
    expected = local.adl_query(handle, **request)["items"]
    result = local.adl_query(handle, **request, max_bytes=4096)
    collected = []
    for _ in range(100):
        assert result["status"] == "passed", result
        assert mcp_result_bytes(result) <= 4096
        models.result(result, models.QuerySuccess)
        for item in result["items"]:
            assert YAML(typ="safe").load(item["definition"])["name"] == item["name"]
        collected.extend(result["items"])
        if result["next_cursor"] is None:
            break
        assert result["omissions"]
        result = local.adl_query(handle, cursor=result["next_cursor"])
    else:
        pytest.fail("Continuation did not reach the end")
    assert collected == expected


def test_cursor_binding_retries_and_conflicting_arguments(session):
    local, base, handle = session
    first = local.adl_query(
        handle, kind="operation", fields=[], limit=1, max_bytes=4096
    )
    cursor = first["next_cursor"]
    one = local.adl_query(handle, cursor=cursor)
    assert local.adl_query(handle, cursor=cursor) == one
    assert (
        local.adl_query(base, cursor=cursor)["diagnostics"][0]["location"] == "cursor"
    )
    assert (
        local.adl_dependencies(handle, cursor=cursor)["diagnostics"][0]["location"]
        == "cursor"
    )
    assert (
        local.adl_query(handle, cursor=cursor, fields=["definition"])["diagnostics"][0][
            "location"
        ]
        == "cursor"
    )
    assert (
        local.adl_query(handle, cursor="expired")["diagnostics"][0]["code"] == "cursor"
    )
    smaller = local.adl_query(handle, cursor=cursor, max_bytes=2048)
    assert smaller["status"] == "passed" and mcp_result_bytes(smaller) <= 2048
    assert (
        local.adl_query(handle, cursor=cursor, offset=False)["diagnostics"][0][
            "location"
        ]
        == "offset"
    )
    assert (
        local.adl_query(handle, cursor=cursor, transitive=1)["diagnostics"][0][
            "location"
        ]
        == "cursor"
    )


def test_cursor_eviction_is_explicit_and_original_request_can_restart(
    monkeypatch, session
):
    from utils.mcp import retrieval

    monkeypatch.setattr(retrieval, "MAX_CURSORS", 2)
    local, _, handle = session
    first = local.adl_query(
        handle, kind="operation", fields=[], limit=1, max_bytes=2048
    )
    token = first["next_cursor"]
    second = local.adl_query(handle, cursor=token)
    local.adl_query(handle, cursor=second["next_cursor"])
    expired = local.adl_query(handle, cursor=token)
    assert expired["status"] == "failed"
    assert expired["diagnostics"][0]["code"] == "cursor"
    restarted = local.adl_query(
        handle, kind="operation", fields=[], limit=1, max_bytes=2048
    )
    assert restarted["items"] == first["items"]


def test_result_resources_have_bounded_retention(monkeypatch):
    from utils.mcp import retrieval

    monkeypatch.setattr(retrieval, "MAX_RESULTS", 2)
    local = AdlSession()
    handle = local.adl_load(large_architecture())["architecture"]["handle"]
    tokens = []
    for fields in (
        ["definition"],
        ["definition", "signatures"],
        ["definition", "attributes"],
    ):
        result = local.adl_query(
            handle, kind="snippet", name="large_helper", fields=fields, max_bytes=2048
        )
        tokens.append(token_from(result["retrieval"]["uri"]))
    with pytest.raises(ValueError, match="expired"):
        local.result_text(tokens[0])
    assert (
        json.loads(local.result_text(tokens[-1]))["items"][0]["name"] == "large_helper"
    )
    local.close()
    with pytest.raises(ValueError, match="expired"):
        local.result_text(tokens[-1])


def test_oversized_item_has_exact_result_resource_and_parent_lifetime():
    local = AdlSession()
    handle = local.adl_load(large_architecture())["architecture"]["handle"]
    request = dict(
        kind="snippet", name="large_helper", fields=["definition", "signatures"]
    )
    expected = local.adl_query(handle, **request)
    result = local.adl_query(handle, **request, max_bytes=2048)
    assert (
        result["status"] == "failed"
        and result["diagnostics"][0]["code"] == "response_size"
    )
    assert mcp_result_bytes(result) <= 2048
    retrieval = result["retrieval"]
    assert retrieval["tool"] == "adl_query" and retrieval["uri"].endswith(
        "/result.json"
    )
    token = token_from(retrieval["uri"])
    assert json.loads(local.result_text(token)) == expected
    retry = local.adl_query(**retrieval["arguments"])
    assert retry["status"] == "passed" and retry["items"] == expected["items"]
    local.adl_release(handle)
    with pytest.raises(ValueError, match="expired"):
        local.result_text(token)


def test_legacy_oversize_query_resource_keeps_requested_facts(monkeypatch, session):
    from utils.mcp import service

    local, _, handle = session
    expected = local.adl_query(
        handle, kind="operation", fields=["definition"], limit=200
    )
    monkeypatch.setattr(service, "MAX_RESPONSE_BYTES", 2048)
    rejected = local.adl_query(
        handle, kind="operation", fields=["definition"], limit=200
    )
    assert rejected["diagnostics"][0]["code"] == "response_size"
    exact = json.loads(local.result_text(token_from(rejected["retrieval"]["uri"])))
    assert exact == expected


def test_long_reference_diagnostic_also_honors_valid_budget(session):
    local, base, _ = session
    missing = {"kind": "operation", "name": "missing_" + "x" * 4000}
    expected = local.adl_query(base, refs=[missing])
    response = local.adl_query(base, refs=[missing], max_bytes=2048)
    assert response["diagnostics"][0]["code"] == "response_size"
    assert mcp_result_bytes(response) <= 2048
    assert (
        json.loads(local.result_text(token_from(response["retrieval"]["uri"])))
        == expected
    )


def test_retrieval_budget_counts_sdk_result_type(session):
    local, base, _ = session
    missing = {"kind": "operation", "name": "x" * 1000}
    expected = local.adl_query(base, refs=[missing])
    wire = models.result(expected, models.QuerySuccess).model_dump_json(
        by_alias=True, exclude_none=True
    )
    size = len(wire.encode())
    assert mcp_result_bytes(expected) >= size
    budget = size - 1
    response = local.adl_query(base, refs=[missing], max_bytes=budget)
    assert response["diagnostics"][0]["code"] == "response_size"
    assert mcp_result_bytes(response) <= budget


@pytest.mark.parametrize("max_bytes", [None, 2048])
@pytest.mark.parametrize(
    "method", ["adl_query", "adl_dependencies", "adl_explain_call"]
)
def test_diagnostic_over_fixed_limit_has_exact_resource(session, method, max_bytes):
    from utils.mcp.service import MAX_RESPONSE_BYTES

    local, base, _ = session
    missing = {"kind": "instruction", "name": "missing_" + "x" * MAX_RESPONSE_BYTES}
    if method == "adl_query":
        arguments, location = {"refs": [missing]}, "refs"
    elif method == "adl_dependencies":
        arguments, location = {"target": missing}, "target"
    else:
        arguments = {
            "caller": missing,
            "callee": {"kind": "operation", "name": "eq_5"},
        }
        location = "caller"
    response = getattr(local, method)(base, **arguments, max_bytes=max_bytes)
    assert response["status"] == "failed"
    assert response["diagnostics"][0]["code"] == "response_size"
    if max_bytes is None:
        assert len(json.dumps(response).encode("utf-8")) <= MAX_RESPONSE_BYTES
    else:
        assert mcp_result_bytes(response) <= max_bytes
    retrieval = response["retrieval"]
    assert retrieval["tool"] == "resources/read"
    assert retrieval["arguments"] == {"uri": retrieval["uri"]}
    exact = json.loads(local.result_text(token_from(retrieval["uri"])))
    models.Failure.model_validate(exact)
    assert exact["status"] == "failed"
    diagnostic = exact["diagnostics"][0]
    assert diagnostic["code"] == "reference"
    assert diagnostic["location"] == location
    assert missing["name"] in diagnostic["message"]


def test_resource_recovery_when_request_cannot_fit_cursor_cache(monkeypatch, session):
    from utils.mcp import retrieval

    monkeypatch.setattr(retrieval, "MAX_CURSOR_REQUEST_BYTES", 1)
    local, base, _ = session
    expected = local.adl_query(base, kind="operation", fields=[], limit=1)
    response = local.adl_query(
        base, kind="operation", fields=[], limit=1, max_bytes=2048
    )
    assert response["diagnostics"][0]["code"] == "response_size"
    assert response["retrieval"]["tool"] == "resources/read"
    assert (
        json.loads(local.result_text(token_from(response["retrieval"]["uri"])))
        == expected
    )


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("adl_dependencies", {"target": {"kind": "instruction", "name": "XUADD64"}}),
        (
            "adl_explain_call",
            {
                "caller": {"kind": "instruction", "name": "XUADD64"},
                "callee": {"kind": "operation", "name": "eq_5"},
            },
        ),
    ],
)
def test_dependency_and_call_pages_are_lossless(session, method, kwargs):
    local, _, handle = session
    call = getattr(local, method)
    expected = call(handle, **kwargs)["items"]
    result = call(handle, **kwargs, limit=1, max_bytes=4096)
    collected = []
    for _ in range(100):
        assert result["status"] == "passed", result
        assert mcp_result_bytes(result) <= 4096
        collected.extend(result["items"])
        if result["next_cursor"] is None:
            break
        result = call(handle, cursor=result["next_cursor"])
    else:
        pytest.fail("Continuation did not reach the end")
    assert collected == expected


def test_fragment_property_errors_name_the_exact_candidate(session):
    local, base, _ = session
    invalid = YAML(typ="safe").load(ADD)
    invalid["snippets"] = [{"name": "unused", "attributes": [], "seq": ""}]
    text = dump(invalid)
    result = local.adl_validate(base, text)
    assert result["diagnostics"][0]["location"] == "fragment.snippets[0].attributes"
    assert "Allowed properties: name, seq" in result["diagnostics"][0]["message"]
    before = local.adl_artifacts()["usage"]
    result = local.adl_compose(base, [{"fragment": text}])
    assert (
        result["diagnostics"][0]["location"]
        == "fragments[0].fragment.snippets[0].attributes"
    )
    assert local.adl_artifacts()["usage"] == before


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_normalized_schema_errors_keep_service_response_cap(monkeypatch):
    from utils.mcp import service
    from utils.mcp.server import make_server

    monkeypatch.setattr(service, "MAX_RESPONSE_BYTES", 2048)
    server = make_server(AdlSession())
    result = await server.call_tool(
        "adl_decode", {"architecture": "unused", "words": [True] * 64}
    )
    assert result.is_error
    assert result.structured_content["diagnostics"][0]["code"] == "response_size"
    assert result.structured_content["max_response_bytes"] == 2048


@pytest.mark.anyio
@pytest.mark.parametrize("known_architecture", [True, False])
async def test_retrieval_schema_errors_honor_byte_budget(session, known_architecture):
    from pydantic import AnyUrl

    from utils.mcp.server import make_server

    local, _, handle = session
    server = make_server(local)
    arguments = {
        "architecture": handle if known_architecture else "expired",
        "fields": ["typo"] * 32,
    }
    unbudgeted = await server.call_tool("adl_query", arguments)
    budgeted = await server.call_tool("adl_query", {**arguments, "max_bytes": 2048})
    response = budgeted.structured_content
    assert budgeted.is_error
    assert (
        len(budgeted.model_dump_json(by_alias=True, exclude_none=True).encode()) <= 2048
    )
    assert response["diagnostics"][0]["code"] == "response_size"
    if known_architecture:
        retrieval = response["retrieval"]
        assert retrieval["tool"] == "resources/read"
        resource = await server.read_resource(AnyUrl(retrieval["uri"]), None)
        assert json.loads(resource[0].content) == unbudgeted.structured_content
    else:
        assert "retrieval" not in response


@pytest.mark.anyio
async def test_mcp_new_schemas_paging_resources_and_framework_errors():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async with (
        stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=["-m", "utils.mcp.server"],
            )
        ) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert {"adl_prepare_encoding", "adl_check_cases"} <= tools.keys()
        for name in ("adl_query", "adl_dependencies", "adl_explain_call"):
            assert {"max_bytes", "cursor"} <= tools[name].input_schema[
                "properties"
            ].keys()

        async def call(tool_name, **arguments):
            result = await client.call_tool(tool_name, arguments)
            assert result.structured_content is not None, result
            Draft202012Validator(tools[tool_name].output_schema).validate(
                result.structured_content
            )
            assert json.loads(result.content[0].text) == result.structured_content
            return result

        index = await call("adl_describe", topic="index")
        assert index.structured_content["documentation"]["entries"]
        loaded = await call("adl_load", text=large_architecture())
        handle = loaded.structured_content["architecture"]["handle"]
        linked = await call(
            "adl_query",
            architecture=handle,
            kind="operation",
            name="eq_5",
            fields=["documentation"],
        )
        assert linked.structured_content["items"][0]["documentation"][
            "input_roles"
        ] == ["left", "right"]
        page = await call(
            "adl_query",
            architecture=handle,
            kind="operation",
            fields=[],
            limit=1,
            max_bytes=2048,
        )
        assert (
            len(page.model_dump_json(by_alias=True, exclude_none=True).encode()) <= 2048
        )
        cursor = page.structured_content["next_cursor"]
        continued = await call("adl_query", architecture=handle, cursor=cursor)
        assert continued.structured_content["offset"] == 1
        oversized = await call(
            "adl_query",
            architecture=handle,
            kind="snippet",
            name="large_helper",
            fields=["definition"],
            max_bytes=2048,
        )
        assert oversized.is_error
        assert (
            len(oversized.model_dump_json(by_alias=True, exclude_none=True).encode())
            <= 2048
        )
        uri = oversized.structured_content["retrieval"]["uri"]
        resource = await client.read_resource(uri)
        assert resource.contents[0].mime_type == "application/json"
        exact = json.loads(resource.contents[0].text)
        assert exact["items"][0]["name"] == "large_helper"
        assert "definition" in exact["items"][0]
        missing_name = "missing_" + "x" * 300_000
        oversized_error = await call(
            "adl_query",
            architecture=handle,
            refs=[{"kind": "operation", "name": missing_name}],
            max_bytes=2048,
        )
        assert oversized_error.is_error
        assert (
            len(
                oversized_error.model_dump_json(
                    by_alias=True, exclude_none=True
                ).encode()
            )
            <= 2048
        )
        error_uri = oversized_error.structured_content["retrieval"]["uri"]
        error_resource = await client.read_resource(error_uri)
        diagnostic = json.loads(error_resource.contents[0].text)["diagnostics"][0]
        assert diagnostic["code"] == "reference"
        assert missing_name in diagnostic["message"]
        for name, arguments, location in [
            (
                "adl_encode",
                {
                    "architecture": handle,
                    "instruction": "missing",
                    "operands": {"imm9": -1},
                },
                "operands.imm9",
            ),
            ("adl_decode", {"architecture": handle, "words": [True]}, "words[0]"),
            ("adl_query", {"architecture": handle, "limit": 0}, "limit"),
            ("adl_query", {"architecture": handle, "max_bytes": 1}, "max_bytes"),
            ("adl_query", {"architecture": handle, "fields": ["typo"]}, "fields[0]"),
            ("adl_decode", {"architecture": handle}, "words"),
            (
                "adl_execute",
                {
                    "architecture": handle,
                    "words": [0],
                    "initial_state": {"registers": {"X": {"x0": -1}}},
                },
                "initial_state.registers.X.x0",
            ),
        ]:
            result = await call(name, **arguments)
            assert result.is_error and result.structured_content["status"] == "failed"
            assert any(
                d["location"] == location
                for d in result.structured_content["diagnostics"]
            ), result
            assert "errors.pydantic.dev" not in result.content[0].text
