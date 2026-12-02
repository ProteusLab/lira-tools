#!/usr/bin/env python3
"""Replay CBEQ authoring over stdio MCP and record calls and decoded results."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from io import StringIO
from pathlib import Path
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[1]
FRAGMENT = ROOT / "utils/adl/examples/CBEQ_64_regs.yaml"


def yaml_text(document):
    stream = StringIO()
    YAML().dump(document, stream)
    return stream.getvalue()


async def run(trace_path: Path, export_path: Path) -> None:
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    export_path.parent.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "utils.mcp.server"],
        cwd=str(ROOT),
    )
    sequence = 0
    with trace_path.open("w") as trace:

        async def recorded(name, arguments, invoke):
            nonlocal sequence
            sequence += 1
            started = time.perf_counter()
            result = await invoke()
            raw = result.model_dump(mode="json")
            trace.write(
                json.dumps(
                    {
                        "id": sequence,
                        "request": {"method": name, "arguments": arguments},
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                        "response": raw,
                    }
                )
                + "\n"
            )
            trace.flush()
            print(f"{sequence:02d} {name}", flush=True)
            return result

        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await recorded("initialize", {}, client.initialize)
                discovered = await recorded("tools/list", {}, client.list_tools)
                assert {"adl_prepare_encoding", "adl_check_cases", "adl_query"} <= {
                    tool.name for tool in discovered.tools
                }

                async def call(tool_name, **arguments):
                    result = await recorded(
                        tool_name,
                        arguments,
                        lambda: client.call_tool(tool_name, arguments),
                    )
                    assert not result.is_error, result
                    data = result.structured_content
                    assert data["status"] == "passed", data
                    return data

                info = await call("adl_describe")
                pinned = info["bases"][0]
                opened = await call(
                    "adl_open",
                    base_id=pinned["base_id"],
                    expected_digest=pinned["digest"],
                )
                base = opened["architecture"]["handle"]
                index = await call("adl_describe", topic="index", architecture=base)
                assert index["documentation"]["entries"]
                linked = await call(
                    "adl_query",
                    architecture=base,
                    refs=[{"kind": "operation", "name": "eq_64"}],
                    fields=["documentation", "signatures"],
                )
                assert linked["items"][0]["documentation"]["input_roles"] == [
                    "left",
                    "right",
                ]
                first = await call(
                    "adl_query",
                    architecture=base,
                    kind="operation",
                    fields=[],
                    limit=1,
                    max_bytes=2048,
                )
                following = await call(
                    "adl_query",
                    architecture=base,
                    cursor=first["next_cursor"],
                )
                assert following["offset"] == 1
                absent = await call(
                    "adl_query",
                    architecture=base,
                    name_contains="CBEQ",
                    fields=["encoding"],
                    expand_dependencies=False,
                )
                assert absent["total"] == 0
                fixed_bits = {
                    "width": 32,
                    "mask": "0xffe0c000",
                    "value": "0xf4c00000",
                }
                prepared = await call(
                    "adl_prepare_encoding",
                    base=base,
                    instruction="CBEQ_64_regs",
                    fixed_bits=fixed_bits,
                    operands=[
                        {"name": "Rm", "lsb": 16, "width": 5},
                        {"name": "imm9", "lsb": 5, "width": 9},
                        {"name": "Rt", "lsb": 0, "width": 5},
                    ],
                )
                assert prepared["base_digest"] == pinned["digest"]
                draft = YAML().load(prepared["fragment"])
                example = YAML().load(FRAGMENT.read_text())["instructions"][0]
                instruction = draft["instructions"][0]
                instruction["semantic"] = example["semantic"]
                instruction["attributes"] = example["attributes"]
                candidate = yaml_text(draft)
                validated = await call(
                    "adl_validate",
                    base=base,
                    fragment=candidate,
                    expected_encoding=fixed_bits,
                )
                assert validated["execution_support"]["supported"]
                composed = await call(
                    "adl_compose",
                    base=base,
                    fragments=[{"fragment": candidate, "instruction": "CBEQ_64_regs"}],
                    include_text=False,
                )
                identity = composed["architecture"]
                architecture = identity["handle"]
                inspected = await call(
                    "adl_inspect",
                    architecture=architecture,
                    instruction="CBEQ_64_regs",
                )
                imm9 = next(
                    op
                    for op in inspected["encodings"][0]["operands"]
                    if op["name"] == "imm9"
                )
                assert (
                    imm9["interpretation"]["signed"]
                    and imm9["interpretation"]["scale"] == 4
                )

                async def rejected(tool_name, **arguments):
                    result = await recorded(
                        tool_name,
                        arguments,
                        lambda: client.call_tool(tool_name, arguments),
                    )
                    assert result.structured_content["status"] == "failed", result
                    return result

                oversized = await rejected(
                    "adl_query",
                    architecture=architecture,
                    name="CBEQ_64_regs",
                    fields=["definition", "execution"],
                    max_bytes=2048,
                )
                assert oversized.is_error
                uri = oversized.structured_content["retrieval"]["uri"]
                downloaded = await recorded(
                    "resources/read",
                    {"uri": uri},
                    lambda: client.read_resource(uri),
                )
                exact = json.loads(downloaded.contents[0].text)
                assert exact["items"][0]["execution"]["supported"]
                malformed = YAML().load(candidate)
                malformed["snippets"][0]["attributes"] = []
                invalid = await rejected(
                    "adl_validate", base=base, fragment=yaml_text(malformed)
                )
                assert not invalid.is_error
                assert (
                    invalid.structured_content["diagnostics"][0]["location"]
                    == "fragment.snippets[0].attributes"
                )
                negative = await rejected(
                    "adl_encode",
                    architecture=architecture,
                    instruction="CBEQ_64_regs",
                    operands={"Rt": 0, "Rm": 1, "imm9": -1},
                )
                assert negative.is_error
                assert (
                    negative.structured_content["diagnostics"][0]["location"]
                    == "operands.imm9"
                )
                await call(
                    "adl_dependencies",
                    architecture=architecture,
                    target={"kind": "instruction", "name": "CBEQ_64_regs"},
                    transitive=True,
                )
                await call(
                    "adl_explain_call",
                    architecture=architecture,
                    caller={"kind": "instruction", "name": "CBEQ_64_regs"},
                    callee={"kind": "environment", "name": "pc_write"},
                )
                encoded = await call(
                    "adl_encode",
                    architecture=architecture,
                    instruction="CBEQ_64_regs",
                    operands={"Rt": 0, "Rm": 1, "imm9": 4},
                )
                assert encoded["word"] == "0xf4c10080"
                decoded = await call(
                    "adl_decode",
                    architecture=architecture,
                    words=[encoded["word"]],
                )
                assert decoded["decoded"][0]["instruction"] == "CBEQ_64_regs"
                cases = []
                expected_reports = []
                for case_id, x1, expected in [
                    ("taken", "0x2a", "0x1010"),
                    ("fallthrough", "0x2b", "0x1004"),
                ]:
                    initial = {
                        "registers": {
                            "X": {"x0": "0x2a", "x1": x1, "sp": "0x1234"},
                            "NZCV": {"nzcv": "0xb"},
                        },
                        "pc": "0x1000",
                    }
                    executed = await call(
                        "adl_execute",
                        architecture=architecture,
                        words=[encoded["word"]],
                        initial_state=initial,
                    )
                    assert executed["final_state"] == {
                        "registers": {},
                        "pc": expected,
                    }
                    expected_reports.append(
                        {
                            "id": case_id,
                            "status": "passed",
                            "completed_steps": 1,
                            "trace_state": executed["trace_state"],
                        }
                    )
                    cases.append(
                        {
                            "id": case_id,
                            "initial_state": initial,
                            "steps": [
                                {
                                    "instruction": "CBEQ_64_regs",
                                    "operands": {"Rt": 0, "Rm": 1, "imm9": 4},
                                }
                            ],
                            "expected_trace": [
                                {
                                    "instruction": "CBEQ_64_regs",
                                    "changes": {"pc": expected},
                                }
                            ],
                        }
                    )
                checked = await call(
                    "adl_check_cases", architecture=architecture, cases=cases
                )
                assert checked["candidate_digest"] == identity["digest"]
                assert checked["cases"] == expected_reports
                evaluated = await call(
                    "adl_evaluate",
                    architecture=architecture,
                    target={"kind": "snippet", "name": "decode_field_5_9"},
                    inputs=["0xf4c13fe0"],
                )
                assert evaluated["outputs"] == ["0x1ff"]
                exported = await call("adl_export", architecture=architecture)
                resource = await recorded(
                    "resources/read",
                    {"uri": exported["resource"]["uri"]},
                    lambda: client.read_resource(exported["resource"]["uri"]),
                )
                yaml_bytes = resource.contents[0].text.encode("utf-8")
                assert hashlib.sha256(yaml_bytes).hexdigest() == identity["digest"]
                assert len(yaml_bytes) == exported["resource"]["size"]
                export_path.write_bytes(yaml_bytes)
                loaded = await call(
                    "adl_load",
                    text=(ROOT / "utils/mcp/tests/fixtures/base.yaml").read_text(),
                )
                temporary = loaded["architecture"]["handle"]
                await call("adl_artifacts")
                assert (await call("adl_release", architecture=temporary))["released"]
                assert not (await call("adl_release", architecture=temporary))[
                    "released"
                ]
    print(f"Verified CBEQ and downloaded {export_path}", flush=True)
    print(f"MCP replay trace: {trace_path}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--trace",
        type=Path,
        default=Path("/tmp/lira-cbeq-mcp-replay.jsonl"),
    )
    parser.add_argument(
        "--export",
        type=Path,
        default=Path("/tmp/lira-cbeq-aarch64.yaml"),
    )
    args = parser.parse_args()
    if args.trace.resolve() == args.export.resolve() or (
        args.trace.exists()
        and args.export.exists()
        and args.trace.samefile(args.export)
    ):
        parser.error("--trace and --export must point to different files")
    asyncio.run(run(args.trace, args.export))
