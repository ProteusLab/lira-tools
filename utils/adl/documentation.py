"""Consume generated LIRA topics without copying semantic prose into tools."""

from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
import hashlib
import json
import re

from lira.arch_ser_yaml import to_serializable


ENCODING_WORKFLOW = (
    "For a new instruction call adl_prepare_encoding with the base, instruction name, "
    "fixed_bits and operands in semantic input order. Its fragment contains the "
    "encoding and any missing encoder/decoder snippets. Fill in instructions[0].semantic "
    "and submit the complete fragment for composition."
)
QUERY_REFS = (
    'Each refs entry needs its own kind and name, e.g. {"kind":"operation","name":"sub_64"}. '
    "To discover names use kind and name_contains."
)
QUERY_SEMANTICS = (
    "Request fields=['definition'] for native YAML including the semantic body, "
    "or fields=['execution'] for execution support."
)

REGISTER_OPERANDS = (
    "State keys name physical registers. For a special register operand, inspect a matching base "
    "instruction with adl_query(kind='instruction', name=..., fields=['definition']). Check how each "
    "source is read and each destination is written, including zero reads or discarded writes."
)


def adapt_topics(entries: dict) -> dict:
    """Declare the native-parser adaptation applied to upstream examples."""
    result = deepcopy(entries)
    for entry in result.values():
        before = entry["text"]
        entry["text"] = re.sub(
            r"(?m)^([ \t]*- name: [^\n]+\n)([ \t]*)attributes: \[\]\n(?=\2seq:)",
            r"\1",
            before,
        )
        if entry["text"] != before:
            entry.setdefault("adaptations", []).append(
                "Removed Snippet.attributes from examples to match the pinned native parser; operation attributes are preserved."
            )
    return result


GUIDES = {
    "authoring.registers": (
        "Register access and explicit XZR/SP handling.",
        ["grammar.statement", "effects", "environment.pc"],
        """# Register conventions

Discover actual register files, widths and names with adl_query fields=[registers]
or adl_inspect. Register attributes alone do not implement instruction behavior.
In the pinned AArch64 base, X has 32 storage entries: x0..x30 and sp. A native
read X with index 31 accesses the SP storage slot. For an operand interpreted as
XZR, explicitly select zero when its index is 31. A discarded destination write
must preserve that storage slot. Instructions that use SP should access it.
Read all old source values before writing overlapping destinations.

Operand interpretation is instruction-specific. adl_inspect returns documented
interpretation when its instruction-definition fingerprint matches; null means
no authoritative metadata is available. Do not infer XZR/SP roles from width.
""",
    ),
    "authoring.encoding": (
        "Fixed bits, field layouts and native encoder/decoder snippets.",
        ["schema.fragment", "grammar.statement", "example.XUADD64"],
        """# Encoding authoring

One fragment defines one instruction plus optional snippets and operations.
Snippets accept name and seq, without an attributes property. Retrieve
schema.fragment for the schema and example.XUADD64 for a complete fragment.

"""
        + ENCODING_WORKFLOW
        + """

The 32-bit const_mask identifies fixed bits; const_encoding_part has no bits
outside that mask. Variable fields cover exactly its complement without overlap.
Decode helpers must be named decode_field_<offset>_<width>. The encoder name is
encode_<offset>w<width>_... in operand_names order. Helpers must exist in the base
or fragment. Encoding snippets use the 32-bit dynamic constant enc_base for the
instruction's fixed value. Arguments to adl_encode are unsigned raw fields,
not assembly literals, signed offsets or labels.

For CBEQ_64_regs, imm9 is a raw value 0..511. Its signed byte displacement is
(imm9 if imm9 < 256 else imm9 - 512) * 4; raw 511 means -4 bytes.
expected_encoding optionally asserts width, mask and fixed value. Composition
checks collisions, model validity, encoding samples and execution support.
Encoding samples do not establish correspondence to the external ISA source.
""",
    ),
    "environment.pc": (
        "PC reads, conditional writes and sequential instruction execution.",
        ["effects", "authoring.integer"],
        """# PC bindings

pc_read has inputs [] and outputs [64]: the current instruction address.
pc_write has inputs [64] and outputs []: its target becomes the reported next PC.
With no PC write, the execution harness advances PC by four modulo 2**64.
cond_env pc_write condition target writes only when the predicate is one.
A taken zero-displacement branch can therefore produce an empty state diff.

adl_execute consumes supplied words in order in a fresh machine. PC writes do
not fetch another word or skip words. These are the only environment hooks the
current scalar service executes. Other declared hooks may be model-valid while
execution is unsupported. Use adl_inspect to check each instruction.
""",
    ),
}


def _local_topic(topic: str, text: str, metadata: dict) -> dict:
    return {
        **{
            key: deepcopy(metadata[key])
            for key in (
                "documentation_version",
                "source_revision",
                "documentation_base_revision",
                "source_hashes",
            )
        },
        "topic": topic,
        "media_type": "text/markdown",
        "path": "utils/adl/documentation.py",
        "text": text,
        "source_hashes": {
            **metadata["source_hashes"],
            "utils/adl/documentation.py": hashlib.sha256(
                files("utils.adl").joinpath("documentation.py").read_bytes()
            ).hexdigest(),
        },
    }


