"""MCP server that drives the local Google Antigravity CLI (`agy`).

Every agent run (`agy --print ... --output-format stream-json`) is a background
job handled by jobs.py; the synchronous tools simply wait for it. A run that is
still going when `wait_sec` runs out keeps running, and its job_id is returned.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BeforeValidator, Field

from agy_cli_mcp import __version__, jobs

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

Mode = Literal["accept-edits", "auto", "plan"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# agy reads the prompt only from the command line (--print=...), and Windows
# limits a command line to 32767 characters. Longer prompts go into a file.
MAX_INLINE_PROMPT = 20000
MAX_REVIEW_DIFF = 300_000

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


def default_skip_permissions() -> bool:
    """Whether runs pass --dangerously-skip-permissions when a call does not say. False = agy's own settings."""
    value = (os.environ.get("AGY_CLI_MCP_SKIP_PERMISSIONS") or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"AGY_CLI_MCP_SKIP_PERMISSIONS={value!r} must be true/false (or 1/0)")


def default_wait_sec() -> float:
    try:
        return float(os.environ.get("AGY_CLI_MCP_WAIT_SEC") or 1800)
    except ValueError:
        return 1800.0


def done_grace_sec() -> float:
    """Seconds to let agy exit by itself after its final event before stopping it."""
    try:
        return float(os.environ.get("AGY_CLI_MCP_DONE_GRACE_SEC") or 10)
    except ValueError:
        return 10.0


def agy_data_dir() -> Path:
    return Path(os.environ.get("AGY_DATA_DIR") or Path.home() / ".gemini" / "antigravity-cli")


server = MCPServer(
    name="agy",
    version=__version__,
    instructions=(
        "Drives the local Google Antigravity CLI (agy), which runs Gemini, Claude and other models. "
        "`agy` runs a task and waits for the result (pass `conversation_id`, or use `agy_continue`, to keep "
        "talking in the same conversation); `agy_review` reviews code changes. For long tasks use `agy_start`, "
        "then `agy_status` / `agy_wait` / `agy_read` / `agy_result` / `agy_cancel`. `agy_models`, `agy_agents` "
        "and `agy_usage` show models, agents and quota; `agy_conversations_*` and `agy_conversation_*` list, "
        "search, read and clean local conversations; `agy_mcp_*`, `agy_plugin_*` and `agy_remote_control` manage "
        "agy's configuration; `agy_cli` runs any other agy subcommand. agy cannot see this conversation: put all "
        "needed context in the prompt. agy can edit files and run commands in every mode; say so in the prompt "
        "if it must only analyze."
    ),
)

# ---------------------------------------------------------------------------
# Locating and running the CLI
# ---------------------------------------------------------------------------


def agy_base() -> list[str]:
    """argv prefix that runs agy. AGY_BIN overrides discovery (a .py path runs with this Python, for tests)."""
    override = os.environ.get("AGY_BIN")
    if override:
        if override.lower().endswith(".py"):
            return [sys.executable, override]
        return [override]
    found = shutil.which("agy")
    if not found:
        raise RuntimeError("agy not found on PATH; install the Antigravity CLI or set AGY_BIN")
    return [found]


def run_agy(args: list[str], *, cwd: str | None = None, timeout: int = 120,
            stdin_text: str | None = None) -> dict[str, Any]:
    try:
        base = agy_base()
    except RuntimeError as exc:
        return {"exit_code": None, "stdout": "", "stderr": "", "error": str(exc)}
    return jobs.run_simple(base + args, cwd=cwd, timeout=timeout, stdin_text=stdin_text)


def parse_json_output(text: str) -> Any:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def simple_result(res: dict[str, Any], *, parse_json: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"success": res.get("exit_code") == 0}
    stdout = res.get("stdout") or ""
    out["output"] = parse_json_output(stdout) if parse_json else stdout.strip()
    if res.get("exit_code") != 0:
        out["exit_code"] = res.get("exit_code")
        out["stderr"] = (res.get("stderr") or "").strip()[-4000:]
        if res.get("error"):
            out["error"] = res["error"]
        if res.get("timed_out"):
            out["error"] = "timed out"
    return out


def cli_result(res: dict[str, Any]) -> dict[str, Any]:
    out = {"success": res.get("exit_code") == 0, "exit_code": res.get("exit_code"),
           "stdout": (res.get("stdout") or "").strip(), "stderr": (res.get("stderr") or "").strip()[-4000:]}
    if res.get("error"):
        out["error"] = res["error"]
    if res.get("timed_out"):
        out["error"] = "timed out"
    return out


# ---------------------------------------------------------------------------
# Building agent-run arguments
# ---------------------------------------------------------------------------


