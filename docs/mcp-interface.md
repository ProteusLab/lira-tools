# ADL MCP interface

The interface supports authoring without transferring the complete base
architecture through an agent's context. Backend/package version is
`lira-tools-0.1.0`, with wire `contract_version: 1`. The native IR is pinned to
`df368c2ae3030b8545d9ce5f004c7c434eefb4e8`.

## Authoring sequence

A host may supply an already loaded architecture handle. Standalone clients obtain one with the first two calls below.

1. Call `adl_describe()` for available bases, topic IDs and limits.
2. Call `adl_open(base_id="aarch64", expected_digest=...)`, using the advertised
   SHA-256. The result includes `architecture: {handle, digest}`, `source_revision`,
   `base_id`, architecture counts in `summary`, and session `usage`. A wrong ID
   or digest allocates nothing. Identical content reuses a handle.
3. Look up relevant topics in `operations`, `authoring.integer`, `grammar.statement`, and `effects`
   through `adl_describe(topic=..., architecture=handle)`. The complete compact
   catalogue covers all 37 integer primitives. Request `operations.div_u`, for
   example, for precisely one detailed entry.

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

## Output defaults

Tools use compact output by default:

| Call | Default | Explicit alternative |
| --- | --- | --- |
| `adl_export` | Resource identity/link | `include_text=true` |
| `adl_describe` | Compact topic/base index | Read individual example/reference topics |

`adl_export` returns `architecture: {handle, digest}` and
`resource: {uri, name, mime_type, size}` plus an MCP `resource_link` content block.
Hosts download the exact YAML using `resources/read` at
`adl://artifacts/{handle}/architecture.yaml`. Resources expire on release/session
close.
`adl_load(text, format)` provides explicit full-YAML import.

Service JSON response payloads have a fixed 256 KiB limit. An oversized result
is replaced by an explicit failure containing `output_bytes`,
`max_response_bytes`, and `retrieval` (tool/arguments and an artifact URI when
available). Read an individual documentation topic or use the export resource.
YAML definitions/text are never partially returned. MCP artifact
downloads deliberately bypass the tool payload limit and use the
8 MiB artifact bound.

Stdio requests use one UTF-8 JSON message per line. The line limit allows JSON
escaping of a full 8 MiB YAML string. Oversized lines produce a JSON-RPC parse
error with a null ID. The server resumes reading at the next line.

All tools publish typed input/output schemas and versioned diagnostic envelopes.
Invocation, capacity and response-size failures use `isError=true`.
