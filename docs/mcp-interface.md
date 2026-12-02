# ADL MCP interface

The interface supports authoring without transferring the complete base
architecture through an agent's context. Backend/package version is
`lira-tools-0.1.0`, with wire `contract_version: 1`. The native IR is pinned to
`df368c2ae3030b8545d9ce5f004c7c434eefb4e8`.

## Authoring sequence

A host may supply an already loaded workspace handle. Start directly with
`adl_query(architecture=handle, view="summary")` in that case. The top-level
`base_digest` identifies the selected artifact, including when the handle is
for a composed architecture. The `summary` contains the architecture name,
instruction, operation and snippet counts, and a map of register file names
to their register counts. Use the default entity view for filters, selected
fields, byte budgets and pagination. Standalone clients can obtain a handle
using steps 1 and 2.

1. Call `adl_describe()` for available bases, topic IDs and limits.
2. Call `adl_open(base_id="aarch64", expected_digest=...)`, using the advertised
   SHA-256. The result includes `architecture: {handle, digest}`, `source_revision`,
   `base_id`, architecture counts in `summary`, and session `usage`. A wrong ID
   or digest allocates nothing. Identical content reuses a handle.
3. Look up relevant topics in `operations`, `authoring.integer`, `grammar.statement`, and `effects`
   through `adl_describe(topic=..., architecture=handle)`. The complete compact
   catalogue covers all 37 integer primitives. Request `operations.div_u`, for
   example, for precisely one detailed entry.
4. Retrieve exact definitions with `adl_query`. Batch `refs` can span entity
   kinds. `fields` selects `attributes`, `signatures`, `signature_diagnostics`,
   `definition`, `operands`, `encoding`, `registers`, and `execution`.
   `fields=[]` returns identifiers only. Facts are included for applicable kinds.
   Structured filters are available as an alternative to batch refs.
   Dependency expansion is explicit
   with `expand_dependencies=true`, includes roots, sorts by kind/name and uses
   item pagination. `adl_dependencies` provides detailed edges and
   missing-reference information; `adl_inspect` provides instruction and register details.
5. Call `adl_prepare_encoding(base, instruction, fixed_bits, operands, peers)`
   to build the native layout. Supply width 32, a nonzero mask and its fixed
   value. The mask and operand fields must cover all 32 bits without overlap. Each
   operand has a name, least-significant bit (`lsb`) and width, in semantic
   input order. The tool checks for encoding collisions against the base and
   any reservations supplied in the optional `peers` list. The result gives
   the base digest, fixed-bit encoding, and draft YAML with any missing encoding
   helpers and an empty semantic body. Preparing a draft allocates no architecture
   handle. Fill in the instruction's behavior before submitting the fragment.
6. Submit `adl_compose(base=handle, fragments=[{"fragment": yaml_text}])`.
   Each fragment defines one instruction. Composition validates all entries
   against the base and previous entries before retaining anything; a separate
   `adl_validate` call is optional. Encode and execute using the new handle.
7. Call `adl_check_cases(architecture=handle, cases=[...])` on the composed
   handle. Each case has a unique `id`, an `initial_state`, named instruction
   `steps` with raw operands, and one `expected_trace` entry per step.
   Each expectation pairs the instruction name with `changes` containing the
   exact differences from the preceding state. For example,
   `{"instruction":"XUADD64","changes":{"pc":4,"registers":{"X":{"x0":5}}}}`
   expects only PC and `x0` to change. List changed registers by name and
   their new values. Use `{}` when nothing changes. The same fields are valid
   in `initial_state`, where omitted values start at zero.
   Include each changed register alias shown by `adl_execute` in the expected changes.
   A passing case returns `trace_state` for every step with
   the encoded word, decoded operands, and observed changes.

   Each case starts fresh. Up to 64 steps total can be compared in one request.
   A mismatch includes the zero-based step, encoded word, decoded operands,
   field, expected value and observed value. Unsupported effects and invalid
   inputs carry diagnostics. Execution diagnostics identify the case step and
   its encoded word. Each case report counts the steps that executed, including
   a step that produced a mismatch. The response identifies the checked digest.

## Documentation boundary

A topic response contains `documentation` with `topic`, `documentation_version`,
`source_revision`, `documentation_base_revision`, `source_hashes`, `media_type`,
`path`, and `text`. Relative Markdown links resolve from `path` in the source
repository. When a selected architecture is supplied, shared topics also include
its name and exact-text digest. Operation topics include actual declared
`instances` with primitive ID, native name and positional input/output widths.
Omitting the architecture omits availability rather than inventing typed names.

`operations.<primitive_id>` resolves to one entry before response construction.
Unknown topic IDs return a `topic` diagnostic and no reference text. The overview
lists every exact ID. Additional topics are `schema.fragment` (JSON Schema for
native YAML), `example.XUADD64`, `example.XBSEL64`, and the provider's
`example.integer_saturating_add`. The schema describes serialization; cross-field
and semantic rules are checked by validation.