def _write_json_arg(job: Path, value: dict[str, Any] | str, name: str) -> str:
    """A dict or JSON text is written to the job directory; anything else is taken as a path."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    path = job / name
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return str(path)


def build_run_args(job: Path, prompt: str, opts: dict[str, Any]) -> list[str]:
    add_dirs = list(opts.get("add_dirs") or [])
    if len(prompt) > MAX_INLINE_PROMPT:
        prompt_file = job / "prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8")
        add_dirs.append(str(job))
        prompt = (f"The full task instructions are in the file {prompt_file} (too long to pass inline). "
                  "Read that whole file first, then carry out the task it describes.")
    timeout = int(opts.get("timeout_sec") or 0)
    a = [f"--print={prompt}", "--output-format", "stream-json", "--print-timeout", f"{timeout}s"]
    if opts.get("conversation_id"):
        a.append(f"--conversation={opts['conversation_id']}")
    elif opts.get("continue_last"):
        a.append("--continue")
    for key, flag in (("model", "--model"), ("effort", "--effort"), ("agent", "--agent"),
                      ("mode", "--mode"), ("project", "--project")):
        if opts.get(key):
            a.append(f"{flag}={opts[key]}")
    for d in add_dirs:
        a.append(f"--add-dir={d}")
    if opts.get("json_schema"):
        a.append(f"--json-schema={_write_json_arg(job, opts['json_schema'], 'json_schema.json')}")
    if opts.get("settings"):
        a.append(f"--settings={_write_json_arg(job, opts['settings'], 'settings.json')}")
    for key, flag in (("sandbox", "--sandbox"), ("new_project", "--new-project"),
                      ("remote_agent", "--remote-agent"),
                      ("disable_slash_commands", "--disable-slash-commands")):
        if opts.get(key):
            a.append(flag)
    skip = opts.get("dangerously_skip_permissions")
    if skip is None:
        skip = default_skip_permissions()
    if skip:
        a.append("--dangerously-skip-permissions")
    return a


# ---------------------------------------------------------------------------
# Reading a run's events
# ---------------------------------------------------------------------------


def summarize_events(job: Path, include_events: bool = False) -> dict[str, Any]:
    conversation_id = None
    model = None
    result: dict[str, Any] | None = None
    steps: dict[int, dict[str, Any]] = {}
    events: list[Any] = []
    errors: list[str] = []
    for ev in jobs.iter_json_lines(job / "stdout.txt"):
        if include_events:
            events.append(ev)
        kind = ev.get("event")
        if kind == "init":
            conversation_id = ev.get("conversation_id") or conversation_id
            model = (ev.get("init") or {}).get("model") or model
        elif kind == "step_update":
            su = ev.get("step_update") or {}
            conversation_id = su.get("conversation_id") or conversation_id
            idx = su.get("step_index")
            if not isinstance(idx, int):
                continue
            entry = steps.setdefault(idx, {"index": idx})
            entry["type"] = su.get("step_type") or entry.get("type")
            entry["state"] = su.get("state") or entry.get("state")
            if su.get("tool_name"):
                entry["tool"] = su["tool_name"]
            if su.get("duration_seconds") is not None:
                entry["duration_seconds"] = su["duration_seconds"]
        elif kind == "result":
            result = ev.get("result") or {}
            conversation_id = result.get("conversation_id") or conversation_id
        elif kind == "error":
            errors.append(json.dumps(ev, ensure_ascii=False)[:1000])
    step_list = [steps[i] for i in sorted(steps)]
    out: dict[str, Any] = {"conversation_id": conversation_id}
    if model:
        out["model"] = model
    if result is not None:
        out.update({"agy_status": result.get("status"), "response": result.get("response"),
                    "duration_seconds": result.get("duration_seconds"), "num_turns": result.get("num_turns"),
                    "usage": result.get("usage")})
        if result.get("error"):
            out["error"] = result["error"]
        for key in ("structured_output", "result_json", "json"):
            if key in result:
                out[key] = result[key]
    out["tools_used"] = dict(Counter(s["tool"] for s in step_list if s.get("tool")))
    out["steps_done"] = sum(1 for s in step_list if s.get("state") == "DONE")
    out["steps_total"] = len(step_list)
    if errors:
        out["errors"] = errors
    if include_events:
        out["steps"] = step_list
        out["events"] = events
    return out


def job_report(job: Path, include_events: bool = False) -> dict[str, Any]:
    st = jobs.job_status(job)
    report = {**st, **summarize_events(job, include_events)}
    report["success"] = (st["status"] == jobs.STATUS_COMPLETED and report.get("agy_status") in (None, "SUCCESS")
                         and not report.get("error") and not report.get("errors"))
    if st["status"] in jobs.FINISHED and not report["success"]:
        report["stderr_tail"] = jobs.tail_text(job / "stderr.txt", 3000)
    if st["status"] == jobs.STATUS_RUNNING:
        report["note"] = ("Still running. Follow it with agy_wait / agy_status / agy_read and fetch the outcome "
                          "with agy_result.")
    return report


async def _wait(job: Path, wait_sec: float, ctx: Context | None, cancel_on_abort: bool) -> None:
    async def tick(elapsed: float) -> None:
        if ctx is None:
            return
        s = summarize_events(job)
        try:
            await ctx.report_progress(elapsed, wait_sec, f"agy steps done: {s['steps_done']}/{s['steps_total']}")
        except Exception:  # progress is best-effort
            pass

    try:
        await jobs.wait_job(job, wait_sec, on_tick=tick, tick_every=5.0)
    except asyncio.CancelledError:
        if cancel_on_abort:
            jobs.cancel_job(job)
        raise


async def launch(prompt: str, opts: dict[str, Any], wait_sec: float | None, include_events: bool,
                 kind: str, ctx: Context | None = None, cancel_on_abort: bool = False) -> dict[str, Any]:
    cwd = opts.get("cwd") or os.getcwd()
    if not Path(cwd).is_dir():
        return {"success": False, "error": f"cwd does not exist: {cwd}"}
    try:
        base = agy_base()
        default_skip_permissions()
    except (RuntimeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}
    job = jobs.prepare_job(kind, {"prompt_preview": prompt[:200], "session_ref": opts.get("conversation_id")})
    args = build_run_args(job, prompt, opts)
    timeout = int(opts.get("timeout_sec") or 0)
    # agy enforces --print-timeout itself; the runner limit is a backstop.
    jobs.start_job(job, base + args, cwd=cwd, timeout_sec=timeout + 60 if timeout else 0,
                   done_markers=['"event":"result"', '"event": "result"'], done_grace_sec=done_grace_sec())
    wait = default_wait_sec() if wait_sec is None else wait_sec
    if wait > 0:
        await _wait(job, wait, ctx, cancel_on_abort)
    return job_report(job, include_events)


# ---------------------------------------------------------------------------
# Parameter types
# ---------------------------------------------------------------------------


def _blank_to_none(value: Any) -> Any:
    """Treat "" (which some clients send for 'not set') as not provided."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _opt(t: Any, description: str) -> Any:
    return Annotated[t | None, BeforeValidator(_blank_to_none), Field(description=description)]


