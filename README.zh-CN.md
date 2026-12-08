# agy-cli-mcp

[English](README.md) | [简体中文](README.zh-CN.md)

**一个工具：让你电脑上的其他模型和智能体软件，调用本机 Google Antigravity CLI（agy）里的模型。**

agy-cli-mcp 是一个 [Model Context Protocol](https://modelcontextprotocol.io)（MCP）服务器，封装本机的 `agy` 命令。任何 MCP 客户端都能使用它：Claude Code、Codex CLI，或其他智能体和 harness 软件。通过它，你正在用的模型可以把任务交给 agy（Antigravity 里的 Gemini、Claude 等模型）、向它提问、和它多轮对话、请它做代码审查，或在后台运行耗时的 agy 任务，结果以结构化数据返回。

```
Claude Code / Codex CLI / 其他模型和 harness
        │  MCP（stdio）
        ▼
  agy-cli-mcp  ──►  agy --print … --output-format stream-json  ──►  Antigravity 里的 Gemini / Claude / …
        ▲                                                            │
        └──────────── 回复、用过的工具、步骤、用量 ◄──────────────────┘
```

> 本项目是非官方社区项目，与 Google、Anthropic、OpenAI 无关联，也未获其认可。
> 它使用你自己的 Antigravity 登录，用量计入该账户的额度。

## 功能

- **模型之间对话。** `agy` 返回 `conversation_id`，把它传回去（或调用 `agy_continue`）就能在同一个 agy 对话里带着上下文继续交流。
- **代码审查。** `agy_review` 用 git 收集未提交改动、某个分支或某个提交的差异，交给 agy 审查并要求它不改文件，按优先级（P0–P3）列出问题。
- **后台任务。** `agy_start` 立即返回 `job_id`，之后用 `agy_status`、`agy_wait`、`agy_read`（原始事件）、`agy_result`、`agy_cancel` 跟进。任务运行在独立进程里，MCP 服务器重启后仍然保留。等待期间会向客户端报告进度。
- **结构化结果。** 每次运行都返回回复、agy 状态、用过的工具、步骤数、token 用量、结构化输出（配合 `json_schema`）和错误。
- **支持 agy 的全部参数。** `model`、`effort`、`agent`、`mode`、`add_dirs`、`json_schema`、`settings`、`sandbox`、`project`、`new_project`、`remote_agent`、`disable_slash_commands`、`timeout_sec`。
- **本地对话。** 列出、全文搜索（支持中文）、读取和查看 agy 保存的对话；压缩或删除旧对话（默认只预览）。
- **配置管理。** 额度、模型和 agent；增删、启停 agy 的 MCP 服务器；安装、卸载、启停、导入、校验插件；Remote Control 的状态查询、启动和停止。
- **其余命令。** `agy_cli` 可以运行任意 `agy` 子命令。
- **长提示词。** agy 只能从命令行读取提示词，而 Windows 的命令行上限是 32767 个字符。超过 20000 个字符的提示词会写成文件，让 agy 去读。

## 前置条件

- 已安装并登录的 Antigravity CLI（`agy`）。
- [uv](https://docs.astral.sh/uv/)（用 `uvx` 运行服务器），或 Python 3.12 以上。
- 支持 stdio 服务器的 MCP 客户端：Claude Code、Codex CLI 或其他。

先确认 agy 可用：

```bash
agy --version
agy usage
```

## 安装

服务器由 MCP 客户端启动。下面的命令都把它注册为 `agy`。先决定权限（见[权限](#权限)）。

### Claude Code

```bash
claude mcp add agy -s user -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

自动批准所有工具请求（相当于 Antigravity 的“极速”）：

```bash
claude mcp add agy -s user -e AGY_CLI_MCP_SKIP_PERMISSIONS=1 -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

新开一个 Claude Code 会话，就可以说“让 agy 审查我未提交的改动”或“通过 agy 问问 Gemini 对这个设计的看法”。工具名是 `mcp__agy__agy`、`mcp__agy__agy_review` 等。

### Codex CLI

```bash
codex mcp add agy -- uvx --from git+https://github.com/Godwolfs/agy-cli-mcp agy-cli-mcp
```

Codex 默认只给 MCP 服务器 10 秒启动时间、每次工具调用 60 秒。这对 `uvx` 首次下载和大多数 agy 任务都太短，需要在 `~/.codex/config.toml` 里调大：

```toml
[mcp_servers.agy]
command = "uvx"
args = ["--from", "git+https://github.com/Godwolfs/agy-cli-mcp", "agy-cli-mcp"]
startup_timeout_sec = 120
tool_timeout_sec = 1800

[mcp_servers.agy.env]
AGY_CLI_MCP_WAIT_SEC = "1700"
```

设置 `AGY_CLI_MCP_WAIT_SEC` 后，还没跑完的任务会在 Codex 的工具超时之前返回 `job_id`，Codex 再用 `agy_wait` 或 `agy_result` 取结果。

### 其他 MCP 客户端

大多数客户端接受这样的配置：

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

如果客户端对工具调用有固定的等待上限，把 `AGY_CLI_MCP_WAIT_SEC` 设得比它小。要固定版本，改用 `git+https://github.com/Godwolfs/agy-cli-mcp@v0.1.0`。

### 从本地源码运行

```bash
git clone https://github.com/Godwolfs/agy-cli-mcp
cd agy-cli-mcp
uv sync
```

然后在客户端里把命令设为 `<源码目录>/.venv/bin/agy-cli-mcp`（Windows：`<源码目录>\.venv\Scripts\agy-cli-mcp.exe`）。

## 权限

agy 在任何模式下都能读写文件、执行命令。哪些工具请求可以不经询问直接执行，由 agy 自己的权限设置决定。print 模式下 agy 无法询问你，没有被自动批准的请求会直接失败。

| 层级 | 方式 |
| --- | --- |
| 单次调用 | `dangerously_skip_permissions`：`true` 批准所有工具请求，`false` 交给 agy 的设置。另有 `sandbox`（限制终端）和 `mode`（`accept-edits`、`auto`、`plan`）。 |
| 服务器默认值 | 在客户端的 MCP 配置里设置 `AGY_CLI_MCP_SKIP_PERMISSIONS=1`。 |
| agy 设置 | agy 自己配置里的权限预设（例如“极速”）。 |

调用参数优先于环境变量。两者都没有时，服务器不传权限参数，按 agy 的设置处理。

`agy_review` 始终带 `--dangerously-skip-permissions` 运行，因为读文件和运行 git 需要工具权限；它的提示词要求 agy 不做任何修改。普通运行如果只想让 agy 分析，在提示词里写明，并可以传 `sandbox: true`。

## 工具

| 分组 | 工具 | 作用 |
| --- | --- | --- |
| 运行 | `agy` | 运行任务并等待结果。传 `conversation_id` 则继续该对话。 |
| | `agy_start` | 在后台启动任务，返回 `job_id`。 |
| | `agy_continue` | 按 id 继续对话，或继续最近的对话。 |
| | `agy_review` | 代码审查：未提交改动、相对基准分支或某个提交。 |
| 任务 | `agy_status` | 任务状态、`conversation_id` 和步骤进度。 |
| | `agy_wait` | 等待任务结束并返回结果。 |
| | `agy_result` | 回复、状态、用过的工具、用量、错误。 |
| | `agy_read` | 分页读取任务的原始 stream-json 事件。 |
| | `agy_cancel` | 停止任务及其子进程。 |
| | `agy_jobs` | 列出任务，最新的在前。 |
| | `agy_purge_jobs` | 删除 N 天前的任务记录。 |
| 对话 | `agy_conversations_list` | 已保存的对话和磁盘占用。 |
| | `agy_conversations_search` | 在标题、用户消息和 agent 回复中全文搜索。 |
| | `agy_conversation_info` | 对话摘要。 |
| | `agy_conversation_messages` | 按顺序列出用户消息和 agent 回复。 |
| | `agy_conversations_clean` | 删除旧对话或指定对话（默认只预览，需要 `confirm`）。 |
| | `agy_conversations_compact` | 压缩空闲对话，恢复或删除备份（默认只预览）。 |
| 环境 | `agy_usage` | 各模型组的额度。 |
| | `agy_models` / `agy_agents` | 可用模型 / agent。 |
| | `agy_version` / `agy_doctor` | 版本、调用方式和默认值 / 环境检查。 |
| | `agy_changelog` | 更新日志。 |
| 配置 | `agy_mcp_servers`、`agy_mcp_add`、`agy_mcp_remove`、`agy_mcp_set_enabled` | 管理 agy 的 MCP 服务器。 |
| | `agy_plugins`、`agy_plugin_install`、`agy_plugin_uninstall`、`agy_plugin_set_enabled`、`agy_plugin_import`、`agy_plugin_validate` | 管理 agy 的插件。 |
| | `agy_remote_control` | Remote Control 守护进程：查看状态、启动、停止。 |
| 其他 | `agy_cli` | 运行任意其他 `agy` 子命令。 |

agy 看不到客户端里的对话，提示词里要写清它需要的全部信息。

## 配置

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| `AGY_CLI_MCP_SKIP_PERMISSIONS` | 不设置（用 agy 设置） | 设为 `1` / `true` 时默认传 `--dangerously-skip-permissions`。 |
| `AGY_CLI_MCP_WAIT_SEC` | `1800` | `agy`、`agy_continue`、`agy_review` 最多等待多少秒，超时则返回仍在运行的 `job_id`。应小于客户端的工具调用超时。 |
| `AGY_CLI_MCP_DONE_GRACE_SEC` | `10` | agy 进程发出最终事件后还不退出时，等待多少秒后将其结束。 |
| `AGY_CLI_MCP_HOME` | `~/.agy-cli-mcp` | 任务记录的存放位置。 |
| `AGY_BIN` | 从 `PATH` 查找 | `agy` 可执行文件的路径。 |
| `AGY_DATA_DIR` | `~/.gemini/antigravity-cli` | agy 的数据目录，对话类工具从这里读取。 |

## 说明

- 对话类工具以只读方式读取 agy 的本地索引 `conversation_summaries.db`。对话变化后，agy 要过一会儿才更新索引，所以新建或正在运行的对话可能暂时读不到消息。这个索引格式属于 agy 内部实现，版本更新后可能变化。
- `agy_conversation_messages` 返回用户消息和 agent 回复的文字，不含工具调用和命令输出。
- 搜索用普通的子串匹配，中文等不带空格的文字也能搜到。

## 测试环境

agy 1.5.25、mcp 2.3.0、Python 3.13、Windows 11，通过 MCP stdio 客户端测试。CI 在 Windows 和 Ubuntu 上运行测试。

## 开发

```bash
uv sync
uv run ruff check src tests
uv run pytest
```

测试使用假的 agy CLI（`tests/fake_agy.py`）和合成的对话索引，不需要登录 Antigravity。

## 相关项目

[codex-cli-mcp](https://github.com/Godwolfs/codex-cli-mcp)：为 OpenAI Codex CLI（GPT 模型）提供同样的功能。

## 许可证

[MIT](LICENSE)
