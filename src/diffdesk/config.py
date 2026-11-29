"""Review root configuration read from ``diffdesk.toml``."""

from __future__ import annotations

import json
import logging
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from . import gitio

log = logging.getLogger(__name__)

CONFIG_NAME = "diffdesk.toml"
# Name of the review root that ``diffdesk init`` creates in the project folder,
# and that the root search looks for. The name is an arbitrary choice.
DEFAULT_ROOT_NAME = "review"
DEFAULT_PATHS = {
    "subjects": "subjects",
    "reviews": "reviews.json",
    "line_comments": "line-comments.json",
    "sent": "sent.json",
    "edits": "edits",
    "cache": ".diffdesk-cache",
}
# Keys of DEFAULT_PATHS that name a file, and keys that name a folder.
FILE_PATH_KEYS = ("reviews", "line_comments", "sent")
FOLDER_PATH_KEYS = ("subjects", "edits", "cache")
DEFAULT_UI: dict[str, Any] = {"theme": "system", "editor": "codemirror"}


class ConfigError(ValueError):
    """``diffdesk.toml`` holds a value that diffdesk cannot use."""


@dataclass(frozen=True)
class Config:
    """Settings of one review root.

    Attributes
    ----------
    root : Path
        Absolute path of the review root.
    title : str
        Title shown in the browser. Default: the name of the root folder.
    subjects, reviews, line_comments, sent, edits, cache : Path
        Absolute paths inside `root`.
    packages : dict
        Package name to the list of package names it depends on.
    ui : dict
        Default values for the settings panel of the browser.
    """

    root: Path
    title: str
    subjects: Path
    reviews: Path
    line_comments: Path
    sent: Path
    edits: Path
    cache: Path
    packages: dict[str, list[str]]
    ui: dict[str, Any]


class RootNotFound(FileNotFoundError):
    """No review root was found, and the command does not create one.

    Attributes
    ----------
    start : Path
        The folder where the search started.
    project : Path
        The project folder: the top folder of the git work tree that holds
        `start`, else `start`.
    """

    def __init__(self, start: Path, project: Path) -> None:
        where = (
            str(start) if start == project else f"{start} or its parent folders up to {project}"
        )
        super().__init__(
            f"No review root found: no {CONFIG_NAME} and no {DEFAULT_ROOT_NAME}/{CONFIG_NAME} "
            f"in {where}"
        )
        self.start = start
        self.project = project


class UnsafeFolder(ValueError):
    """A folder in which diffdesk does not create a review root or run setup."""


def toml_string(text: str) -> str:
    """Return `text` as a TOML basic string.

    JSON escapes are also TOML escapes. Characters outside ASCII stay as
    they are, because TOML does not accept the surrogate pairs that JSON
    uses for characters outside the Basic Multilingual Plane. DEL must be
    escaped in TOML but not in JSON.
    """
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def project_folder(start: Path) -> Path:
    """Return the top folder of the git work tree that holds `start`, else `start`.

    Both are absolute.
    """
    start = start.resolve()
    top = gitio.toplevel(str(start))
    return Path(top).resolve() if top else start


def check_safe_folder(folder: Path) -> None:
    """Raise if `folder` is the home folder or a filesystem root.

    Raises
    ------
    UnsafeFolder
        If `folder` is the home folder of the user or a filesystem root.
    """
    folder = folder.resolve()
    try:
        home = Path.home().resolve()
    except RuntimeError:
        home = None
    if folder.parent == folder or folder == home:
        raise UnsafeFolder(
            f"{folder} is the home folder or a filesystem root. diffdesk does not "
            "create a review root or run setup there; use a project folder."
        )


def _is_legacy_root(folder: Path) -> bool:
    """Whether `folder` is a review root of diffdesk 0.1.1, made without ``diffdesk.toml``.

    Such a folder holds ``reviews.json``, or a file
    ``subjects/<package>/<id>.json`` that is a JSON object with ``id`` and
    ``title``.
    """
    if (folder / DEFAULT_PATHS["reviews"]).is_file():
        return True
    try:
        packages = [p for p in (folder / DEFAULT_PATHS["subjects"]).iterdir() if p.is_dir()]
        for package in packages:
            for path in package.glob("*.json"):
                try:
                    data = json.loads(path.read_bytes())
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and "id" in data and "title" in data:
                    return True
    except OSError:
        return False
    return False


def is_root(folder: Path) -> bool:
    """Whether `folder` is a review root: it holds ``diffdesk.toml``, or it is a 0.1.1 root."""
    return (folder / CONFIG_NAME).is_file() or _is_legacy_root(folder)


