"""Import smoke test."""

from langchain_tangle import TangleSandbox


def test_export() -> None:
    assert TangleSandbox.__name__ == "TangleSandbox"
