# pyright: reportPrivateUsage=false
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import cast

import pytest
from click.testing import CliRunner

from batch.cli import cli
from batch.config import load_config
from batch.scaffold import Answers, ScaffoldError, _sections, render, write

ANSWERS = Answers(
    name="my-tool",
    slug="example-org/example-repo",
    author_name="Ada Lovelace",
    author_email="ada@example.com",
    github_token_item="acme-guest-token",
    seed_image="/images/seed.raw",
    python_version="3.14",
    typescript=False,
)
TYPESCRIPT = replace(ANSWERS, typescript=True)


def _scaffold(tmp_path: Path, answers: Answers = ANSWERS) -> Path:
    write(tmp_path, render(answers))
    return tmp_path


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def test_batch_toml_loads_with_the_answers(tmp_path: Path) -> None:
    config = load_config(_scaffold(tmp_path))

    assert config.slug == ANSWERS.slug
    assert config.author_name == ANSWERS.author_name
    assert config.author_email == ANSWERS.author_email
    assert config.github_token_item == ANSWERS.github_token_item
    assert config.seed_image == Path(ANSWERS.seed_image)


def test_every_script_batch_toml_names_is_written_executable(tmp_path: Path) -> None:
    commands = load_config(_scaffold(tmp_path)).commands

    scripts = [commands.setup, commands.session, commands.agent, commands.plan_batch]
    assert [s for s in scripts if not _executable(tmp_path / s)] == []


@pytest.mark.parametrize("answers", [ANSWERS, TYPESCRIPT], ids=["python", "ts"])
def test_no_template_syntax_survives_rendering(answers: Answers) -> None:
    rendered = render(answers)

    assert [str(p) for p in rendered if re.search(r"%%|dot-|\.tmpl$", str(p))] == []
    assert [str(p) for p, text in rendered.items() if "%%" in text] == []


@pytest.mark.parametrize("answers", [ANSWERS, TYPESCRIPT], ids=["python", "ts"])
def test_hooks_named_in_claude_settings_exist(tmp_path: Path, answers: Answers) -> None:
    root = _scaffold(tmp_path, answers)
    settings = (root / ".claude/settings.json").read_text()
    assert isinstance(json.loads(settings), dict)

    named: set[str] = set(re.findall(r"\.claude/[\w/.-]+", settings))
    assert named
    assert [n for n in named if not (root / n).is_file()] == []
    hooks = [n for n in named if n.startswith(".claude/hooks/")]
    assert [h for h in hooks if not _executable(root / h)] == []


def test_python_version_reaches_every_file_that_pins_it(tmp_path: Path) -> None:
    root = _scaffold(tmp_path, replace(ANSWERS, python_version="3.13"))
    with (root / "pyproject.toml").open("rb") as handle:
        pyproject = tomllib.load(handle)

    project = cast(dict[str, object], pyproject["project"])
    tool = cast(dict[str, dict[str, object]], pyproject["tool"])
    assert project["requires-python"] == "==3.13.*"
    assert tool["ruff"]["target-version"] == "py313"
    assert tool["pyright"]["pythonVersion"] == "3.13"
    assert (root / ".python-version").read_text() == "3.13\n"