Generated topics are packaged from LIRA's shared `operation_docs` provider,
without maintaining a second set of primitive semantics in this repository.
The documentation base and evaluated implementation revisions are recorded
separately. To regenerate from the documentation checkout:

```sh
python tools/sync_lira_resources.py /path/to/LIRA
```

The command verifies installed primitive/statement-serializer hashes against the
provider's audited metadata, resolves topics by exact ID, and packages the base
from its pinned Git object only after verifying its digest. The runtime needs
neither the checkout nor network access. Regenerated resources must be reviewed
with their metadata when updating the dependency.

## Evaluating helpers

`adl_evaluate` runs an operation or snippet from the selected architecture.
Pass a target with its kind and name, positional unsigned inputs, and
`enc_base` when an encoding helper reads that dynamic constant. The response
includes the input and output widths, hexadecimal values and executed statement
count. Evaluation checks the reachable helper bodies for scalar, state-free
operations before running them.

## Validation evidence

`adl_validate` derives `encoding: {width, mask, value}` from the fragment.
`expected_encoding` optionally asserts those values. `reservation` is an input
alias and an output alias for `encoding`; do not supply both input names.
Composition also accepts an optional `instruction` assertion.

Successful validation and each composition validation entry report:

| Field | Meaning |
| --- | --- |
| `model_validity` | Structural signatures, references and fragment rules |
| `encoding_checks` | Layout/collision checks and bounded native round-trip evidence |
| `execution_support` | Static support for semantics and reachable helpers |

Checks carry their own diagnostics. `encoding_checks` includes `samples` and
`accepted_samples`; its status can be `passed`, `failed`, `inconclusive`, or
`not_checked`. No accepted boundary sample means **inconclusive**, since valid
interior operands may exist. Use `adl_encode` and `adl_decode` for concrete
witnesses. Passing samples do not prove all encodings or architectural semantics.
An invalid model prevents sampling and reports `not_checked` unless an encoding
error is already known. Invalid models/encodings fail validation and allocate
nothing. An inconclusive sample search permits composition.

Declared scalar environment effects and floating-point operation
references can be structurally valid while `execution_support.supported=false`.
They remain composable and decodable. The interpreter preflights each instruction
and reports unsupported effects before executing it. Scalar statement/width and
fragment bounds apply. PC read,
write and conditional PC hooks use the same signatures in validation and runtime.
Zero-operand bodies are validated, and equivalent empty-layout encoders are
checked by signature and native behavior rather than helper spelling.

## Output defaults

Tools use compact output by default:

| Call | Default | Explicit alternative |
| --- | --- | --- |
| `adl_compose` | `include_text=false` | `include_text=true` |
| `adl_execute` | `trace_mode="changes"` | `trace_mode="full"` |
| `adl_export` | Resource identity/link | `include_text=true` |
| `adl_describe` | Compact topic/base index | Read individual example/reference topics |

When `initial_state` supplies multiple views of a register, the overlapping bits
must agree. Property order has no effect on the initialized value.

`adl_export` returns `architecture: {handle, digest}` and
`resource: {uri, name, mime_type, size}` plus an MCP `resource_link` content block.
Hosts download the exact YAML using `resources/read` at
`adl://artifacts/{handle}/architecture.yaml`. Resources expire on release/session
close. Composed artifacts remain independent after releasing their bases.
`adl_load(text, format)` provides explicit full-YAML import.

Service JSON response payloads have a fixed 256 KiB limit. An oversized result
is replaced by an explicit failure containing `output_bytes`,
`max_response_bytes`, and `retrieval` (tool/arguments and an artifact URI when
available). Use exact topics, smaller item pages, selected fields, or export.
Oversized execution can be retried with the original arguments and
`trace_mode="none"`. The response includes retry arguments when they fit within
the limit and an artifact link when the arguments are too large. YAML
definitions/text are never partially returned. MCP artifact downloads
deliberately bypass the tool payload limit and use the
8 MiB artifact bound. If an explicit composition text response exceeds the limit,
the validated artifact is already retained and its export path is returned.
Oversized `adl_prepare_encoding` responses include an exact JSON result URI.

Stdio requests use one UTF-8 JSON message per line. The line limit is 64 MiB plus 16 KiB for the request envelope, including JSON
escapes. Each fragment has its own 8 MiB input limit. Oversized lines produce a JSON-RPC parse
error with a null ID. The server resumes reading at the next line.

All tools publish typed input/output schemas and versioned diagnostic envelopes.
Validation findings use `isError=false`; invocation, capacity and response-size
failures use `isError=true`. The `yaml` format, `reservation`, and
`include_definition` aliases are accepted. See the
[retrieval guide](mcp-retrieval.md) for bounded pages and result resources.
