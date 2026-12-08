# Contributing

Issues and pull requests are welcome.

## Setup

```bash
git clone https://github.com/Godwolfs/agy-cli-mcp
cd agy-cli-mcp
uv sync
```

## Before you open a pull request

```bash
uv run ruff check src tests
uv run pytest
```

- The tests use a fake agy CLI (`tests/fake_agy.py`). Extend it rather than calling the real agy in tests.
- Keep tool descriptions in English and accurate: MCP clients show them to the model.
- For a new agy flag or subcommand, say which agy version you tested it with.
- Add a line to `CHANGELOG.md` under an "Unreleased" heading.

By contributing, you agree that your contribution is licensed under the MIT License.
