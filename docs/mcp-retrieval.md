# Agent documentation and retrieval interfaces

The MCP tools support documentation navigation and bounded retrieval.
Use offset/limit pagination or byte budgets with continuation cursors to retrieve
complete items. See the [interface guide](mcp-interface.md) for the authoring
workflow, validation reports and output defaults.

## Documentation navigation

```python
adl_describe(topic="index", architecture=h)
adl_describe(topic="authoring.encoding", architecture=h)
adl_describe(topic="authoring.registers", architecture=h)
adl_describe(topic="environment.pc", architecture=h)
```

The index's `documentation.entries` contains `topic`, `summary` and
`related_topics`. All references resolve through `adl_describe`. Existing
documentation topics also include summaries and related references. The new
guides explain the native encoding-helper name/layout rules, explicit XZR/SP
handling, and PC hooks versus sequential word execution.

The upstream integer-helper examples contained an unsupported snippet
`attributes` property. Packaging and runtime consumption apply an idempotent
adaptation that removes only that property before `seq`; operation attributes
are retained. Affected topics carry an `adaptations` declaration and retain
their upstream source provenance. Both advertised helper examples are tested
by merging them into an architecture and evaluating the saturating-add helper.

## Definition-linked explanations

```python
adl_query(
    architecture=h,
    refs=[{"kind": "operation", "name": "eq_64"}],
    fields=["signatures", "documentation"],
)
```

The `documentation` field returns declared primitive input roles, a summary,
effects, `role_source="declared"`, and exact topic references. PC hooks have
explicit documentation tied to their supported signatures. Other entities
return `available=false`, `role_source="unknown"` and no invented effects or
roles. Native definitions and signatures are independently selectable.
Descriptions come from packaged documentation and explicit bindings, without
an LLM or network lookup at runtime.

## Bounded complete-item pages

```python
adl_query(
    architecture=h, kind="instruction", fields=["definition"],
    limit=100, max_bytes=12000,
)
adl_query(architecture=h, cursor=returned_cursor, max_bytes=8000)

adl_dependencies(
    architecture=h,
    target={"kind": "instruction", "name": "CBZ_64_compbranch"},
    max_bytes=8000,
)
adl_dependencies(architecture=h, cursor=returned_cursor)

adl_explain_call(
    architecture=h,
    caller={"kind": "instruction", "name": "CBZ_64_compbranch"},
    callee={"kind": "environment", "name": "pc_write"},
    max_bytes=8000,
)
adl_explain_call(architecture=h, cursor=returned_cursor)
```

`max_bytes` is an integer from 2048 through 262144. A conservative JSON-size
calculation includes text-content escaping and the duplicate structured
representation. It budgets the MCP result body, not outer JSON-RPC framing or
model-context tokens. Initial item limits still apply.

Successful bounded pages add:

```json
{
  "next_cursor": "opaque-token-or-null",
  "omissions": [
    {
      "reason": "page_budget",
      "message": "Additional complete items are available through next_cursor."
    }
  ]
}
```

`page_limit` identifies remaining entries beyond the requested item count.
The terminal page has a null cursor and empty omissions. `next_offset` reflects
the actual returned item count. Continuations preserve filters, selected fields,
expansion and the original item limit, and bind to the tool, handle and digest.
Only architecture, cursor and optional max_bytes belong on a continuation
request; a new non-default filter/target is rejected. A budget may be changed
between pages or omitted to inherit the preceding budget. Responses preserve
whole YAML definitions and call/dependency records.

An item too large to fit produces `response_size`, not a successful empty page
with a cursor that cannot advance. `retrieval.uri` exposes the exact requested
JSON page, including requested execution diagnostics. Oversized offset/limit
pages also provide exact JSON recovery.
The retry arguments carry a cursor and the largest allowed byte budget. If the
item exceeds that budget too, read its resource instead.
Requests whose filters exceed the 128 KiB cursor storage limit can recover the
exact page through `resources/read` and continue with the original filters and
the recovered `next_offset`.

MCP advertises `adl://results/{result}/result.json` with application/json.
Read it through `resources/read` in the same session. Result resources and
cursors expire on parent release/session close or bounded LRU eviction. Limits
are 128 cursors, 16 JSON resources and 64 MiB of cached JSON text. Restart the
original request after explicit cursor/resource expiry. Architecture-artifact
usage has independent retention limits.

## Operand interpretation

`adl_inspect` and query `fields=["operands"]` return `interpretation=null` when
no authoritative metadata matches. Metadata is fingerprinted against the
complete serialized instruction, so reusing a name for a changed definition
does not attach a stale interpretation. Curated entries currently cover CBZ
and CBNZ in 32/64-bit forms and CBEQ_64_regs, with source references in
`utils/adl/resources/operand_metadata.json`.

For the matching CBEQ instruction, `imm9` keeps its raw unsigned range 0..511
and adds:

```json
{
  "kind": "pc_relative_offset",
  "signed": true,
  "scale": 4,
  "pc_basis": "instruction_address"
}
```

Thus raw 511 means -4 bytes. Rt/Rm interpretations identify the X register file
and `register_31="zero"`. No raw operand conversion or instruction behavior is
changed by this metadata.

## Consistent errors

SDK argument failures return a LIRA envelope with status, diagnostics,
contract_version and backend_version and MCP isError=true. Diagnostic locations
follow caller fields such as `operands.imm9`, `words[0]`, or
`initial_state.registers.X.x0`; internal union-branch names and rejected values
are omitted. Duplicate union errors collapse by caller location.
Retrieval argument failures honor a valid `max_bytes` budget. Oversized
diagnostics are readable as exact JSON while their architecture is retained.

Native fragment serialization is structurally checked before conversion using
the advertised dataclass-derived schema. Numeric model constraints use native
width/encoding categories. For an unsupported snippet property,
validation identifies `fragment.snippets[0].attributes` and lists allowed
properties. Composition adds the candidate prefix. Findings use
isError=false, while invocation and response-size failures use isError=true.

## Verification

`utils/mcp/tests/test_retrieval_interface.py` covers documentation navigation and
examples, declared/unknown roles, metadata fingerprints, lossless pages for all
three retrieval tools, cursor binding/expiry, exact resources, budget accounting,
precise candidate errors and typed responses over the actual stdio MCP transport.
