"""Regression probes and the pinned-base MCP authoring workflow."""

import hashlib
from importlib.resources import files
from pathlib import Path
import pytest
from utils.adl import documentation
from utils.mcp import AdlSession, models
from utils.mcp.service import MAX_RESPONSE_BYTES

BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()


@pytest.fixture
def session():
    local = AdlSession()
    base = local.adl_load(BASE)["architecture"]["handle"]
    yield local, base
    local.close()


def test_packaged_documentation_mechanical_sources_match_installed_pin():
    metadata = documentation.topics()["operations"]
    for filename in ("ir_ops.py", "ir_ser_txt.py"):
        digest = hashlib.sha256(
            files("lira").joinpath(filename).read_bytes()
        ).hexdigest()
        assert metadata["source_hashes"][f"python/lira/{filename}"] == digest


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
