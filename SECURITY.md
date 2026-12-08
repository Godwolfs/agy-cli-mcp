# Security Policy

## What this server can do

agy-cli-mcp starts the Antigravity CLI (`agy`) on your machine with your Antigravity login. agy can read and write
files and run commands in every mode; with `--dangerously-skip-permissions` (see the README) it does so without
asking. Anything that can call this MCP server can do the same, so register it only in clients you trust.

The conversation tools read agy's local conversation index (`~/.gemini/antigravity-cli/conversation_summaries.db`)
in read-only mode. They return the text of your past agy conversations to the calling client.

## Reporting a vulnerability

Please report security issues privately through
[GitHub private vulnerability reporting](https://github.com/Godwolfs/agy-cli-mcp/security/advisories/new),
not in a public issue. Include the version, your OS, the steps to reproduce and the impact you expect.

You should get a first response within 7 days. Fixes are released for the latest version only.

Problems in the Antigravity CLI itself should be reported to Google through Antigravity's own feedback channels.