def test_hyphenated_name_becomes_an_importable_package(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    with (root / "pyproject.toml").open("rb") as handle:
        pyproject = tomllib.load(handle)

    assert cast(dict[str, object], pyproject["project"])["name"] == "my-tool"
    assert (root / "src/my_tool/__init__.py").is_file()
    assert "my-tool" in (root / "tests/package_test.py").read_text()


def test_plan_prompt_links_to_the_repos_own_issues() -> None:
    plan = render(ANSWERS)[PurePosixPath("dev/ralph-plan.md")]

    assert "https://github.com/example-org/example-repo/issues/" in plan


def test_python_only_repo_carries_no_typescript(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)

    assert not (root / "package.json").exists()
    assert not (root / "dev/npm-setup").exists()
    for name in ("dev/lint", ".github/workflows/ci.yml", ".gitignore", "CLAUDE.md"):
        text = (root / name).read_text()
        assert "tsc" not in text, name
        assert "npm" not in text, name


def test_typescript_layer_wires_tsc_into_lint_and_ci(tmp_path: Path) -> None:
    root = _scaffold(tmp_path, TYPESCRIPT)

    package = cast(
        dict[str, dict[str, str]], json.loads((root / "package.json").read_text())
    )
    assert "typescript" in package["devDependencies"]
    assert isinstance(json.loads((root / "tsconfig.json").read_text()), dict)
    assert _executable(root / "dev/npm-setup")
    assert "tsc -p ." in (root / "dev/lint").read_text()
    assert "npm ci" in (root / ".github/workflows/ci.yml").read_text()
    assert "node_modules/" in (root / ".gitignore").read_text()
    assert "basedpyright, tsc" in (root / "CLAUDE.md").read_text()


def test_every_invalid_answer_is_reported_at_once() -> None:
    answers = replace(
        ANSWERS, name="My Tool", slug="no-slash", author_name='Ada "the" Countess'
    )

    with pytest.raises(ScaffoldError) as raised:
        _ = render(answers)

    message = str(raised.value)
    assert "name 'My Tool'" in message
    assert "slug 'no-slash'" in message
    assert "author name" in message


def test_write_refuses_to_overwrite_and_writes_nothing(tmp_path: Path) -> None:
    dest = tmp_path / "repo"
    dest.mkdir()
    _ = (dest / "README.md").write_text("mine\n")

    with pytest.raises(ScaffoldError, match=r"README\.md"):
        _ = write(dest, render(ANSWERS))

    assert (dest / "README.md").read_text() == "mine\n"
    assert sorted(p.name for p in dest.iterdir()) == ["README.md"]


def test_sections_nest_and_invert() -> None:
    text = "a\n%%#ON%%\nb\n%%^OFF%%\nc\n%%/OFF%%\n%%#OFF%%\nd\n%%/OFF%%\n%%/ON%%\ne\n"

    assert _sections(text, {"ON": True, "OFF": False}) == "a\nb\nc\ne\n"


@pytest.mark.parametrize(
    "text",
    ["%%#ON%%\n", "%%/ON%%\n", "%%#ON%%\n%%/OFF%%\n", "%%#NOPE%%\n%%/NOPE%%\n"],
    ids=["unclosed", "unopened", "mismatched", "unknown"],
)
def test_malformed_sections_are_template_errors(text: str) -> None:
    with pytest.raises(ScaffoldError):
        _ = _sections(text, {"ON": True, "OFF": False})


@pytest.fixture
def git_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gitconfig = tmp_path / "gitconfig"
    _ = gitconfig.write_text(
        "[user]\n\tname = Grace Hopper\n\temail = grace@example.com\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.mark.usefixtures("git_identity")
def test_init_prompts_with_defaults_from_dest_slug_and_git(tmp_path: Path) -> None:
    dest = tmp_path / "new-thing"

    result = CliRunner().invoke(
        cli, ["init", str(dest), "--slug", "example-org/new-thing"], input="\n" * 7
    )

    assert result.exit_code == 0, result.output
    config = load_config(dest)
    assert config.author_name == "Grace Hopper"
    assert config.author_email == "grace@example.com"
    assert config.github_token_item == "vibe-gh-token-example-org"
    assert (dest / "src/new_thing/__init__.py").is_file()
    assert not (dest / "package.json").exists()


def test_init_reports_a_collision_without_a_traceback(tmp_path: Path) -> None:
    _ = (tmp_path / "batch.toml").write_text("")
    args = [
        "init", str(tmp_path), "--name", "my-tool", "--slug", ANSWERS.slug,
        "--author-name", "A", "--author-email", "a@example.com",
        "--token-item", "t", "--seed-image", "s", "--python", "3.14",
        "--no-typescript",
    ]  # fmt: skip

    result = CliRunner().invoke(cli, args)

    assert result.exit_code == 1
    assert "refusing to overwrite" in result.output
    assert "batch.toml" in result.output
