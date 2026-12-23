"""`batch init` and `batch adopt`: write repo files from this package's templates.

Templates name variables as `%%NAME%%`, in their paths and their contents. A
line that is exactly `%%#FLAG%%` (or `%%^FLAG%%`) opens a section kept only
while the flag is on (or off), and `%%/FLAG%%` closes it. A flag spelled
`exists:PATH` is on when PATH is among the files being written or already
exists in the destination, so a step that runs a file is named only where
that file is. A path component
starting `dot-` becomes a dotfile and a trailing `.tmpl` is dropped: shipped
under their real names, the templates would be read as live config by git,
Claude and this workspace's own linters.
"""

from __future__ import annotations

import re
import stat
import subprocess
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath
from typing import Final

import click
from click.decorators import FC

from batch.config import SLUG
from ghgql.repo import repo, repo_root

_TEMPLATES: Final = files("batch") / "templates"
_BATCH_LAYER: Final = "batch"
_PYTHON_LAYER: Final = "python"
_TYPESCRIPT_LAYER: Final = "typescript"

_TOKEN: Final = re.compile(r"%%([A-Z_]+)%%")
_EXISTS: Final = "exists:"
_SECTION: Final = re.compile(r"%%([#^/])([A-Z_]+|exists:[\w./-]+)%%")
_NAME: Final = re.compile(r"[a-z][a-z0-9-]*")
_PYTHON_VERSION: Final = re.compile(r"3\.\d+")
_UNQUOTABLE: Final = re.compile(r'["\\\n]')

DEFAULT_SEED_IMAGE: Final = "~/.cache/vibe/prebaked_figaro.raw"
DEFAULT_PYTHON: Final = "3.14"


class ScaffoldError(RuntimeError):
    pass


@dataclass(frozen=True)
class Identity:
    """What `batch.toml` and the agent scripts need: every repo has these."""

    slug: str
    author_name: str
    author_email: str
    github_token_item: str
    seed_image: str

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not SLUG.fullmatch(self.slug):
            problems.append(f"slug {self.slug!r} must look like owner/repo")
        for label, value in (
            ("author name", self.author_name),
            ("author email", self.author_email),
            ("token item", self.github_token_item),
            ("seed image", self.seed_image),
        ):
            if not value:
                problems.append(f"{label} is empty")
            elif _UNQUOTABLE.search(value):
                problems.append(
                    f"{label} {value!r} may not hold quotes, backslashes or newlines"
                )
        return problems

    def variables(self) -> dict[str, str]:
        return {
            "SLUG": self.slug,
            "AUTHOR_NAME": self.author_name,
            "AUTHOR_EMAIL": self.author_email,
            "TOKEN_ITEM": self.github_token_item,
            "SEED_IMAGE": self.seed_image,
        }


@dataclass(frozen=True)
class Project:
    """What only a new repo needs: its package skeleton."""

    name: str
    python_version: str
    typescript: bool

    @property
    def module(self) -> str:
        return self.name.replace("-", "_")

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not _NAME.fullmatch(self.name):
            problems.append(
                f"name {self.name!r} must be lowercase letters, digits and "
                + "hyphens, starting with a letter"
            )
        if not _PYTHON_VERSION.fullmatch(self.python_version):
            problems.append(
                f"python version {self.python_version!r} must look like 3.14"
            )
        return problems

    def variables(self) -> dict[str, str]:
        return {
            "NAME": self.name,
            "MODULE": self.module,
            "PYTHON_VERSION": self.python_version,
            "PY_TAG": "py" + self.python_version.replace(".", ""),
        }

    def flags(self) -> dict[str, bool]:
        return {"TYPESCRIPT": self.typescript}


@dataclass(frozen=True)
class Adopted:
    written: list[Path]
    skipped: list[Path]


@dataclass(frozen=True)
class Rendered:
    files: dict[PurePosixPath, str]
    absent: frozenset[str]
    """The `exists:` paths found nowhere, whose sections were left out."""