P_Prompt = Annotated[str, Field(description="Complete task instructions for agy. agy cannot see this conversation, "
                                            "so include goals, file paths, constraints and the expected output. If "
                                            "agy must not change files, say so.")]
P_Cwd = _opt(str, "Working directory (absolute path); also agy's workspace. Defaults to the MCP server's current "
                  "directory.")
P_Conversation = _opt(str, "Continue this existing conversation (--conversation), keeping its context. Omit to start "
                           "a new conversation.")
P_Model = _opt(str, "Model id, e.g. gemini-4-neon-high or claude-sonnet-5-5-high (see agy_models). Leave unset "
                    "unless the user asked for a model; agy then uses its default.")
P_Effort = _opt(Effort, "--effort: reasoning effort. Leave unset unless the user asked for one.")
P_Agent = _opt(str, "--agent: agent to use (see agy_agents).")
P_Mode = _opt(Mode, "agy's native --mode: accept-edits, auto or plan.")
P_AddDirs = _opt(list[str], "Extra directories to add to the workspace (--add-dir).")
P_Schema = _opt(dict[str, Any] | str, "--json-schema: JSON Schema the final result must follow (an object, JSON "
                                      "text or a file path). The structured result is returned in structured_output.")
P_Settings = _opt(dict[str, Any] | str, "--settings: settings.json keys for this run only (an object, JSON text or a "
                                        "file path).")
P_Sandbox = Annotated[bool, Field(description="--sandbox: run with terminal restrictions enabled.")]
P_Project = _opt(str, "--project: project id or name.")
P_NewProject = Annotated[bool, Field(description="--new-project: create a new project for this run.")]
P_Remote = Annotated[bool, Field(description="--remote-agent: run with remote agents.")]
P_NoSlash = Annotated[bool, Field(description="--disable-slash-commands: do not expand slash commands and skills "
                                              "in the prompt.")]
P_SkipPerm = _opt(bool, "--dangerously-skip-permissions: approve every tool permission request without asking "
                        "(Antigravity's 'turbo'). Unset: AGY_CLI_MCP_SKIP_PERMISSIONS if set, otherwise false, so "
                        "agy's own permission settings apply. In print mode agy cannot ask, so a request that is "
                        "not auto-approved fails.")
P_Timeout = Annotated[int, Field(description="Maximum run time in seconds (--print-timeout); 0 = no limit.")]
P_Wait = _opt(float, "Seconds this call waits for the result (default 1800, or AGY_CLI_MCP_WAIT_SEC). If the run is "
                     "still going, the call returns status=running and a job_id, and the run continues in the "
                     "background.")
P_CancelOnAbort = Annotated[bool, Field(description="If the client abandons this call, also stop the agy run. "
                                                    "Default false: the run continues (find it with agy_jobs).")]
P_Events = Annotated[bool, Field(description="Also return every step and the raw stream-json events (large).")]
P_Job = Annotated[str, Field(description="job_id, or a unique prefix of one.")]


def _opts(**kw: Any) -> dict[str, Any]:
    return {k: v for k, v in kw.items() if v is not None and v is not False}


# ---------------------------------------------------------------------------
# Agent runs
# ---------------------------------------------------------------------------


