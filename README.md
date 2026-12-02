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

## MCP tools

| Tool | Arguments | Success payload |
| --- | --- | --- |
| `adl_describe` | optional `topic`, `architecture` | compact overview with base/topic IDs, or one exact documentation section |
| `adl_open` | `base_id`, `expected_digest` | architecture handle/digest, source revision, summary, usage |
| `adl_load` | `text`, optional `format` | `architecture: {handle, digest}`, `usage` |
| `adl_artifacts` | none | retained handles, digests, text sizes, `usage` |
| `adl_release` | `architecture` | `released`, `usage` |
| `adl_export` | `architecture`, optional `include_text=false` | identity, downloadable resource link; exact YAML text on explicit request |

See the [MCP interface](docs/mcp-interface.md) for request and response examples.
