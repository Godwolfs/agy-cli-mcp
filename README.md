# agy-cli-mcp

[English](README.md) | [简体中文](README.zh-CN.md)

**A tool that lets other models and agent harnesses on your computer call the models in your local Google Antigravity CLI (agy).**

agy-cli-mcp is a [Model Context Protocol](https://modelcontextprotocol.io) server that wraps the `agy` command on your machine. Any MCP client can use it: Claude Code, the Codex CLI, or another agent or harness. Through it, the model you are already using can hand a task to agy (Gemini, Claude or another model available in Antigravity), ask it a question, keep a multi-turn conversation with it, get a code review from it, or run long agy jobs in the background, and get the results back as structured data.

```
Claude Code / Codex CLI / other models and harnesses
        │  MCP (stdio)
        ▼
  agy-cli-mcp  ──►  agy --print … --output-format stream-json  ──►  Gemini / Claude / … in Antigravity
        ▲                                                             │
        └──────────── response, tools used, steps, usage ◄────────────┘
```

> This is an unofficial community project. It is not affiliated with or endorsed by Google, Anthropic or OpenAI.
> It uses your own Antigravity login; usage counts against that account's quota.

## Features

- **Conversations between models.** `agy` returns a `conversation_id`. Pass it back (or call `agy_continue`) to keep talking in the same agy conversation, with its context.
- **Code review.** `agy_review` collects the diff of uncommitted changes, a branch or a commit with git and asks agy to review it without changing files, listing findings by priority (P0–P3).
- **Background jobs.** `agy_start` returns a `job_id` at once. Follow it with `agy_status`, `agy_wait`, `agy_read` (raw events), `agy_result` and `agy_cancel`. Jobs run in a detached process and survive a restart of the MCP server. Waiting calls report progress to the client.
- **Structured results.** Each run reports the response, agy's status, the tools agy used, step counts, token usage, structured output (with `json_schema`) and errors.
- **Every agy flag.** `model`, `effort`, `agent`, `mode`, `add_dirs`, `json_schema`, `settings`, `sandbox`, `project`, `new_project`, `remote_agent`, `disable_slash_commands`, `timeout_sec`.
- **Local conversations.** List, search (full text, Chinese included), read and inspect agy's saved conversations; compact or delete old ones (preview by default).
- **Configuration.** Quota, models and agents; add, remove, enable and disable agy's MCP servers; install, remove, enable, import and validate plugins; Remote Control status, start and stop.
- **Everything else.** `agy_cli` runs any other `agy` subcommand.
- **Long prompts.** agy reads the prompt only from its command line, which Windows limits to 32767 characters. Prompts over 20000 characters are written to a file that agy is told to read.

## Requirements

- The Antigravity CLI (`agy`), installed and logged in.
- [uv](https://docs.astral.sh/uv/) to run the server with `uvx`, or Python 3.12+.
- An MCP client that supports stdio servers: Claude Code, the Codex CLI, or another.

Check agy first:

```bash
agy --version
agy usage
```

## Install

Your MCP client starts the server. The commands below register it under the name `agy`. Decide on permissions first (see [Permissions](#permissions)).

### Claude Code

```bash
claude mcp add agy -s user -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

With all tool requests approved automatically (Antigravity's "turbo"):

```bash
claude mcp add agy -s user -e AGY_CLI_MCP_SKIP_PERMISSIONS=1 -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

Start a new Claude Code session and ask, for example, *"Ask agy to review my uncommitted changes"* or *"Ask Gemini through agy for a second opinion on this design."* The tools appear as `mcp__agy__agy`, `mcp__agy__agy_review`, and so on.

### Codex CLI

```bash
codex mcp add agy -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

Codex gives an MCP server 10 seconds to start and a tool call 60 seconds to finish by default. That is too short for the first `uvx` download and for most agy runs, so raise both in `~/.codex/config.toml`:

```toml
[mcp_servers.agy]
command = "uvx"
args = ["--from", "git+https://github.com/Godwolfs/agy-cli-mcp", "agy-cli-mcp"]
startup_timeout_sec = 120
tool_timeout_sec = 1800

[mcp_servers.agy.env]
AGY_CLI_MCP_WAIT_SEC = "1700"
```

`AGY_CLI_MCP_WAIT_SEC` makes a run that is still going return a `job_id` before Codex's tool timeout; Codex can then call `agy_wait` or `agy_result`.

### Other MCP clients

Most clients accept an entry like this:

```json
{
  "mcpServers": {
    "agy": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Godwolfs/agy-cli-mcp", "agy-cli-mcp"],
      "env": {}
    }
  }
}
```

If your client stops waiting for a tool call after a fixed time, set `AGY_CLI_MCP_WAIT_SEC` below that limit. To pin a release, use `git+https://github.com/Godwolfs/agy-cli-mcp@v0.1.0`.

### From a local checkout

```bash
git clone https://github.com/Godwolfs/agy-cli-mcp
cd agy-cli-mcp
uv sync
```

Then register `<checkout>/.venv/bin/agy-cli-mcp` (Windows: `<checkout>\.venv\Scripts\agy-cli-mcp.exe`) as the command in your client.

## Permissions

agy can read and write files and run commands in every mode. Which tool requests it may carry out without asking is set by agy's own permission settings. In print mode agy cannot ask you, so a request that is not approved automatically fails.

| Level | How |
| --- | --- |
| Per call | `dangerously_skip_permissions`: `true` approves every tool request, `false` leaves it to agy's settings. Also `sandbox` (terminal restrictions) and `mode` (`accept-edits`, `auto`, `plan`). |
| Server default | `AGY_CLI_MCP_SKIP_PERMISSIONS=1` in the client's MCP config. |
| agy settings | agy's permission preset (for example "turbo") in its own configuration. |

A value in the call wins over the env var. Without either, the server passes no permission flag and agy's settings apply.

`agy_review` always runs with `--dangerously-skip-permissions`, because reading files and running git needs tool approval; its prompt tells agy not to change anything. To have a normal run only analyze, say so in the prompt and consider `sandbox: true`.

## Tools

| Group | Tool | What it does |
| --- | --- | --- |
| Run | `agy` | Run a task and wait for the result. Pass `conversation_id` to continue a conversation. |
| | `agy_start` | Start a task in the background; returns a `job_id`. |
| | `agy_continue` | Continue a conversation by id, or the most recent one. |
| | `agy_review` | Code review of uncommitted changes, a base branch or a commit. |
| Jobs | `agy_status` | Status of a job, its `conversation_id` and step progress. |
| | `agy_wait` | Wait for a job, then return its result. |
| | `agy_result` | Response, status, tools used, usage, errors. |
| | `agy_read` | Raw stream-json events of a job, paged. |
| | `agy_cancel` | Stop a job and its child processes. |
| | `agy_jobs` | List jobs, newest first. |
| | `agy_purge_jobs` | Delete job records older than N days. |
| Conversations | `agy_conversations_list` | Saved conversations and disk use. |
| | `agy_conversations_search` | Full-text search in titles, user messages and agent replies. |
| | `agy_conversation_info` | Summary of a conversation. |
| | `agy_conversation_messages` | User messages and agent replies, in order. |
| | `agy_conversations_clean` | Delete old or given conversations (preview by default, `confirm` required). |
| | `agy_conversations_compact` | Shrink idle conversations, restore or delete backups (preview by default). |
| Environment | `agy_usage` | Quota per model group. |
| | `agy_models` / `agy_agents` | Available models / agents. |
| | `agy_version` / `agy_doctor` | Version, invocation and defaults / environment check. |
| | `agy_changelog` | Release notes. |
| Configuration | `agy_mcp_servers`, `agy_mcp_add`, `agy_mcp_remove`, `agy_mcp_set_enabled` | Manage agy's MCP servers. |
| | `agy_plugins`, `agy_plugin_install`, `agy_plugin_uninstall`, `agy_plugin_set_enabled`, `agy_plugin_import`, `agy_plugin_validate` | Manage agy's plugins. |
| | `agy_remote_control` | Remote Control daemon: status, start, stop. |
| Other | `agy_cli` | Run any other `agy` subcommand. |

agy cannot see your client's conversation, so the prompt must contain everything it needs.

## Configuration

| Env var | Default | Meaning |
| --- | --- | --- |
| `AGY_CLI_MCP_SKIP_PERMISSIONS` | unset (agy settings) | `1` / `true` to pass `--dangerously-skip-permissions` by default. |
| `AGY_CLI_MCP_WAIT_SEC` | `1800` | How long `agy`, `agy_continue` and `agy_review` wait before returning a running `job_id`. Keep it below your client's tool-call timeout. |
| `AGY_CLI_MCP_DONE_GRACE_SEC` | `10` | Seconds an agy process may stay alive after its final event before it is stopped. |
| `AGY_CLI_MCP_HOME` | `~/.agy-cli-mcp` | Where job records are kept. |
| `AGY_BIN` | found on `PATH` | Path to the `agy` executable. |
| `AGY_DATA_DIR` | `~/.gemini/antigravity-cli` | agy's data directory, read by the conversation tools. |

## Notes

- The conversation tools read agy's local index `conversation_summaries.db` in read-only mode. agy indexes a conversation some time after it changes, so a new or running conversation may have no messages yet. This index format is internal to agy and may change between versions.
- `agy_conversation_messages` returns the text of user messages and agent replies; tool calls and command output are not included.
- Search uses plain substring matching, so Chinese and other text without spaces is found too.

## Tested with

agy 1.5.25, mcp 2.3.0, Python 3.13 on Windows 11, through an MCP stdio client. CI runs the tests on Windows and Ubuntu.

## Development

```bash
uv sync
uv run ruff check src tests
uv run pytest
```

The tests use a fake agy CLI (`tests/fake_agy.py`) and a synthetic conversation index, so they need no Antigravity login.

## Related

[codex-cli-mcp](https://github.com/Godwolfs/codex-cli-mcp) does the same for the OpenAI Codex CLI (GPT models).

## License

[MIT](LICENSE)