@server.tool()
async def agy(
    prompt: P_Prompt,
    cwd: P_Cwd = None,
    conversation_id: P_Conversation = None,
    model: P_Model = None,
    effort: P_Effort = None,
    agent: P_Agent = None,
    mode: P_Mode = None,
    add_dirs: P_AddDirs = None,
    json_schema: P_Schema = None,
    settings: P_Settings = None,
    sandbox: P_Sandbox = False,
    project: P_Project = None,
    new_project: P_NewProject = False,
    remote_agent: P_Remote = False,
    disable_slash_commands: P_NoSlash = False,
    dangerously_skip_permissions: P_SkipPerm = None,
    timeout_sec: P_Timeout = 0,
    wait_sec: P_Wait = None,
    cancel_on_abort: P_CancelOnAbort = False,
    include_events: P_Events = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Run an agy task and wait for the result.

    Returns conversation_id (pass it back to continue the conversation), response, usage, the tools agy used and
    step counts. If the run outlasts wait_sec, a job_id is returned and the run continues in the background.
    """
    opts = _opts(cwd=cwd, conversation_id=conversation_id, model=model, effort=effort, agent=agent, mode=mode,
                 add_dirs=add_dirs, json_schema=json_schema, settings=settings, sandbox=sandbox, project=project,
                 new_project=new_project, remote_agent=remote_agent, disable_slash_commands=disable_slash_commands,
                 timeout_sec=timeout_sec)
    opts["dangerously_skip_permissions"] = dangerously_skip_permissions
    return await launch(prompt, opts, wait_sec, include_events, "continue" if conversation_id else "run",
                        ctx, cancel_on_abort)


@server.tool()
async def agy_start(
    prompt: P_Prompt,
    cwd: P_Cwd = None,
    conversation_id: P_Conversation = None,
    model: P_Model = None,
    effort: P_Effort = None,
    agent: P_Agent = None,
    mode: P_Mode = None,
    add_dirs: P_AddDirs = None,
    json_schema: P_Schema = None,
    settings: P_Settings = None,
    sandbox: P_Sandbox = False,
    project: P_Project = None,
    new_project: P_NewProject = False,
    remote_agent: P_Remote = False,
    disable_slash_commands: P_NoSlash = False,
    dangerously_skip_permissions: P_SkipPerm = None,
    timeout_sec: P_Timeout = 0,
) -> dict[str, Any]:
    """Start an agy task in the background and return its job_id immediately.

    Follow it with agy_status / agy_wait / agy_read / agy_result, stop it with agy_cancel.
    """
    opts = _opts(cwd=cwd, conversation_id=conversation_id, model=model, effort=effort, agent=agent, mode=mode,
                 add_dirs=add_dirs, json_schema=json_schema, settings=settings, sandbox=sandbox, project=project,
                 new_project=new_project, remote_agent=remote_agent, disable_slash_commands=disable_slash_commands,
                 timeout_sec=timeout_sec)
    opts["dangerously_skip_permissions"] = dangerously_skip_permissions
    return await launch(prompt, opts, 0, False, "continue" if conversation_id else "run")


@server.tool()
async def agy_continue(
    prompt: P_Prompt,
    conversation_id: _opt(str, "Conversation id to continue. Omit to continue the most recent conversation "
                               "(--continue).") = None,
    cwd: P_Cwd = None,
    model: P_Model = None,
    effort: P_Effort = None,
    agent: P_Agent = None,
    mode: P_Mode = None,
    add_dirs: P_AddDirs = None,
    json_schema: P_Schema = None,
    settings: P_Settings = None,
    sandbox: P_Sandbox = False,
    disable_slash_commands: P_NoSlash = False,
    dangerously_skip_permissions: P_SkipPerm = None,
    timeout_sec: P_Timeout = 0,
    wait_sec: P_Wait = None,
    cancel_on_abort: P_CancelOnAbort = False,
    include_events: P_Events = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Continue an existing agy conversation, keeping its context (by id, or the most recent one)."""
    opts = _opts(cwd=cwd, conversation_id=conversation_id, continue_last=not conversation_id, model=model,
                 effort=effort, agent=agent, mode=mode, add_dirs=add_dirs, json_schema=json_schema,
                 settings=settings, sandbox=sandbox, disable_slash_commands=disable_slash_commands,
                 timeout_sec=timeout_sec)
    opts["dangerously_skip_permissions"] = dangerously_skip_permissions
    return await launch(prompt, opts, wait_sec, include_events, "continue", ctx, cancel_on_abort)


def _git(cwd: str, args: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)
    return r.returncode, r.stdout, r.stderr


def collect_review_diff(cwd: str, base: str | None, commit: str | None) -> dict[str, Any]:
    """The changes to review: {"scope", "diff", "untracked"}, or {"error"}."""
    code, _, err = _git(cwd, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return {"error": f"not a git repository: {cwd} ({err.strip()})"}
    untracked: list[str] = []
    if commit:
        code, out, err = _git(cwd, ["show", "--format=fuller", "--stat", "--patch", commit])
        scope = f"changes introduced by commit {commit}"
    elif base:
        code, out, err = _git(cwd, ["diff", f"{base}...HEAD"])
        scope = f"changes on this branch relative to {base} ({base}...HEAD)"
    else:
        has_head = _git(cwd, ["rev-parse", "--verify", "HEAD"])[0] == 0
        code, out, err = _git(cwd, ["diff", "HEAD"] if has_head else ["diff", "--cached"])
        if code == 0 and not has_head:
            code2, out2, _ = _git(cwd, ["diff"])
            out += out2 if code2 == 0 else ""
        scope = "uncommitted changes (staged, unstaged and untracked files)"
        untracked = [line for line in _git(cwd, ["ls-files", "--others", "--exclude-standard"])[1].splitlines()
                     if line.strip()]
    if code != 0:
        return {"error": f"git failed: {err.strip()[:2000]}"}
    if not out.strip() and not untracked:
        return {"error": f"nothing to review: no {scope}"}
    return {"scope": scope, "diff": out, "untracked": untracked}


def review_prompt(cwd: str, info: dict[str, Any], extra: str | None) -> tuple[str, bool]:
    diff = info["diff"]
    truncated = len(diff) > MAX_REVIEW_DIFF
    if truncated:
        diff = diff[:MAX_REVIEW_DIFF]
    parts = [
        "You are a code reviewer. Review the changes below for bugs, security problems, regressions and clear "
        "maintainability issues.",
        "Rules:",
        "- Review only. Do not modify, create or delete any file, and do not commit. You may read files in the "
        "repository and run read-only git commands for context.",
        "- For each finding give: priority (P0 critical / P1 major / P2 moderate / P3 minor), file and line, what "
        "is wrong, why it matters, and how to fix it.",
        "- Order findings from most to least severe. Report only findings you can support; if there are none, say so.",
        "- End with one or two sentences on whether the change is ready to merge.",
        "- Write the review in the language of the additional instructions if they are given, otherwise in English.",
        f"Repository: {cwd}",
        f"Scope: {info['scope']}",
    ]
    if extra:
        parts.append(f"Additional instructions: {extra}")
    if info["untracked"]:
        parts.append("New untracked files (not in the diff; read them directly):\n"
                     + "\n".join(f"- {u}" for u in info["untracked"]))
    if truncated:
        parts.append(f"Note: the diff is too long; only the first {MAX_REVIEW_DIFF} characters are included. "
                     "Use git to see the rest.")
    parts.append("Changes:\n```diff\n" + diff + "\n```")
    return "\n".join(parts), truncated


@server.tool()
async def agy_review(
    cwd: Annotated[str, Field(description="Git repository to review (absolute path).")],
    uncommitted: Annotated[bool, Field(description="Review uncommitted changes (staged, unstaged, untracked). "
                                                   "This is the default when no scope is given.")] = False,
    base: _opt(str, "Review the changes on the current branch relative to this branch (base...HEAD).") = None,
    commit: _opt(str, "Review the changes introduced by this commit.") = None,
    prompt: _opt(str, "Additional review instructions, e.g. focus on security. The review is written in the "
                      "language of these instructions.") = None,
    model: P_Model = None,
    effort: P_Effort = None,
    timeout_sec: P_Timeout = 0,
    wait_sec: P_Wait = None,
    cancel_on_abort: P_CancelOnAbort = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Code review by agy. Choose at most one of uncommitted / base / commit.

    The server collects the diff with git and asks agy to review it without changing files, listing findings by
    priority (P0-P3). The review is in `response`; its conversation_id can be used for follow-up questions.
    """
    if sum(bool(x) for x in (uncommitted, base, commit)) > 1:
        return {"success": False, "error": "choose at most one of uncommitted, base and commit"}
    if not Path(cwd).is_dir():
        return {"success": False, "error": f"cwd does not exist: {cwd}"}
    info = collect_review_diff(cwd, base, commit)
    if "error" in info:
        return {"success": False, "error": info["error"]}
    text, truncated = review_prompt(cwd, info, prompt)
    # Reading files and running git needs tool approval; the prompt forbids changes.
    opts = _opts(cwd=cwd, model=model, effort=effort, timeout_sec=timeout_sec)
    opts["dangerously_skip_permissions"] = True
    report = await launch(text, opts, wait_sec, False, "review", ctx, cancel_on_abort)
    report["review_scope"] = info["scope"]
    if truncated:
        report["diff_truncated"] = True
    return report


# ---------------------------------------------------------------------------
# Job tools
# ---------------------------------------------------------------------------


def _job(job_id: str) -> Path:
    return jobs.job_dir(job_id)


@server.tool()
def agy_status(job_id: P_Job) -> dict[str, Any]:
    """Status of a background job (running / completed / failed / cancelled / timed_out / lost), its
    conversation_id and step progress."""
    job = _job(job_id)
    st = jobs.job_status(job)
    s = summarize_events(job)
    st.update({k: s[k] for k in ("conversation_id", "steps_done", "steps_total", "tools_used")})
    return st


@server.tool()
async def agy_wait(job_id: P_Job,
                   seconds: Annotated[float, Field(description="Maximum seconds to wait.")] = 600,
                   include_events: P_Events = False,
                   ctx: Context | None = None) -> dict[str, Any]:
    """Wait up to `seconds` for a job to finish, then return the same report as agy_result."""
    job = _job(job_id)
    await _wait(job, seconds, ctx, cancel_on_abort=False)
    return job_report(job, include_events)


@server.tool()
def agy_result(job_id: P_Job, include_events: P_Events = False) -> dict[str, Any]:
    """Outcome of a job: response, agy status, errors, usage, tools used. Partial results while it is running."""
    return job_report(_job(job_id), include_events)


@server.tool()
def agy_read(job_id: P_Job,
             since: Annotated[int, Field(description="Index of the first event to return (0-based); pass the "
                                                     "previous call's `next` to continue.")] = 0,
             limit: Annotated[int, Field(description="Maximum events to return; 0 = all.")] = 100) -> dict[str, Any]:
    """Raw stream-json events of a job, for following progress."""
    job = _job(job_id)
    out = jobs.read_lines(job / "stdout.txt", since, limit)
    out["status"] = jobs.job_status(job)["status"]
    return out


@server.tool()
def agy_cancel(job_id: P_Job) -> dict[str, Any]:
    """Stop a running job together with its child processes."""
    return jobs.cancel_job(_job(job_id))


@server.tool()
def agy_jobs(limit: Annotated[int, Field(description="Maximum jobs to list; 0 = all.")] = 20,
             status: _opt(str, "Only jobs with this status, e.g. running.") = None) -> dict[str, Any]:
    """List jobs started by this server, newest first."""
    return {"jobs": jobs.list_jobs(limit, status)}


@server.tool()
def agy_purge_jobs(days: Annotated[int, Field(description="Delete job records older than this many days (>= 1).")]) -> dict[str, Any]:
    """Delete old job records of this server (under ~/.agy-cli-mcp/jobs). Running jobs and agy's own conversations
    are untouched."""
    return jobs.purge_jobs(days)


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


@server.tool()
def agy_models() -> dict[str, Any]:
    """Available model ids and names (`agy models`)."""
    res = run_agy(["models"], timeout=60)
    if res.get("exit_code") != 0:
        return simple_result(res)
    models = []
    for line in res["stdout"].splitlines():
        if "\t" in line:
            mid, name = line.split("\t", 1)
            models.append({"id": mid.strip(), "name": name.strip()})
    return {"success": True, "models": models}


@server.tool()
def agy_agents() -> dict[str, Any]:
    """Available agents (`agy agents`), for the `agent` parameter."""
    res = run_agy(["agents"], timeout=60)
    if res.get("exit_code") != 0:
        return simple_result(res)
    return {"success": True, "agents": [line.strip() for line in res["stdout"].splitlines() if line.strip()]}


@server.tool()
def agy_usage() -> dict[str, Any]:
    """Account quota (`agy usage --json`): weekly and 5-hour limits per model group, remaining share, reset times."""
    out = simple_result(run_agy(["usage", "--json"], timeout=60), parse_json=True)
    data = out.get("output")
    if isinstance(data, dict) and isinstance((data.get("command") or {}).get("data"), dict):
        out["output"] = data["command"]["data"]
    return out


@server.tool()
def agy_version() -> dict[str, Any]:
    """agy version, how this server invokes it, and the effective defaults."""
    res = run_agy(["--version"], timeout=30)
    try:
        base = agy_base()
    except RuntimeError as exc:
        base = [str(exc)]
    try:
        skip: Any = default_skip_permissions()
    except ValueError as exc:
        skip = f"invalid: {exc}"
    return {"success": res.get("exit_code") == 0, "agy_version": (res.get("stdout") or "").strip(),
            "server_version": __version__, "invocation": base, "agy_data_dir": str(agy_data_dir()),
            "jobs_dir": str(jobs.jobs_root()), "default_skip_permissions": skip,
            "default_wait_sec": default_wait_sec()}


@server.tool()
def agy_doctor() -> dict[str, Any]:
    """Check the environment: agy location and version, model listing, quota, and the conversation index."""
    report = agy_version()
    models = agy_models()
    report["models_ok"] = models.get("success")
    report["model_count"] = len(models.get("models") or [])
    report["usage"] = agy_usage().get("output")
    report["conversation_index"] = (agy_data_dir() / "conversation_summaries.db").is_file()
    report["success"] = bool(report.get("success") and models.get("success"))
    return report


@server.tool()
def agy_changelog(max_chars: Annotated[int, Field(description="Maximum characters to return.")] = 8000) -> dict[str, Any]:
    """agy release notes (`agy changelog`)."""
    out = simple_result(run_agy(["changelog"], timeout=60))
    if isinstance(out.get("output"), str) and len(out["output"]) > max_chars:
        out["output"] = out["output"][:max_chars] + "... (truncated)"
    return out


# ---------------------------------------------------------------------------
# Local conversations
# ---------------------------------------------------------------------------

_CONV_ROW = re.compile(r"^(?P<id>[0-9a-f-]{36})\s+(?P<size>\S+\s\S+)\s+(?P<modified>\d{4}-\d\d-\d\d \d\d:\d\d)\s+"
                       r"(?P<status>\S+)\s+(?P<title>.*)$")
_CONV_ID = re.compile(r"^[0-9a-fA-F-]{4,36}$")
_SUMMARY_FIELDS = ("conversation_id", "title", "preview", "step_count", "status", "last_modified_time",
                   "last_user_input_time", "project_id", "agent_name", "parent_conversation_id", "nesting_depth",
                   "killed", "source", "group_id")


@server.tool()
def agy_conversations_list(limit: Annotated[int, Field(description="--limit; 0 = all.")] = 20,
                           sort: Annotated[Literal["size", "age"], Field(description="Sort by size or age.")] = "age") -> dict[str, Any]:
    """Saved agy conversations (id, size, modified, status, title) and total disk use (`agy conversations list`)."""
    res = run_agy(["conversations", "list", f"--limit={limit}", f"--sort={sort}"], timeout=120)
    if res.get("exit_code") != 0:
        return simple_result(res)
    rows, header = [], None
    for line in res["stdout"].splitlines():
        m = _CONV_ROW.match(line.strip())
        if m:
            rows.append(m.groupdict())
        elif line.startswith("Saved conversations"):
            header = line.strip()
    return {"success": True, "summary": header, "conversations": rows}


def _summaries_db() -> sqlite3.Connection:
    path = agy_data_dir() / "conversation_summaries.db"
    if not path.is_file():
        raise FileNotFoundError(f"agy conversation index not found: {path} (set AGY_DATA_DIR to agy's data "
                                "directory)")
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _summary_dict(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    out: dict[str, Any] = {k: row[k] for k in _SUMMARY_FIELDS if k in keys}
    if "workspace_uris" in keys:
        try:
            out["workspaces"] = json.loads(row["workspace_uris"] or "[]")
        except ValueError:
            out["workspaces"] = row["workspace_uris"]
    return {k: v for k, v in out.items() if v not in ("", None)}


def _resolve_conversation(con: sqlite3.Connection, conversation_id: str) -> str:
    if not _CONV_ID.match(conversation_id or ""):
        raise ValueError(f"invalid conversation id {conversation_id!r}")
    rows = con.execute("SELECT conversation_id FROM conversation_summaries WHERE conversation_id LIKE ? LIMIT 2",
                       (conversation_id.lower() + "%",)).fetchall()
    if not rows:
        raise ValueError(f"unknown conversation {conversation_id!r}")
    if len(rows) > 1:
        raise ValueError(f"conversation id prefix {conversation_id!r} matches several conversations; give more "
                         "characters")
    return rows[0][0]


def split_body(body: str | None, offsets_raw: Any) -> list[tuple[int, str]]:
    """Split a concatenated message body back into messages using [[step, byte_offset], ...]."""
    if not body or not offsets_raw:
        return []
    if isinstance(offsets_raw, bytes):
        offsets_raw = offsets_raw.decode("utf-8", "replace")
    try:
        offsets = json.loads(offsets_raw)
    except ValueError:
        return []
    data = body.encode("utf-8")
    out = []
    for i, (step, start) in enumerate(offsets):
        end = offsets[i + 1][1] if i + 1 < len(offsets) else len(data)
        text = data[start:end].decode("utf-8", "replace").strip()
        if text:
            out.append((int(step), text))
    return out


@server.tool()
def agy_conversation_info(conversation_id: Annotated[str, Field(description="Conversation id, or a unique prefix.")]) -> dict[str, Any]:
    """Summary of an agy conversation: title, preview, step count, status, workspaces, project, agent, parent,
    last modified. Read-only (agy's local conversation index)."""
    try:
        with closing(_summaries_db()) as con:
            cid = _resolve_conversation(con, conversation_id)
            row = con.execute("SELECT * FROM conversation_summaries WHERE conversation_id = ?", (cid,)).fetchone()
            return {"success": True, **_summary_dict(row)}
    except (OSError, ValueError, sqlite3.Error) as exc:
        return {"success": False, "error": str(exc)}


@server.tool()
def agy_conversation_messages(
    conversation_id: Annotated[str, Field(description="Conversation id, or a unique prefix.")],
    limit: Annotated[int, Field(description="Return the last N messages; 0 = all.")] = 20,
    max_chars: Annotated[int, Field(description="Truncate each message to this many characters; 0 = no limit.")] = 2000,
    role: Annotated[Literal["all", "user", "agent"], Field(description="Only user messages, only agent replies, "
                                                                       "or all.")] = "all",
) -> dict[str, Any]:
    """User messages and agent replies of an agy conversation, in step order, from agy's local full-text index.

    Tool calls and command output are not included. A conversation that agy has not indexed yet (new or still
    running) has no messages for a while. Read-only.
    """
    try:
        with closing(_summaries_db()) as con:
            cid = _resolve_conversation(con, conversation_id)
            rows = con.execute(
                "SELECT user_body, agent_body, user_step_byte_offsets, agent_step_byte_offsets "
                "FROM conversations_fts WHERE conversation_id = ? AND CAST(chunk_index AS INTEGER) >= 0 "
                "ORDER BY CAST(chunk_index AS INTEGER)", (cid,)).fetchall()
    except (OSError, ValueError, sqlite3.Error) as exc:
        return {"success": False, "error": str(exc)}
    messages = []
    for r in rows:
        if role in ("all", "user"):
            messages += [{"step": s, "role": "user", "text": t}
                         for s, t in split_body(r["user_body"], r["user_step_byte_offsets"])]
        if role in ("all", "agent"):
            messages += [{"step": s, "role": "agent", "text": t}
                         for s, t in split_body(r["agent_body"], r["agent_step_byte_offsets"])]
    messages.sort(key=lambda m: m["step"])
    total = len(messages)
    if limit > 0:
        messages = messages[-limit:]
    for m in messages:
        if max_chars > 0 and len(m["text"]) > max_chars:
            m["text"] = m["text"][:max_chars] + "... (truncated)"
    out: dict[str, Any] = {"success": True, "conversation_id": cid, "total": total, "messages": messages}
    if not rows:
        out["note"] = "agy has not indexed this conversation yet (new or still running); try again later."
    return out


@server.tool()
def agy_conversations_search(
    query: Annotated[str, Field(description="Text to find (case-insensitive for ASCII) in titles, previews, user "
                                            "messages and agent replies.")],
    limit: Annotated[int, Field(description="Maximum conversations to return; 0 = all.")] = 20,
    workspace: _opt(str, "Only conversations whose workspace path contains this text.") = None,
) -> dict[str, Any]:
    """Search local agy conversations for text. Returns matching conversations (most recently modified first)
    with a snippet around the match. Read-only."""
    q = (query or "").strip()
    if not q:
        return {"success": False, "error": "query must not be empty"}
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    try:
        with closing(_summaries_db()) as con:
            hits: dict[str, dict[str, Any]] = {}
            for r in con.execute(
                    "SELECT conversation_id, user_body, agent_body, title FROM conversations_fts "
                    "WHERE user_body LIKE ? ESCAPE '\\' OR agent_body LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\'",
                    (like, like, like)):
                if r["conversation_id"] in hits:
                    continue
                for field in ("user_body", "agent_body", "title"):
                    text = r[field] or ""
                    pos = text.lower().find(q.lower())
                    if pos >= 0:
                        snippet = text[max(0, pos - 80): pos + len(q) + 80].replace("\n", " ")
                        hits[r["conversation_id"]] = {"matched_in": field, "snippet": snippet}
                        break
            for r in con.execute("SELECT conversation_id, preview FROM conversation_summaries "
                                 "WHERE preview LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\'", (like, like)):
                hits.setdefault(r["conversation_id"], {"matched_in": "preview", "snippet": (r["preview"] or "")[:200]})
            results = []
            if hits:
                marks = ",".join("?" * len(hits))
                rows = con.execute(f"SELECT * FROM conversation_summaries WHERE conversation_id IN ({marks}) "
                                   "ORDER BY last_modified_time DESC", list(hits)).fetchall()
                for row in rows:
                    item = _summary_dict(row)
                    if workspace and not any(workspace.lower() in str(w).lower()
                                             for w in item.get("workspaces") or []):
                        continue
                    results.append({**{k: item.get(k) for k in ("conversation_id", "title", "preview",
                                                                 "last_modified_time", "step_count", "workspaces")},
                                    **hits[row["conversation_id"]]})
    except (OSError, sqlite3.Error) as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "total": len(results), "conversations": results[:limit] if limit > 0 else results}


@server.tool()
def agy_conversations_clean(
    ids: _opt(list[str], "Conversation ids to delete. Omit to match by the conditions below.") = None,
    older_than: _opt(str, "--older-than, e.g. 30d, 2w, 24h.") = None,
    min_size: _opt(str, "--min-size, e.g. 50MB.") = None,
    keep_recent: _opt(int, "--keep-recent: always keep the N most recently modified conversations.") = None,
    dry_run: Annotated[bool, Field(description="Default true: only preview what matches. Set false to delete.")] = True,
    confirm: Annotated[bool, Field(description="Required with dry_run=false. Deletion is permanent: ask the user "
                                               "first.")] = False,
) -> dict[str, Any]:
    """Delete old or given agy conversations (`agy conversations clean`). Previews by default."""
    if not dry_run and not confirm:
        return {"success": False, "error": "deleting needs dry_run=false and confirm=true; ask the user first"}
    if not ids and not older_than and not min_size:
        return {"success": False, "error": "give at least one of ids, older_than or min_size"}
    args = ["conversations", "clean"]
    if older_than:
        args.append(f"--older-than={older_than}")
    if min_size:
        args.append(f"--min-size={min_size}")
    if keep_recent is not None:
        args.append(f"--keep-recent={keep_recent}")
    args.append("--dry-run" if dry_run else "--yes")
    args += ids or []
    return simple_result(run_agy(args, timeout=300))


@server.tool()
def agy_conversations_compact(
    ids: _opt(list[str], "Conversation ids; omit for every idle conversation.") = None,
    undo: Annotated[bool, Field(description="--undo: restore the given conversations from their backups.")] = False,
    delete_backups: Annotated[bool, Field(description="--delete-backups: delete pre-compact backups (permanent).")] = False,
    dry_run: Annotated[bool, Field(description="Default true: only preview. Set false to run.")] = True,
) -> dict[str, Any]:
    """Shrink idle conversations to save disk space, keeping the originals as backups (`agy conversations
    compact`); can also restore or delete the backups. Previews by default."""
    args = ["conversations", "compact"]
    if undo:
        args.append("--undo")
    if delete_backups:
        args.append("--delete-backups")
    args.append("--dry-run" if dry_run else "--yes")
    args += ids or []
    return simple_result(run_agy(args, timeout=600))


# ---------------------------------------------------------------------------
# MCP servers, plugins, remote control
# ---------------------------------------------------------------------------


@server.tool()
def agy_mcp_servers() -> dict[str, Any]:
    """MCP servers configured for agy (`agy mcp list`)."""
    return simple_result(run_agy(["mcp", "list"], timeout=60))


@server.tool()
def agy_mcp_add(
    name: Annotated[str, Field(description="Unique server name.")],
    command_or_url: Annotated[str, Field(description="Executable of a stdio server, or URL of an http server.")],
    args: _opt(list[str], "Arguments for the stdio command.") = None,
    env: _opt(dict[str, str], "Environment variables, KEY: value.") = None,
    headers: _opt(dict[str, str], "HTTP headers for an http server, Key: Value.") = None,
    transport: _opt(Literal["stdio", "http"], "Server type; http(s) URLs are detected automatically.") = None,
) -> dict[str, Any]:
    """Add or update an MCP server in agy's config (`agy mcp add`). Changes the user's config: ask first."""
    cmd = ["mcp", "add"]
    if transport:
        cmd.append(f"--type={transport}")
    cmd += [f"--env={k}={v}" for k, v in (env or {}).items()]
    cmd += [f"--header={k}: {v}" for k, v in (headers or {}).items()]
    cmd.append(name)
    rest = [command_or_url, *(args or [])]
    if any(a.startswith("-") for a in rest):
        cmd.append("--")
    return cli_result(run_agy(cmd + rest, timeout=60))


@server.tool()
def agy_mcp_remove(name: Annotated[str, Field(description="Server name.")]) -> dict[str, Any]:
    """Remove an MCP server from agy's config (`agy mcp remove`). Changes the user's config: ask first."""
    return cli_result(run_agy(["mcp", "remove", name], timeout=60))


@server.tool()
def agy_mcp_set_enabled(name: Annotated[str, Field(description="Server name.")],
                        enabled: Annotated[bool, Field(description="true to enable, false to disable.")]) -> dict[str, Any]:
    """Enable or disable one of agy's MCP servers (`agy mcp enable` / `disable`); its config is kept."""
    return cli_result(run_agy(["mcp", "enable" if enabled else "disable", name], timeout=60))


@server.tool()
def agy_plugins() -> dict[str, Any]:
    """Installed agy plugins (`agy plugin list --json`)."""
    return simple_result(run_agy(["plugin", "list", "--json"], timeout=60), parse_json=True)


@server.tool()
def agy_plugin_install(target: Annotated[str, Field(description="A plugin directory, or plugin[@marketplace].")]) -> dict[str, Any]:
    """Install an agy plugin (`agy plugin install`). Changes the user's setup: ask first."""
    return cli_result(run_agy(["plugin", "install", target], timeout=300))


@server.tool()
def agy_plugin_uninstall(name: Annotated[str, Field(description="Plugin name.")]) -> dict[str, Any]:
    """Uninstall an agy plugin (`agy plugin uninstall`). Ask the user first."""
    return cli_result(run_agy(["plugin", "uninstall", name], timeout=120))


@server.tool()
def agy_plugin_set_enabled(name: Annotated[str, Field(description="Plugin name.")],
                           enabled: Annotated[bool, Field(description="true to enable, false to disable.")]) -> dict[str, Any]:
    """Enable or disable an agy plugin (`agy plugin enable` / `disable`)."""
    return cli_result(run_agy(["plugin", "enable" if enabled else "disable", name], timeout=60))


@server.tool()
def agy_plugin_import(source: _opt(str, "Where to import from: gemini, claude, or a path. Omit for agy's "
                                         "default.") = None) -> dict[str, Any]:
    """Import plugins from Gemini or Claude into agy (`agy plugin import`). Changes the user's setup: ask first."""
    return cli_result(run_agy(["plugin", "import", *([source] if source else [])], timeout=300))


@server.tool()
def agy_plugin_validate(
    target: _opt(str, "A plugin directory or plugin.json, a .zip (file or https URL), a GitHub repository URL, or a "
                      "marketplace.json. Omit for the server's current directory.") = None,
    strict: Annotated[bool, Field(description="--strict: also fail on warnings.")] = False,
) -> dict[str, Any]:
    """Check a plugin the way agy's loader reads it (`agy plugin validate --json`): errors, warnings and notes.
    Read-only; nothing is installed."""
    cmd = ["plugin", "validate", *([target] if target else []), "--json"]
    if strict:
        cmd.append("--strict")
    res = run_agy(cmd, timeout=300)
    out = cli_result(res)
    parsed = parse_json_output(res.get("stdout") or "")
    if parsed is not None and not isinstance(parsed, str):
        out["report"] = parsed
        out.pop("stdout", None)
    return out


@server.tool()
def agy_remote_control(
    action: Annotated[Literal["status", "start", "stop"], Field(description="status, start (register and start the "
                                                                            "daemon) or stop (stop and unregister).")] = "status",
    name: _opt(str, "With start: this machine's name shown in Remote Control.") = None,
    session: Annotated[bool, Field(description="With start: run only for this login session instead of starting "
                                               "at boot.")] = False,
) -> dict[str, Any]:
    """Manage agy's Remote Control daemon (`agy remote-control`), which lets the web or mobile app use this
    machine's agy. start and stop change a system daemon: ask the user first."""
    cmd = ["remote-control", action]
    if action == "start":
        if name:
            cmd.append(f"--name={name}")
        if session:
            cmd.append("--session")
    return cli_result(run_agy(cmd, timeout=120))


@server.tool()
def agy_cli(args: Annotated[list[str], Field(description="Arguments after `agy`, e.g. [\"conversations\", "
                                                         "\"list\", \"--limit=5\"].")],
            cwd: P_Cwd = None,
            stdin: _opt(str, "Text to send on stdin.") = None,
            timeout_sec: Annotated[int, Field(description="Timeout in seconds.")] = 300) -> dict[str, Any]:
    """Run any agy subcommand and return its stdout/stderr, for features no other tool covers.

    Do not use it to start the interactive UI.
    """
    return cli_result(run_agy(args, cwd=cwd, timeout=timeout_sec, stdin_text=stdin))


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
