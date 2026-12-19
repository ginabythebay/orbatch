# CLAUDE.md

## Commands

```bash
uv sync
%%#TYPESCRIPT%%
dev/npm-setup      # TypeScript checker, macOS + Linux builds
%%/TYPESCRIPT%%
uv run pytest
%%^TYPESCRIPT%%
dev/lint           # ruff check, ruff format --check, basedpyright
%%/TYPESCRIPT%%
%%#TYPESCRIPT%%
dev/lint           # ruff check, ruff format --check, basedpyright, tsc
%%/TYPESCRIPT%%
```

Never run `uv run basedpyright` directly; use `dev/lint`.

## Before reporting work complete

Run `uv run pytest` and `dev/lint`, and fix every failure and warning,
including in tests and scripts.

## Code style

Python %%PYTHON_VERSION%%, type hints everywhere, dataclasses over
`dict[str, object]` for internal data. Imports at the top. Zero comments by
default: add one only for a constraint the code cannot state. Docstrings only
when a caller needs something the signature cannot convey. Tests are
`tests/*_test.py`, use `tmp_path`, and never touch `$HOME` or the network;
fakes inherit the Protocol they stand in for and use `@override`.

## Version control

Conventional Commits. Create PRs with
`.claude/tools/create-pr.sh "title" <<< "body"`; the body needs a
`## Caveats` section.
%%#TYPESCRIPT%%

## JavaScript

`web/*.js` is plain JavaScript loaded as-is (no build step), type-checked by
`tsc` through JSDoc comments. Give new functions JSDoc `@param` types;
`dev/lint` fails on anything implicitly `any`.
%%/TYPESCRIPT%%