def render(
    identity: Identity, project: Project | None = None, *, dest: Path | None = None
) -> Rendered:
    """The batch layer alone without a `project`; with one, a whole new repo.

    `dest` is where `exists:` paths are looked for besides the files being
    written. Raises `ScaffoldError` naming every invalid answer at once.
    """
    problems = identity.problems() + (project.problems() if project else [])
    if problems:
        raise ScaffoldError("\n".join(problems))
    layers = [_BATCH_LAYER]
    variables = identity.variables()
    flags: dict[str, bool] = {}
    if project is not None:
        layers.append(_PYTHON_LAYER)
        if project.typescript:
            layers.append(_TYPESCRIPT_LAYER)
        variables |= project.variables()
        flags = project.flags()
    sources = [
        (_target(relative, variables), source.read_text())
        for layer in layers
        for relative, source in _walk(_TEMPLATES / layer, PurePosixPath())
    ]
    targets = {str(target) for target, _ in sources}
    named = {
        marker.group(2).removeprefix(_EXISTS)
        for _, text in sources
        for marker in _SECTION.finditer(text)
        if marker.group(2).startswith(_EXISTS)
    }
    present = {
        path: path in targets or (dest is not None and (dest / path).exists())
        for path in named
    }
    flags |= {_EXISTS + path: found for path, found in present.items()}
    return Rendered(
        files={
            target: _fill(_sections(text, flags), variables) for target, text in sources
        },
        absent=frozenset(path for path, found in present.items() if not found),
    )


def write(dest: Path, rendered: Mapping[PurePosixPath, str]) -> list[Path]:
    """Writes nothing at all if any target already exists."""
    existing = sorted(str(rel) for rel in rendered if (dest / rel).exists())
    if existing:
        raise ScaffoldError(
            f"refusing to overwrite existing files in {dest}: {', '.join(existing)}"
        )
    return [_write_file(dest / rel, text) for rel, text in sorted(rendered.items())]


def write_missing(dest: Path, rendered: Mapping[PurePosixPath, str]) -> Adopted:
    written: list[Path] = []
    skipped: list[Path] = []
    for relative, text in sorted(rendered.items()):
        path = dest / relative
        if path.exists():
            skipped.append(path)
        else:
            written.append(_write_file(path, text))
    return Adopted(written=written, skipped=skipped)


def _write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if text.startswith("#!"):
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _walk(
    node: Traversable, prefix: PurePosixPath
) -> Iterator[tuple[PurePosixPath, Traversable]]:
    for child in sorted(node.iterdir(), key=lambda entry: entry.name):
        path = prefix / child.name
        if child.is_dir():
            yield from _walk(child, path)
        else:
            yield path, child


def _target(relative: PurePosixPath, variables: Mapping[str, str]) -> PurePosixPath:
    parts: list[str] = []
    for part in relative.parts:
        part = _fill(part, variables).removesuffix(".tmpl")
        if part.startswith("dot-"):
            part = "." + part.removeprefix("dot-")
        parts.append(part)
    return PurePosixPath(*parts)


def _sections(text: str, flags: Mapping[str, bool]) -> str:
    kept: list[str] = []
    open_sections: list[tuple[str, bool]] = []
    for line in text.splitlines(keepends=True):
        marker = _SECTION.fullmatch(line.rstrip("\n"))
        if marker is None:
            if all(keep for _, keep in open_sections):
                kept.append(line)
            continue
        kind, flag = marker.groups()
        if flag not in flags:
            raise ScaffoldError(f"template names unknown flag {flag}")
        if kind != "/":
            open_sections.append((flag, flags[flag] == (kind == "#")))
        elif not open_sections or open_sections.pop()[0] != flag:
            raise ScaffoldError(f"template closes {flag}, which is not open")
    if open_sections:
        raise ScaffoldError(f"template leaves {open_sections[-1][0]} open")
    return "".join(kept)


