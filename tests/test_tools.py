"""End-to-end tool tests against the fake agy (tests/fake_agy.py)."""

import json
import subprocess
import time

import pytest

from agy_cli_mcp import jobs, server

CONV = "00000000-0000-0000-0000-0000000000aa"


def argv(work):
    return json.loads((work / "argv.json").read_text(encoding="utf-8"))


async def test_run_reports_everything(work):
    res = await server.agy(prompt='hello\n"quoted" 第二行', cwd=str(work), wait_sec=30)
    assert res["success"] and res["status"] == "completed"
    assert res["conversation_id"] == CONV and res["model"] == "fake-model"
    assert res["response"] == 'echo: hello\n"quoted" 第二行'  # quotes, newlines and CJK arrive intact
    assert res["tools_used"] == {"read_file": 1}
    assert res["steps_done"] == 3 and res["usage"]["input_tokens"] == 10
    assert "--dangerously-skip-permissions" not in argv(work)


async def test_conversation_id_continues(work):
    res = await server.agy(prompt="again", cwd=str(work), conversation_id="abc-1", wait_sec=30)
    assert res["conversation_id"] == "abc-1" and "--conversation=abc-1" in argv(work)


async def test_blank_conversation_id_starts_new(work):
    await server.agy(prompt="x", cwd=str(work), conversation_id="", wait_sec=30)
    assert not any(a.startswith("--conversation") for a in argv(work))


async def test_continue_last(work):
    res = await server.agy_continue(prompt="x", cwd=str(work), wait_sec=30)
    assert res["success"] and "--continue" in argv(work)


async def test_skip_permissions_param_and_env(work, monkeypatch):
    await server.agy(prompt="x", cwd=str(work), dangerously_skip_permissions=True, wait_sec=30)
    assert "--dangerously-skip-permissions" in argv(work)
    monkeypatch.setenv("AGY_CLI_MCP_SKIP_PERMISSIONS", "true")
    await server.agy(prompt="x", cwd=str(work), wait_sec=30)
    assert "--dangerously-skip-permissions" in argv(work)


async def test_failure_and_error_events(work):
    res = await server.agy(prompt="FAIL", cwd=str(work), wait_sec=30)
    assert res["success"] is False and res["agy_status"] == "ERROR" and res["error"] == "boom"
    assert "something went wrong" in res["stderr_tail"]
    res = await server.agy(prompt="ERREVENT", cwd=str(work), wait_sec=30)
    assert res["success"] is False and res["errors"]


async def test_structured_output(work):
    res = await server.agy(prompt="x", cwd=str(work), json_schema={"type": "object"}, wait_sec=30)
    assert res["structured_output"] == {"ok": True}


async def test_lingering_agy_is_stopped_after_result(work):
    started = time.time()
    res = await server.agy(prompt="LINGER", cwd=str(work), wait_sec=30)
    assert res["success"] and time.time() - started < 20 and res.get("note_runner")


async def test_background_lifecycle(work):
    started = await server.agy_start(prompt="SLEEP", cwd=str(work))
    assert started["status"] == "running"
    job_id = started["job_id"]
    assert server.agy_status(job_id)["status"] == "running"
    assert any(j["job_id"] == job_id for j in server.agy_jobs(status="running")["jobs"])
    assert server.agy_cancel(job_id)["status"] == "cancelled"
    assert server.agy_result(job_id)["success"] is False


async def test_wait_read_and_events(work):
    started = await server.agy_start(prompt="quick", cwd=str(work))
    res = await server.agy_wait(started["job_id"], seconds=30, include_events=True)
    assert res["success"] and res["events"][0]["event"] == "init" and res["steps"][1]["tool"] == "read_file"
    page = server.agy_read(started["job_id"], since=0, limit=2)
    assert page["events"][0]["event"] == "init" and page["next"] == 2


