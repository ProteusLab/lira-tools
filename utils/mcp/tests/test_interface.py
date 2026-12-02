"""Behavioral coverage for discovery, lifecycle and recoverable MCP calls."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from utils.mcp import AdlSession, service

BASE = (Path(__file__).parent / "fixtures/base.yaml").read_text()


def test_artifact_capacity_deduplication_and_recovery(monkeypatch):
    session = AdlSession()
    first = session.adl_load(BASE)
    for _ in range(10):
        assert session.adl_load(BASE)["architecture"] == first["architecture"]
    assert session.adl_artifacts()["usage"]["artifacts"] == 1
    assert session.adl_artifacts()["usage"]["retained_bytes"] == len(BASE.encode())
    handles = [first["architecture"]["handle"]]
    for index in range(7):
        handles.append(
            session.adl_load(BASE + f"\n# {index}\n")["architecture"]["handle"]
        )
    rejected = session.adl_load(BASE + "\n# ninth\n")
    assert rejected["diagnostics"][0]["code"] == "artifact_limit"
    assert rejected["diagnostics"][0]["location"] == "session"
    assert rejected["usage"]["artifacts"] == 8
    # Deduplication also works at capacity.
    assert session.adl_load(BASE)["architecture"] == first["architecture"]
    released = session.adl_release(handles[0])
    assert released["released"] and released["usage"]["artifacts"] == 7
    assert not session.adl_release(handles[0])["released"]
    assert session.adl_load(BASE + "\n# ninth\n")["status"] == "passed"
    assert session.adl_export(handles[0])["diagnostics"][0]["code"] == "handle"
    session.close()
    monkeypatch.setattr(service, "MAX_RETAINED_BYTES", len(BASE.encode()) - 1)
    assert session.adl_load(BASE)["diagnostics"][0]["code"] == "artifact_limit"
    assert session.adl_artifacts()["usage"]["retained_bytes"] == 0


def test_library_does_not_require_mcp_or_pydantic():
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
class NoMcp:
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in ('mcp', 'pydantic'):
            raise ImportError(fullname)
sys.meta_path.insert(0, NoMcp())
from interpreter import Machine
assert 'utils.adl' not in sys.modules
from utils.adl import parse_arch
assert 'utils.mcp' not in sys.modules
from utils.mcp import AdlSession
assert AdlSession().adl_describe()['status'] == 'passed'
from lira_adl import AdlSession as LegacySession, Machine as LegacyMachine
assert LegacySession is AdlSession
assert LegacyMachine is Machine
""",
        ],
        check=True,
        capture_output=True,
    )
