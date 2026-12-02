# lira-tools

Installable native LIRA tools for local AArch64 ADL validation, composition,
encoding, and interpretation. The tools use the repository’s scalar reference interpreter. The Python IR
and bundled AArch64 description are pinned to LIRA revision
`df368c2ae3030b8545d9ce5f004c7c434eefb4e8`. The backend version is
`lira-tools-0.1.0`. See the [MCP interface](docs/mcp-interface.md) for the
authoring workflow and tool behavior.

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

## Source layout

- `interpreter/` provides the reference `Machine` interpreter.
- `utils/adl/` provides reusable ADL parsing, validation, composition,
  exploration and helper evaluation, with its examples and resources.
- `utils/mcp/` provides the tool session, bounded retrieval, optional MCP
  transport, protocol models and service/MCP tests. Run the server with
  `python -m utils.mcp` or `lira-adl-mcp`.
- `lira_adl/` provides compatibility imports and the previous MCP module entry
  point for existing callers.
- `cpp/` and `lib/` provide C++ generation and shared generator infrastructure.

The interpreter depends on the LIRA IR. The ADL utilities use the interpreter;
the MCP adapter uses the ADL utilities. Backend APIs and Python tool sessions
work without the optional MCP transport dependencies. The ADL package exposes
`parse_arch`, `parse_fragment`, `validate_fragment`, `validation_report`,
`combined_arch`, `compose_text`, `ArchitectureIndex`, `evaluate_helper` and
`fragment_schema` for direct use without a tool session.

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

The tools return `status` (`passed`, `failed`, or `unsupported`),
`diagnostics`, `contract_version`, and `backend_version`. Diagnostic entries
have stable `code`, field-specific `location`, and actionable `message`.
Expected invalid YAML/candidate findings from load, validate, and compose
return `isError=false` with `failed` or `unsupported`. Invalid handles,
exhausted capacity, malformed tool arguments, and failed encode/decode/execute
calls return `isError=true`. Structured failures retain the same envelope.
Tool discovery publishes nested input schemas and discriminated
success/failure output schemas; the server validates its responses.

| Tool | Arguments | Success payload |
| --- | --- | --- |
| `adl_describe` | optional `topic`, `architecture` | compact overview with base/topic IDs, or one exact documentation section |
| `adl_open` | `base_id`, `expected_digest` | architecture handle/digest, source revision, summary, usage |
| `adl_load` | `text`, optional `format` | `architecture: {handle, digest}`, `usage` |
| `adl_artifacts` | none | retained handles, digests, text sizes, `usage` |
| `adl_release` | `architecture` | `released`, `usage` |
| `adl_export` | `architecture`, optional `include_text=false` | identity, downloadable resource link; exact YAML text on explicit request |
| `adl_inspect` | `architecture`, optional `instruction`, `offset`, `limit` | register names, operand definitions, constraints, static execution support, encodings, pagination |
| `adl_query` | `architecture`, optional `view="summary"` or kind/name/attribute/signature/uses filters, batch `refs`, `fields` (including `documentation`), `expand_dependencies`, `include_definition`, pagination, `max_bytes`, `cursor` | selected architecture digest and counts in summary view, or matching definitions, documentation, signatures, optional native YAML and bounded continuation in entity view |
| `adl_dependencies` | `architecture`, `target: {kind, name}`, optional `direction`, `transitive`, pagination, `max_bytes`, `cursor` | dependency or caller closure, distances, reference locations, missing definitions |
| `adl_explain_call` | `architecture`, `caller`, `callee`, pagination, `max_bytes`, `cursor` | direct semantic calls, positional arguments, widths, operand/value origins, results |
| `adl_evaluate` | `architecture`, `target`, positional `inputs`, optional `enc_base` | scalar helper inputs/outputs, signature, statement count |
| `adl_validate` | `base`, `fragment`, optional `expected_encoding` (legacy `reservation`) | digests, derived encoding, independent model/encoding/execution checks |
| `adl_prepare_encoding` | `base`, `instruction`, `fixed_bits`, ordered `operands`, optional `peers` | editable native fragment with encoding helpers and an empty semantic body |
| `adl_check_cases` | `architecture`, `cases` with per-step `changes` | candidate digest, verdict, observed change trace for passing cases using `changes`, first mismatch on failure |
| `adl_compose` | `base`, ordered `fragments`, optional `include_text` | `architecture: {handle, digest, text?}`, `usage`, ordered `validation` reports |
| `adl_encode` | `architecture`, `instruction`, `operands` | hexadecimal `word` |
| `adl_decode` | `architecture`, `words` | decoded instruction names, raw operands, words |
| `adl_execute` | `architecture`, `words`, optional `initial_state`, `trace_mode` | `trace_state`, `final_state`, `completed_steps` |

