from pathlib import Path

import pytest

FAKE_AGY = Path(__file__).with_name("fake_agy.py")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Point every path the server touches at a temporary directory."""
    monkeypatch.setenv("AGY_CLI_MCP_HOME", str(tmp_path / "mcp-home"))
    monkeypatch.setenv("AGY_DATA_DIR", str(tmp_path / "agy-data"))
    monkeypatch.setenv("AGY_BIN", str(FAKE_AGY))
    monkeypatch.setenv("AGY_CLI_MCP_DONE_GRACE_SEC", "1")
    for name in ("AGY_CLI_MCP_SKIP_PERMISSIONS", "AGY_CLI_MCP_WAIT_SEC"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "agy-data").mkdir()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)  # subcommands run in the server's cwd; keep fake_agy's argv.json out of the repo
    return work


@pytest.fixture
def work(isolated_env):
    return isolated_env