def _fill(text: str, variables: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise ScaffoldError(f"template names unknown variable {name}")
        return variables[name]

    return _TOKEN.sub(replace, text)


def _git_config(key: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", "config", "--get", key],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    return result.stdout.strip()


def _ask(value: str | None, prompt: str, default: str | None = None) -> str:
    if value is not None:
        return value
    return str(click.prompt(prompt, default=default or None))


def _identity_options(f: FC) -> FC:
    for option in reversed(
        (
            click.option("--slug", help="GitHub owner/repo."),
            click.option("--author-name", help="Commit author for agent VMs."),
            click.option("--author-email", help="Commit email for agent VMs."),
            click.option(
                "--token-item", help="Keychain item holding the agents' GitHub token."
            ),
            click.option("--seed-image", help="VM seed image."),
        )
    ):
        f = option(f)
    return f


def _ask_identity(
    cwd: Path,
    *,
    slug: str | None,
    author_name: str | None,
    author_email: str | None,
    token_item: str | None,
    seed_image: str | None,
    slug_default: str | None = None,
) -> Identity:
    slug = _ask(slug, "GitHub slug (owner/repo)", slug_default)
    owner = slug.partition("/")[0]
    return Identity(
        slug=slug,
        author_name=_ask(author_name, "Author name", _git_config("user.name", cwd)),
        author_email=_ask(author_email, "Author email", _git_config("user.email", cwd)),
        github_token_item=_ask(
            token_item, "Keychain item for the GitHub token", f"vibe-gh-token-{owner}"
        ),
        seed_image=_ask(seed_image, "VM seed image", DEFAULT_SEED_IMAGE),
    )


def _origin_slug(root: Path) -> str | None:
    try:
        owner, name = repo(root)
    except RuntimeError:
        return None
    return f"{owner}/{name}"


@click.command()
@click.argument(
    "dest",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path(),
)
@click.option("--name", help="Project and package name. Default: DEST's name.")
@_identity_options
@click.option("--python", "python_version", help="Python version, e.g. 3.14.")
@click.option(
    "--typescript/--no-typescript",
    default=None,
    help="Add a tsc-checked JavaScript layer.",
)
def init(
    dest: Path,
    name: str | None,
    slug: str | None,
    author_name: str | None,
    author_email: str | None,
    token_item: str | None,
    seed_image: str | None,
    python_version: str | None,
    typescript: bool | None,
) -> None:
    """Write a new batch-ready repository into DEST.

    Asks for anything not given as an option. Writes files only: it runs no
    git, uv or GitHub commands, and refuses to overwrite an existing file. For
    a repository that already exists, use `adopt`.
    """
    identity = _ask_identity(
        Path.cwd(),
        slug=slug,
        author_name=author_name,
        author_email=author_email,
        token_item=token_item,
        seed_image=seed_image,
    )
    project = Project(
        name=_ask(name, "Project name", dest.resolve().name),
        python_version=_ask(python_version, "Python version", DEFAULT_PYTHON),
        typescript=(
            typescript
            if typescript is not None
            else click.confirm("Add the TypeScript layer?", default=False)
        ),
    )
    try:
        written = write(dest, render(identity, project).files)
    except ScaffoldError as exc:
        raise click.ClickException(
            f"{exc}\nTo add batch to an existing repository, use `adopt`."
        ) from exc
    click.echo(
        f"Wrote {len(written)} files to {dest}; its CLAUDE.md lists the commands."
    )


@click.command()
@click.argument(
    "dest",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=False,
)
@_identity_options
def adopt(
    dest: Path | None,
    slug: str | None,
    author_name: str | None,
    author_email: str | None,
    token_item: str | None,
    seed_image: str | None,
) -> None:
    """Add batch's files to the existing repository containing DEST.

    DEST defaults to the working directory. Writes `batch.toml`, the agent
    scripts it names and their guidance; never the project's own files. A file
    that already exists is skipped, never merged into, so it is safe to rerun.
    """
    try:
        root = repo_root(dest)
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc
    identity = _ask_identity(
        root,
        slug=slug,
        author_name=author_name,
        author_email=author_email,
        token_item=token_item,
        seed_image=seed_image,
        slug_default=_origin_slug(root),
    )
    try:
        rendered = render(identity, dest=root)
        adopted = write_missing(root, rendered.files)
    except ScaffoldError as exc:
        raise click.ClickException(str(exc)) from exc
    for path in adopted.written:
        click.echo(f"wrote    {path.relative_to(root)}")
    for path in adopted.skipped:
        click.echo(f"skipped  {path.relative_to(root)} (already exists)")
    for path in sorted(rendered.absent):
        click.echo(
            f"omitted  the agent-prompt steps that need {path}: this repo has none"
        )