`fragments` entries contain `fragment` and optional `expected_encoding` and
`instruction` assertions. The instruction and encoding are derived from YAML.
`expected_encoding` contains `width`, `mask`, and `value`; the legacy
`reservation` name remains accepted. Supplying both aliases is rejected. Operand mappings use the
instruction's raw encoding field names. For example, XUADD64 uses
`{Rm, Rn, Rd}`. Inspect an instruction to discover operand names, unsigned
widths/ranges, and the native text of encode/decode constraints. Inspection
defaults to 100 instructions; use `next_offset` to request the next page.
The maximum page size is 200. Static execution support reports unavailable
constructs and helpers; runtime operand validity is checked separately.

`initial_state` and `expected_trace[].changes` use the same named fields,
for example `{"registers":{"X":{"x0":"0x1","sp":"0x1000"}},"pc":"0x0"}`.
Omitted initial values start at zero. Each step supplies the new values of
exactly the registers and `pc` that changed. An empty `{}` describes a step
with no changes. Discover register names with `adl_inspect`.
Words and state inputs accept unsigned integers or hexadecimal strings;
word/state outputs use hexadecimal strings.

Execution always consumes words in supplied order in a fresh machine.
Writing PC changes the reported PC; it does not fetch another instruction
or branch within the word list. `adl_decode` checks decoding constraints
without executing instruction semantics, including unsupported semantics.
Both tools accept 1..64 words. Step indices are zero based.

`trace_mode` selects the representation of `trace_state` and `final_state`:

- `full`: each `trace_state` entry contains a complete `state`;
  `final_state` is the complete state after the last instruction.
- `changes` (the default): each `trace_state` entry contains `changes` relative to the
  preceding step; `final_state` contains the net changes relative to the
  initial state. Both use named register updates and include PC only when it
  changed. Registers restored to their initial values are omitted from the
  final diff. An empty diff is `{"registers": {}}`.
- `none`: `trace_state` is empty; `final_state` is complete.

The execution response uses `trace_state` in place of the former `trace` key.
Successful execution always returns `final_state` and `completed_steps`.
If a step fails, the result includes `failed_step`, `completed_steps`, the
completed `trace_state` in the requested mode, and `final_state` for the last
completed step in that same mode. Partial writes from the failing instruction
are excluded; failure before the first step yields an empty final diff in
changes mode. Invalid input is checked before execution or decoding and
therefore has no partial execution state. If a valid
32-bit word cannot be decoded, decoding reports `failed_step` and any
previously decoded words.

Composition omits YAML text by default. `adl_export` returns a resource URI
and MCP resource link; hosts can download it through `resources/read` without
putting the full YAML in ordinary tool results. `include_text=true` explicitly
requests raw YAML in composition or export. Tool response payloads have a fixed
256 KiB JSON limit: oversized output returns `response_size`, its serialized
size, and a retrieval path. Native YAML is never truncated. Artifact resource
reads are deliberate downloads and are bounded by the 8 MiB artifact limit. Identical exact YAML text reuses its existing handle, including at
capacity. `adl_artifacts` lists retained artifacts and `usage` reports current
and maximum artifact counts and retained UTF-8 bytes. `adl_release` frees
capacity and invalidates that handle; repeated release returns `released=false`.
Composed artifacts remain usable after their base handle is released.

