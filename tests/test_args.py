import json

import pytest

from agy_cli_mcp import server


def test_run_args_follow_agy_settings_by_default(tmp_path):
    args = server.build_run_args(tmp_path, "hi", {})
    assert args[:5] == ["--print=hi", "--output-format", "stream-json", "--print-timeout", "0s"]
    assert "--dangerously-skip-permissions" not in args


def test_env_default_skip_permissions(tmp_path, monkeypatch):
    monkeypatch.setenv("AGY_CLI_MCP_SKIP_PERMISSIONS", "1")
    assert "--dangerously-skip-permissions" in server.build_run_args(tmp_path, "hi", {})
    args = server.build_run_args(tmp_path, "hi", {"dangerously_skip_permissions": False})
    assert "--dangerously-skip-permissions" not in args  # explicit value beats the env var


def test_invalid_env_value_is_rejected(monkeypatch):
    monkeypatch.setenv("AGY_CLI_MCP_SKIP_PERMISSIONS", "maybe")
    with pytest.raises(ValueError):
        server.default_skip_permissions()


def test_all_flags(tmp_path):
    opts = {"conversation_id": "c1", "model": "m", "effort": "high", "agent": "a", "mode": "plan", "project": "p",
            "add_dirs": ["/x"], "sandbox": True, "new_project": True, "remote_agent": True,
            "disable_slash_commands": True, "timeout_sec": 30}
    args = server.build_run_args(tmp_path, "hi", opts)
    for expected in ("--conversation=c1", "--model=m", "--effort=high", "--agent=a", "--mode=plan", "--project=p",
                     "--add-dir=/x", "--sandbox", "--new-project", "--remote-agent", "--disable-slash-commands",
                     "30s"):
        assert expected in args


def test_continue_last(tmp_path):
    assert "--continue" in server.build_run_args(tmp_path, "hi", {"continue_last": True})
    args = server.build_run_args(tmp_path, "hi", {"continue_last": True, "conversation_id": "c"})
    assert "--continue" not in args and "--conversation=c" in args


def test_long_prompt_goes_to_a_file(tmp_path):
    prompt = "x" * (server.MAX_INLINE_PROMPT + 1)
    args = server.build_run_args(tmp_path, prompt, {})
    assert (tmp_path / "prompt.md").read_text(encoding="utf-8") == prompt
    assert f"--add-dir={tmp_path}" in args and len(args[0]) < 1000


@pytest.mark.parametrize("schema", [{"type": "object"}, '{"type": "object"}'])
def test_json_schema_written_to_job_dir(tmp_path, schema):
    args = server.build_run_args(tmp_path, "hi", {"json_schema": schema})
    path = next(a for a in args if a.startswith("--json-schema=")).split("=", 1)[1]
    assert json.loads(open(path, encoding="utf-8").read()) == {"type": "object"}


def test_schema_path_passed_through(tmp_path):
    assert "--json-schema=/s.json" in server.build_run_args(tmp_path, "hi", {"json_schema": "/s.json"})


def test_agy_base(monkeypatch):
    monkeypatch.setenv("AGY_BIN", "/x/agy.exe")
    assert server.agy_base() == ["/x/agy.exe"]
    monkeypatch.delenv("AGY_BIN")
    monkeypatch.setattr(server.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError):
        server.agy_base()


def test_split_body_uses_byte_offsets():
    body = "第一条\n second\n"
    second = len("第一条\n".encode())
    assert server.split_body(body, json.dumps([[1, 0], [5, second]])) == [(1, "第一条"), (5, "second")]
    assert server.split_body(body, b"[[0,0]]") == [(0, "第一条\n second")]
    assert server.split_body("", "[[0,0]]") == [] and server.split_body("x", "not json") == []


def test_blank_to_none():
    assert server._blank_to_none("") is None and server._blank_to_none("x") == "x"