@lru_cache(maxsize=1)
def topics() -> dict:
    result = adapt_topics(
        json.loads(
            files("utils.adl")
            .joinpath("resources/documentation.json")
            .read_text("utf-8")
        )
    )
    for topic, (summary, related, text) in GUIDES.items():
        result[topic] = {
            **_local_topic(topic, text, result["operations"]),
            "summary": summary,
            "related_topics": related,
        }
    return result


def _summary(topic: str, entry: dict | None = None) -> str:
    labels = {
        "index": "Documentation topics, summaries and related references.",
        "operations": "Integer primitive vocabulary and typed instance availability.",
        "authoring.integer": "Native integer authoring conventions and a worked helper.",
        "grammar.statement": "Statement syntax, positional ports and value widths.",
        "effects": "Evaluation order, register writes and environment effects.",
        "schema.fragment": "JSON Schema for one native instruction fragment.",
        "example.XUADD64": "Complete scalar unsigned saturating-add instruction fragment.",
        "example.XBSEL64": "Complete scalar bit-selection instruction fragment.",
        "example.integer_saturating_add": "Helper fragment; merge operations/snippets into an architecture.",
    }
    if entry and entry.get("summary"):
        return entry["summary"]
    if topic in labels:
        return labels[topic]
    match = re.search(r"^## [^\n]+ — ([^\n]+)", (entry or {}).get("text", ""), re.M)
    return match.group(1) if match else topic


def _related(topic: str) -> list[str]:
    if topic in GUIDES:
        return GUIDES[topic][1]
    if topic.startswith("operations."):
        return ["operations", "authoring.integer", "effects"]
    if topic.startswith("example."):
        return ["schema.fragment", "authoring.integer"]
    return ["grammar.statement", "effects"]


def index(extra_topics: list[str]) -> dict:
    entries = topics()
    known = [*entries, *extra_topics, "index"]
    result = _local_topic(
        "index",
        "Exact topic IDs for adl_describe. Follow related_topics for more detail.\n",
        entries["operations"],
    )
    result["entries"] = [
        {
            "topic": topic,
            "summary": _summary(topic, entries.get(topic)),
            "related_topics": [
                ref for ref in _related(topic) if ref in known and ref != topic
            ],
        }
        for topic in known
    ]
    return result


def describe(topic: str, artifact=None) -> dict:
    # Resolve one exact entry before adding architecture-specific availability.
    result = deepcopy(topics()[topic])
    result["summary"] = _summary(topic, result)
    result["related_topics"] = [ref for ref in _related(topic) if ref != topic]
    if artifact is not None:
        result["architecture"] = {
            "name": artifact.arch.name,
            "digest": artifact.digest,
        }
        if topic == "operations" or topic.startswith("operations."):
            primitive = topic.partition(".")[2] or None
            result["instances"] = [
                {
                    "id": op.semantic_base,
                    "name": op.name,
                    "inputs": list(op.inputs),
                    "outputs": list(op.outputs),
                }
                for op in sorted(artifact.arch.operations, key=lambda op: op.name)
                if f"operations.{op.semantic_base}" in topics()
                and (primitive is None or primitive == op.semantic_base)
            ]
    return result


def entity_documentation(kind: str, entity) -> dict:
    """Use explicit primitive/provider contracts; never infer global roles from callers."""
    missing = {"available": False, "role_source": "unknown", "topics": []}
    primitive = getattr(entity, "semantic_base", None) if kind == "operation" else None
    topic = f"operations.{primitive}"
    if primitive and topic in topics():
        entry = topics()[topic]
        text = entry["text"]
        ports = re.search(r"^Ports: (.+)$", text, re.M)
        roles = re.findall(r"\b\d+=([A-Za-z_]+):", ports.group(1)) if ports else []
        if ports:
            # Result descriptions occur after the semicolon, outside the input list.
            roles = re.findall(r"\b\d+=([A-Za-z_]+):", ports.group(1).split(";")[0])
        summary = (
            text[ports.end() :].strip().split("\n\n")[0]
            if ports
            else _summary(topic, entry)
        )
        return {
            "available": True,
            "summary": " ".join(summary.split()),
            "input_roles": roles,
            "role_source": "declared",
            "effects": [],
            "topics": [topic],
        }
    if kind == "environment" and entity.name in ("pc_read", "pc_write"):
        read = entity.name == "pc_read"
        if (entity.inputs, entity.outputs) == (([], [64]) if read else ([64], [])):
            return {
                "available": True,
                "summary": (
                    "Read the current instruction address."
                    if read
                    else "Set the reported next PC; execution still consumes supplied words in order."
                ),
                "input_roles": [] if read else ["target"],
                "role_source": "declared",
                "effects": ["pc.read" if read else "pc.write"],
                "topics": ["environment.pc", "effects"],
            }
    return missing


def instruction_digest(instruction) -> str:
    return hashlib.sha256(
        json.dumps(to_serializable(instruction), sort_keys=True).encode()
    ).hexdigest()


@lru_cache(maxsize=1)
def operand_metadata() -> dict:
    return json.loads(
        files("utils.adl")
        .joinpath("resources/operand_metadata.json")
        .read_text("utf-8")
    )


def operand_interpretations(instruction) -> dict:
    entry = operand_metadata().get(instruction.name)
    if entry is None or entry["definition_digest"] != instruction_digest(instruction):
        return {}
    return deepcopy(entry["operands"])