The exact `adl_describe` response is checked against
[describe.json](utils/mcp/tests/fixtures/describe.json). The server's
`adl_open`, `adl_load` and `adl_compose` tools are annotated as effectful; `adl_release`
is destructive and idempotent because it invalidates a handle. Other tools
are read only. Limits are 8 MiB per YAML input, 64 execution steps, eight
retained artifacts, and 64 MiB retained text per process.
Execution also has a 100,000 native statement budget and a 64 helper call
depth bound.

## Documentation and bounded retrieval

`adl_describe(topic="index")` returns topic summaries and resolvable related-topic
IDs. New guides cover `authoring.registers`, `authoring.encoding`, and
`environment.pc`. Query `fields=["documentation", "signatures"]` for declared
primitive argument roles, effects and links. An undocumented entity reports
`available=false`, rather than inferred global roles. Upstream helper examples
are adapted to the pinned parser and identify that adaptation in their metadata.

`adl_inspect` and query's `operands` field expose optional `interpretation`:
signed/scaled offsets, PC basis, and register-31 roles. `null` means unavailable.
Interpretation metadata is checked against the exact instruction definition;
raw encoding ranges and inputs do not change. Current curated entries cover
CBZ/CBNZ (32 and 64 bits) and the example CBEQ_64_regs.

```python
page = session.adl_query(
    base, kind="operation", fields=["definition", "documentation"],
    limit=200, max_bytes=12000,
)
assert page["status"] == "passed", page["diagnostics"]
if page["next_cursor"]:
    following = session.adl_query(base, cursor=page["next_cursor"])
```

Query, dependencies and call explanations accept a `max_bytes` budget from
2048 through 262144 bytes. It conservatively accounts for the MCP result body,
including both JSON-text content and structured content, excluding JSON-RPC
framing. Complete items are returned with `next_cursor` and explicit `omissions`.
Continue with the same `architecture`, `cursor`, and optional `max_bytes` only;
original filters, projection, expansion and item limit are retained. Changing
the byte budget is allowed. `target` or `caller`/`callee` are required only on
the initial request. Calls without budgets retain their offset/limit behavior.

If one complete item cannot fit, the `response_size` failure provides
`retrieval.uri` for the exact requested JSON page, including selected diagnostics
and definitions. Download it through MCP `resources/read` at
`adl://results/{token}/result.json`. When the recovery includes a cursor, the
provided tool and arguments retry the request with the largest budget.
Oversized offset/limit retrieval calls use the same exact-result recovery.

Continuations and JSON resources belong to one session and expire when their
architecture is released or the session closes. Retention uses bounded LRU
caches: 128 continuations and 16 JSON results, with at most 64 MiB of JSON text
in addition to the architecture-artifact limits. Evicted tokens report explicit
expiry; restart the original request. Identical results are deduplicated.

Framework argument-validation errors now return the same structured versioned
envelope as service errors. Malformed fragment properties identify paths such
as `fragment.snippets[0].attributes` or
`fragments[0].fragment.snippets[0].attributes`; rejected candidates allocate
no architecture artifact. See [the retrieval guide](docs/mcp-retrieval.md).

## Explore and try native helpers

`adl_query` discovers instructions, operations, snippets, floating-point
operations, register files, environment functions, integer tables, and system
registers. Names are exact unless `name_contains` is supplied (case insensitive).
Attribute filters require all listed attributes. `inputs` and `outputs` filter
exact positional width signatures, including empty lists. Results are sorted by
name and paginated with `offset`, `limit`, and `next_offset`; the default limit
is 50 and the maximum is 200. Full native YAML is included only when
`include_definition=true` or `fields` contains `definition`. Batch `refs` accept
exact `{kind, name}` identifiers across entity kinds. `fields` projects selected
facts; instruction `operands`, `encoding` and `execution`, and register-file
`registers` provide the details also available through `adl_inspect`.
`expand_dependencies=true` includes the transitive closure and paginates the
combined result; expansion is off by default. Queries describe loaded definitions even when their
semantics are unavailable to the interpreter.

