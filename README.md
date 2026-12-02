# lira-tools

The native AArch64 ADL service uses the repository’s scalar reference interpreter and the pinned LIRA IR.

## Install and launch

From the repository root, in an active virtual environment, run

```bash
python -m pip install '.[mcp,test]'
lira-adl-mcp
```

The second command starts a local stdio MCP server. Each process owns its
own handles; closing it destroys all loaded architectures. The service can
also be used without MCP:

```python
from interpreter import Machine
from utils.mcp import AdlSession

session = AdlSession()
overview = session.adl_describe()
pinned = overview["bases"][0]
opened = session.adl_open(pinned["base_id"], pinned["digest"])
base = opened["architecture"]["handle"]
catalogue = session.adl_describe(topic="operations", architecture=base)
conventions = session.adl_describe(topic="authoring.integer", architecture=base)
detail = session.adl_describe(topic="operations.div_u", architecture=base)
```

`Machine` is the reference interpreter entry point. `adl_load` expects the
exact text of a native LIRA `Arch` YAML document as an explicit import. It accepts no filesystem
path. Normal authoring uses `adl_open("aarch64", expected_digest)` and leaves the
full architecture on the server. The bundled pinned AArch64 base is the file
`archs/aarch64/aarch64.yaml` from the source revision above; its exact text
digest is returned by `adl_load`. A small derived base used by the tests is
at [utils/mcp/tests/fixtures/base.yaml](utils/mcp/tests/fixtures/base.yaml).
The pinned full base has SHA-256
`b223ede2269dd2b197b31b5c990a381403a53bf5498efd796e8e33cf264ba7ab`.

## Native fragments

Fragments are YAML mappings containing `instructions`, `snippets`, and
`operations`. They may reference existing base helpers or add native helpers.
They cannot define or replace register files, environment functions, tables,
or base instructions. One fragment defines one instruction. Two passing
examples are [XUADD64](utils/adl/examples/XUADD64.yaml) and
[XBSEL64](utils/adl/examples/XBSEL64.yaml). Each uses a 32-bit experimental
encoding and the base's native decode/encode snippets and integer operations.
These bit patterns are checked against the pinned base, not reserved by Arm.
Encodings use native `decode_field_<offset>_<width>` and
`encode_<offset>w<width>_...` layouts whose fields cover exactly the variable
bits of the reservation.

The two example reservations are:

| Instruction | Width | Mask | Value |
| --- | ---: | ---: | ---: |
| XUADD64 | 32 | `0xffe0fc00` | `0x00200000` |
| XBSEL64 | 32 | `0xffe08000` | `0x00400000` |

The fixed case uses 64-bit scalar X registers. Register 31 reads as zero and
discards writes in these instruction semantics, preserving the base's SP
storage. Every source is read before the write. PC advances by four modulo
`2**64` unless an instruction uses the supported `pc_write` hook.

## MCP tools

| Tool | Arguments | Success payload |
| --- | --- | --- |
| `adl_describe` | optional `topic`, `architecture` | compact overview with base/topic IDs, or one exact documentation section |
| `adl_open` | `base_id`, `expected_digest` | architecture handle/digest, source revision, summary, usage |
| `adl_load` | `text`, optional `format` | `architecture: {handle, digest}`, `usage` |
| `adl_artifacts` | none | retained handles, digests, text sizes, `usage` |
| `adl_release` | `architecture` | `released`, `usage` |
| `adl_export` | `architecture`, optional `include_text=false` | identity, downloadable resource link; exact YAML text on explicit request |
| `adl_validate` | `base`, `fragment`, optional `expected_encoding` (legacy `reservation`) | digests, derived encoding, independent model/encoding/execution checks |
| `adl_compose` | `base`, ordered `fragments`, optional `include_text` | `architecture: {handle, digest, text?}`, `usage`, ordered `validation` reports |
| `adl_inspect` | `architecture`, optional `instruction`, `offset`, `limit` | register names, operand definitions, constraints, static execution support, encodings, pagination |
| `adl_encode` | `architecture`, `instruction`, `operands` | hexadecimal `word` |
| `adl_decode` | `architecture`, `words` | decoded instruction names, raw operands, words |
| `adl_execute` | `architecture`, `words`, optional `initial_state`, `trace_mode` | `trace_state`, `final_state`, `completed_steps` |
| `adl_query` | `architecture`, optional kind/name/attribute/signature/uses filters, batch `refs`, `fields` (including `documentation`), `expand_dependencies`, `include_definition`, pagination | matching definitions, linked documentation, signatures, optional native YAML |
| `adl_dependencies` | `architecture`, `target: {kind, name}`, optional `direction`, `transitive`, pagination | dependency or caller closure, distances, reference locations, missing definitions |
| `adl_explain_call` | `architecture`, `caller`, `callee`, pagination | direct semantic calls, positional arguments, widths, operand/value origins, results |
| `adl_evaluate` | `architecture`, `target`, positional `inputs`, optional `enc_base` | scalar helper inputs/outputs, signature, statement count |

See the [MCP interface](docs/mcp-interface.md) for request and response examples.
