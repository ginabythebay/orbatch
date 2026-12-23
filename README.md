# orbatch

Issue and batch tooling.

## Packages

| Path | Console script | What it does |
| --- | --- | --- |
| `tools/batch` | `batch` | Drives agent VMs over a stack of issues (`batch run`), or over one branch (`batch vwt`) |
| `tools/orbit` | `orbit` | GitHub issue and epic management, CLI and TUI |
| `tools/review` | `review-diff`, `review-html` | Fresh-eyes code review over a diff or PR |
| `tools/snippets` | `snippets` | Per-epic activity and accomplishment rollups |
| `packages/ghgql` | — | Shared GitHub GraphQL transport, repo detection, issue label and body mutations, and the batch-label vocabulary |
| `packages/portability` | — | Digests of the repos orbatch was extracted from, and the guard that keeps them out |
| `packages/shellcomp` | — | Shared bash-completion helper for the click CLIs |

## Layout

A uv workspace. Every package is a member, and they depend on each other
through `[tool.uv.sources]` rather than by path, so a checkout resolves
without reference to anything outside it.

## Development

```bash
uv sync

# The suite. Locally this deselects the tests marked `slow` (wheel builds,
# isolated venvs, full TUI boots); CI runs everything.
uv run pytest

# The full suite, slow tests included. Run this before pushing.
uv run pytest --slow

# ruff check, ruff format --check, basedpyright. Stops at the first failure.
dev/lint
```

## Configuration

`.orbit.toml` at the repo root names the current sprint milestone and the
backlog. `orbit` discovers it through `git rev-parse --show-toplevel`, so
commands work from any subdirectory.

`batch.toml` at the root of the repo being driven names the seed image, the
slug, the git author, the keychain item holding the guest token, the five
commands `batch` shells out to, and, under an optional `[models]` table, the
model each step (`default`, `plan`, `implement`, `review`, `debug`) runs on.
It belongs to that repo, not to this one, so `batch --repo PATH` (or a
working directory inside the checkout) is what locates it.

`batch init [DEST]` starts a new repo with a filled-in `batch.toml`, the
scripts it names, `dev/lint`, Claude hooks and guidance, a GitHub Actions
workflow and a Python package skeleton; `--typescript` adds a tsc-checked
JavaScript layer. It asks for anything not passed as an option, writes files
only, and refuses to overwrite any. `batch adopt [DEST]` adds just the
batch layer — `batch.toml`, the scripts it names and their guidance — to an
existing repository, taking the slug from its `origin`; it skips any file
that already exists rather than merging into it. The templates live in
`tools/batch/src/batch/templates/`.

`$XDG_CONFIG_HOME/orbatch/snippets.toml` (by default
`~/.config/orbatch/snippets.toml`) lists the checkouts a `snippets` rollup
covers. Each entry needs a `path`; the GitHub slug comes from that
checkout's `origin` remote. A repo reports deploy counts only if it names
the Grafana annotation tag to count.

```toml
[[repo]]
path = "~/Source/example/orbatch"

[[repo]]
path = "~/Source/example/widget"
deploy_tag = "deploy"
```

With no such file, `snippets` reports on the surrounding checkout alone.
`snippets --repo PATH` (repeatable) replaces the configured list.