For example, with the pinned full AArch64 base loaded:

```python
# Find instructions using this helper, including through other helpers.
examples = session.adl_query(
    base, "instruction",
    uses={"kind": "operation", "name": "decode_bit_masks_64"},
    include_definition=True,
)

# Retrieve the helper's native definition and exact positional signature.
helper = session.adl_query(
    base, "operation", name="decode_bit_masks_64", include_definition=True,
)

# Trace its complete dependency closure, or set direction="callers".
dependencies = session.adl_dependencies(
    base, {"kind": "operation", "name": "decode_bit_masks_64"},
)

# The instruction's operand order is N, immr, imms; this call passes N, imms, immr.
call = session.adl_explain_call(
    base,
    {"kind": "instruction", "name": "AND_64_log_imm"},
    {"kind": "operation", "name": "decode_bit_masks_64"},
)

# Evaluate the helper directly, without an instruction encoding or machine state.
masks = session.adl_evaluate(
    base, {"kind": "operation", "name": "decode_bit_masks_64"}, [1, 7, 0],
)
assert masks["outputs"] == ["0xff", "0xff"]
```

`uses` follows both semantic and encoding references; set `transitive=false` to
select direct users. Dependency traversal reports shortest distances and native
reference locations. It terminates on cycles and marks missing definitions with
`exists=false`. Callers of a referenced missing helper can also be queried.
Closures include encoding/constraint snippets, integer tables, register accesses,
register alias declarations, and implicit FPU control/status bindings.

Call explanations cover direct semantic calls from instructions and snippets to
operations, floating-point operations, and environment functions. They distinguish
raw operand origins, positional snippet inputs, constants, dynamic constants,
computed values, and undefined references. A computed origin points to its
producing statement and input values. These are native call-site observations;
the tools do not invent global semantic argument names or prove that a model
matches Arm. Encoding helper calls are exposed through dependency queries.

Operation signatures are declared by the ADL. Snippet signatures use their native
operation/encoding callers where available; identical signatures are grouped with
a caller count and a representative source location. Otherwise, widths are
inferred from the body, with diagnostics when positional ports have gaps or
conflicts. An ambiguous snippet signature must be evaluated through its owning
operation instead.

Evaluation supports operations and snippets with at most 128 inputs and outputs,
each 1..128 bits. It validates the complete reachable scalar helper closure before
running in a fresh machine, rejects all register, environment, FP, and vector
effects, and uses the statement/depth budgets above. Integer tables are supported.
Native encoding snippets using `dyn_const enc_base` require the optional 32-bit
`enc_base`; other dynamic constants are unavailable. Results are ordered
hexadecimal values, including multiple outputs. No architecture handle is allocated
or mutated. The Python service remains usable without MCP or Pydantic.

## Verification and scope

```bash
python -m pytest -q
```

The suite covers composition, collisions, malformed and conflicting helpers,
decode failures, prestate aliasing, register 31, PC wrap, fresh state, session
isolation, schema validation, artifact capacity recovery, compact traces,
partial failures, and real MCP stdio round trips with the 2.3.0 client SDK.
Discovery tests also cover dependency cycles, missing references, reordered
arguments, helper isolation, and scalar/table/encoding-helper evaluation. Model validation reports `model_validity`, `encoding_checks`, and
`execution_support` independently. Declared scalar environment/FP effects can
be composed even when unavailable for execution. Encoding sampling reports
`inconclusive` when no boundary sample is accepted; it does not claim that no
valid operand exists. Scalar integer operations and PC hooks are executable. Memory effects, floating
point, scalable vector statements, and other environment hooks are reported
as unsupported. This package does not require LLVM, QEMU, or hardware support
for the experimental encodings.
