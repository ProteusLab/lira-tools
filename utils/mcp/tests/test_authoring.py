from pathlib import Path

import pytest
from utils.mcp import AdlSession


@pytest.fixture
def bound():
    session = AdlSession()
    base = Path(__file__).parent / "fixtures/base.yaml"
    handle = session.adl_load(base.read_text(encoding="utf-8"))["architecture"][
        "handle"
    ]
    yield session, handle
    session.close()


def test_summary_is_for_selected_architecture(bound):
    session, base = bound
    summary = session.adl_query(base, view="summary")["summary"]
    assert summary["instructions"] == 1
    assert summary["register_files"] == {"X": 32, "NZCV": 1}
