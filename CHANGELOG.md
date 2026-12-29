# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- Windows: starting a job no longer opens a console window.

## [0.1.0] - 2026-12-08

First public release.

### Added

- MCP server for the local Antigravity CLI (`agy`) with 35 tools: runs (`agy`, `agy_start`, `agy_continue`,
  `agy_review`), background jobs, quota, models, agents, version and doctor, local conversations (list, full-text
  search, info, messages, clean, compact), agy's MCP servers and plugins, Remote Control, and a generic `agy_cli`
  tool.
- Detached job runner that survives server restarts and stops an agy process that lingers after its final event.
- Progress reporting while a call waits, and optional cancellation when the client abandons the call.
- `--dangerously-skip-permissions` default configurable through `AGY_CLI_MCP_SKIP_PERMISSIONS`; otherwise agy's
  own permission settings apply.
- Setup instructions for Claude Code, the Codex CLI and other MCP clients.

[0.1.0]: https://github.com/Godwolfs/agy-cli-mcp/releases/tag/v0.1.0