async def test_wait_timeout_returns_running_job(work):
    res = await server.agy(prompt="SLEEP", cwd=str(work), wait_sec=1)
    assert res["status"] == "running" and res["job_id"] and "note" in res
    server.agy_cancel(res["job_id"])


async def test_bad_cwd(tmp_path):
    assert (await server.agy(prompt="x", cwd=str(tmp_path / "missing")))["success"] is False


def _repo(work):
    repo = work / "repo"
    repo.mkdir()

    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    git("add", ".")
    git("commit", "-qm", "init")
    return repo


async def test_review(work):
    repo = _repo(work)
    res = await server.agy_review(cwd=str(repo))
    assert res["success"] is False and "nothing to review" in res["error"]
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "new.py").write_text("x = 1\n")
    res = await server.agy_review(cwd=str(repo), prompt="focus on math", wait_sec=30)
    assert res["success"] and res["review_scope"].startswith("uncommitted")
    sent = next(a for a in argv(repo) if a.startswith("--print="))
    assert "-    return a + b" in sent and "+    return a - b" in sent
    assert "- new.py" in sent and "focus on math" in sent and "Do not modify" in sent
    assert "--dangerously-skip-permissions" in argv(repo)
    res = await server.agy_review(cwd=str(repo), commit="HEAD", wait_sec=30)
    assert res["success"] and "commit HEAD" in res["review_scope"]


async def test_review_argument_checks(work):
    assert (await server.agy_review(cwd=str(work)))["error"].startswith("not a git repository")
    res = await server.agy_review(cwd=str(work), uncommitted=True, base="main")
    assert "at most one" in res["error"]


def test_simple_commands(work):
    assert server.agy_models()["models"] == [{"id": "fake-model", "name": "Fake Model"},
                                             {"id": "other-model", "name": "Other Model"}]
    assert server.agy_agents()["agents"] == ["default", "reviewer"]
    assert server.agy_usage()["output"] == {"groups": [{"name": "Fake", "remaining": 0.5}]}
    v = server.agy_version()
    assert v["agy_version"] == "1.5.0-fake" and v["default_skip_permissions"] is False
    assert server.agy_plugins()["output"] == [{"name": "p1", "enabled": True}]
    assert server.agy_plugin_validate(strict=True)["report"]["name"] == "p1"
    assert argv(work) == ["plugin", "validate", "--json", "--strict"]
    listed = server.agy_conversations_list()
    assert listed["summary"].startswith("Saved conversations: 2") and listed["conversations"][1]["title"] == "Second task"


def test_mcp_and_plugin_management(work):
    server.agy_mcp_add(name="s", command_or_url="python", args=["-m", "srv"], env={"K": "v"})
    assert argv(work) == ["mcp", "add", "--env=K=v", "s", "--", "python", "-m", "srv"]
    server.agy_mcp_add(name="h", command_or_url="https://x/mcp", headers={"Authorization": "Bearer t"},
                       transport="http")
    assert argv(work) == ["mcp", "add", "--type=http", "--header=Authorization: Bearer t", "h", "https://x/mcp"]
    server.agy_mcp_set_enabled(name="s", enabled=False)
    assert argv(work) == ["mcp", "disable", "s"]
    assert server.agy_mcp_remove(name="s")["success"]
    server.agy_plugin_set_enabled(name="p", enabled=True)
    assert argv(work) == ["plugin", "enable", "p"]
    server.agy_remote_control(action="start", name="pc", session=True)
    assert argv(work) == ["remote-control", "start", "--name=pc", "--session"]


def test_clean_requires_confirmation(work):
    assert server.agy_conversations_clean(older_than="30d", dry_run=False)["success"] is False
    assert server.agy_conversations_clean()["success"] is False
    server.agy_conversations_clean(older_than="30d")
    assert argv(work) == ["conversations", "clean", "--older-than=30d", "--dry-run"]


def test_purge_tool():
    with pytest.raises(ValueError):
        server.agy_purge_jobs(0)
    assert jobs.jobs_root().exists()