def resolve_root(arg: str | Path | None, start: Path, *, create: bool = False) -> Path:
    """Return the review root of a command or a tool call.

    The rule, in this order:

    1. `arg`, else the environment variable ``DIFFDESK_ROOT`` if it is set
       and not empty.
    2. A search from `start` upward to the project folder (see
       `project_folder`), both included. For each folder ``D``, ``D`` is the
       root if ``D/diffdesk.toml`` exists, else ``D/review`` is the root if
       ``D/review/diffdesk.toml`` exists. The nearest match wins. Outside a
       git work tree, only `start` is checked.
    3. `start`, else the project folder, if it is a root of diffdesk 0.1.1
       (see `is_root`). A warning suggests ``diffdesk init``.
    4. If `create` is `True`: ``<project folder>/review``. Else
       `RootNotFound` is raised.

    The folder name ``review`` is an arbitrary choice.

    Parameters
    ----------
    arg : str, Path or None
        The review root given on the command line, if any.
    start : Path
        The folder where the search starts: the current folder for a
        command, the ``project_dir`` of an MCP tool call.
    create : bool, optional
        `True` for a command that creates the root (``diffdesk init``,
        ``init_review``, ``diffdesk setup``). Default: `False`.

    Returns
    -------
    Path
        The review root. It is `arg` or ``DIFFDESK_ROOT`` as given, else an
        absolute path.

    Raises
    ------
    RootNotFound
        If no root is found and `create` is `False`.
    UnsafeFolder
        If `create` is `True` and the root to create, or the project folder
        that would hold it, is the home folder or a filesystem root.
    """
    explicit = arg or os.environ.get("DIFFDESK_ROOT")
    if explicit:
        if create:
            check_safe_folder(Path(explicit))
        return Path(explicit)
    start = start.resolve()
    project = project_folder(start)
    folders = [start]
    if start != project and start.is_relative_to(project):
        folders += [folder for folder in start.parents if folder.is_relative_to(project)]
    for folder in folders:
        if (folder / CONFIG_NAME).is_file():
            return folder
        if (folder / DEFAULT_ROOT_NAME / CONFIG_NAME).is_file():
            return folder / DEFAULT_ROOT_NAME
    for folder in dict.fromkeys((start, project)):
        if _is_legacy_root(folder):
            if create:
                check_safe_folder(folder)
            else:
                log.warning(
                    "%s is a review root of diffdesk 0.1.1 without %s; run 'diffdesk init %s' "
                    "to add one",
                    folder,
                    CONFIG_NAME,
                    folder,
                )
            return folder
    if not create:
        raise RootNotFound(start, project)
    check_safe_folder(project)
    return project / DEFAULT_ROOT_NAME


def _rel_path(key: str, value: Any) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[paths] {key} must be a non-empty string: {value!r}")
    pure = PurePosixPath(value)
    if pure.is_absolute() or value.startswith("~") or "\\" in value or ".." in pure.parts:
        raise ConfigError(f"[paths] {key} must be relative to the root, without '..': {value!r}")
    return pure


def _check_path_overlap(rel: dict[str, PurePosixPath]) -> None:
    """Raise if two ``[paths]`` keys name the same path, or a path is inside a folder key.

    Names are compared without case, because many file systems ignore case.

    Raises
    ------
    ConfigError
        If two keys name the same file or folder, or a file key or another
        folder key is inside a folder key.
    """
    parts = {key: tuple(p.casefold() for p in value.parts) for key, value in rel.items()}
    keys = list(rel)
    for i, a in enumerate(keys):
        for b in keys[i + 1 :]:
            if parts[a] == parts[b]:
                raise ConfigError(f"[paths] {a} and {b} name the same path: {rel[a].as_posix()!r}")
    for folder in FOLDER_PATH_KEYS:
        for key in keys:
            n = len(parts[folder])
            if key != folder and len(parts[key]) > n and parts[key][:n] == parts[folder]:
                raise ConfigError(
                    f"[paths] {key} ({rel[key].as_posix()!r}) is inside the folder of "
                    f"{folder} ({rel[folder].as_posix()!r})"
                )


def _str_list(where: str, value: Any) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where} must be a list of strings: {value!r}")
    return list(value)


def load_config(root: Path) -> Config:
    """Read ``<root>/diffdesk.toml``, or use the defaults if it is absent.

    Parameters
    ----------
    root : Path
        The review root folder.

    Returns
    -------
    Config
        The settings, with every path made absolute.

    Raises
    ------
    ConfigError
        If the file is not valid TOML, a value has the wrong type, a path
        is absolute or contains ``..``, two ``[paths]`` keys name the same
        path, or a path is inside the folder of another key.
    """
    root = root.resolve()
    data: dict[str, Any] = {}
    path = root / CONFIG_NAME
    if path.is_file():
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: {exc}") from exc

    title = data.get("title", root.name)
    if not isinstance(title, str):
        raise ConfigError(f"title must be a string: {title!r}")

    paths_table = data.get("paths", {})
    if not isinstance(paths_table, dict):
        raise ConfigError("[paths] must be a table")
    rel = {
        key: _rel_path(key, paths_table.get(key, default))
        for key, default in DEFAULT_PATHS.items()
    }
    _check_path_overlap(rel)
    paths = {key: root / value for key, value in rel.items()}

    packages_table = data.get("packages", {})
    if not isinstance(packages_table, dict):
        raise ConfigError("[packages] must be a table")
    packages: dict[str, list[str]] = {}
    for name, table in packages_table.items():
        if not isinstance(table, dict):
            raise ConfigError(f"[packages.{name}] must be a table")
        packages[name] = _str_list(f"[packages.{name}] depends_on", table.get("depends_on", []))

    ui_table = data.get("ui", {})
    if not isinstance(ui_table, dict):
        raise ConfigError("[ui] must be a table")

    return Config(
        root=root,
        title=title,
        subjects=paths["subjects"],
        reviews=paths["reviews"],
        line_comments=paths["line_comments"],
        sent=paths["sent"],
        edits=paths["edits"],
        cache=paths["cache"],
        packages=packages,
        ui={**DEFAULT_UI, **ui_table},
    )
