"""``diffdesk setup``: connect AI tools to diffdesk in one project folder.

For each tool, setup adds a ``diffdesk`` entry to the MCP configuration file
that the tool reads in the project, and copies the Agent Skills file into the
skills folder that the tool reads. It also creates the review root if the
project has none. It writes only inside the project folder.
"""

from __future__ import annotations

import json
import shutil
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import gitio
from .agent import init_root, skill_path
from .config import CONFIG_NAME, resolve_root
from .index import write_atomic

SERVER_NAME = "diffdesk"
OPENCODE_SCHEMA = "https://opencode.ai/config.json"


def _plain(command: str, args: list[str]) -> dict[str, Any]:
    return {"command": command, "args": args}


def _stdio(command: str, args: list[str]) -> dict[str, Any]:
    return {"type": "stdio", "command": command, "args": args}


def _opencode(command: str, args: list[str]) -> dict[str, Any]:
    return {"type": "local", "command": [command, *args], "enabled": True}


@dataclass(frozen=True)
class Tool:
    """Where one AI tool reads its MCP servers and skills in a project.

    Attributes
    ----------
    config : str
        MCP configuration file, relative to the project folder. A ``.toml``
        file is TOML, any other file is JSON.
    keys : tuple of str
        Keys from the top of the file to the table of MCP servers.
    skills : str
        Skills folder, relative to the project folder.
    entry : callable
        Makes the server entry from the command and its arguments.
    step : str
        What the user still must do after setup, or "" if no step is known.
    old_keys : tuple of str
        Keys of an older file shape. A ``diffdesk`` entry there also counts
        as an existing entry. Empty: no older shape.
    new_file : dict
        Top-level fields of a new file, before the servers.
    """

    config: str
    keys: tuple[str, ...]
    skills: str
    entry: Callable[[str, list[str]], dict[str, Any]]
    step: str = ""
    old_keys: tuple[str, ...] = ()
    new_file: dict[str, Any] = field(default_factory=dict)


SETUP_TOOLS: dict[str, Tool] = {
    "claude-code": Tool(
        ".mcp.json",
        ("mcpServers",),
        ".claude/skills",
        _plain,
        step=(
            'Claude Code shows the project server diffdesk as "Pending approval" until '
            "you approve it: start claude in this folder and approve it."
        ),
    ),
    "codex": Tool(
        ".codex/config.toml",
        ("mcp_servers",),
        ".agents/skills",
        _plain,
        step=(
            "Codex loads .codex/config.toml only in a trusted project: mark this "
            "project as trusted in Codex."
        ),
    ),
    "gemini": Tool(
        ".gemini/settings.json",
        ("mcpServers",),
        ".agents/skills",
        _plain,
        step=(
            "Gemini CLI loads .gemini/settings.json only in a trusted folder: trust "
            "this folder in Gemini CLI."
        ),
    ),
    "cursor": Tool(
        ".cursor/mcp.json",
        ("mcpServers",),
        ".agents/skills",
        _stdio,
        step="for the Cursor CLI, run: agent mcp enable diffdesk",
    ),
    "opencode": Tool(
        "opencode.json",
        ("mcp", "servers"),
        ".agents/skills",
        _opencode,
        old_keys=("mcp",),
        new_file={"$schema": OPENCODE_SCHEMA},
    ),
    "vscode": Tool(".vscode/mcp.json", ("servers",), ".github/skills", _stdio),
    "devin": Tool(".devin/mcp_config.json", ("mcpServers",), ".agents/skills", _plain),
    "grok": Tool(".grok/config.toml", ("mcp_servers",), ".agents/skills", _plain),
}


class CannotMerge(ValueError):
    """An existing configuration file that setup cannot change safely."""


def _table(data: Any, keys: tuple[str, ...]) -> dict[str, Any] | None:
    """Return ``data[keys[0]][keys[1]]...`` if every level is an object, else `None`."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data if isinstance(data, dict) else None


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _merge_json(tool: Tool, text: str | None, entry: dict[str, Any]) -> str | None:
    """Return the new JSON text with the entry, or `None` if an entry exists.

    Raises
    ------
    CannotMerge
        If `text` is not a JSON object, or a level of ``tool.keys`` is not
        an object.
    """
    if text is None:
        data: dict[str, Any] = dict(tool.new_file)
        newline = "\n"
    else:
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CannotMerge(f"it is not plain JSON ({exc})") from None
        if not isinstance(data, dict):
            raise CannotMerge("it is not a JSON object")
        for keys in (tool.keys, tool.old_keys):
            servers = _table(data, keys) if keys else None
            if servers is not None and SERVER_NAME in servers:
                return None
        newline = _newline(text)
    servers = data
    for key in tool.keys:
        servers = servers.setdefault(key, {})
        if not isinstance(servers, dict):
            raise CannotMerge(f"its value at {key!r} is not a JSON object")
    servers[SERVER_NAME] = entry
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").replace("\n", newline)


def _toml_table(tool: Tool, entry: dict[str, Any]) -> str:
    # A JSON string or list of strings is also a valid TOML value.
    lines = [f"[{'.'.join((*tool.keys, SERVER_NAME))}]"]
    lines += [f"{key} = {json.dumps(value)}" for key, value in entry.items()]
    return "\n".join(lines) + "\n"


def _merge_toml(tool: Tool, text: str | None, entry: dict[str, Any]) -> str | None:
    """Return the TOML text with the entry table appended, or `None` if an entry exists.

    Raises
    ------
    CannotMerge
        If `text` is not valid TOML, or the appended table does not give
        the entry (for example because the servers are an inline table).
    """
    table = _toml_table(tool, entry)
    if text is None:
        return table
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise CannotMerge(f"it is not valid TOML ({exc})") from None
    servers = _table(data, tool.keys)
    if servers is not None and SERVER_NAME in servers:
        return None
    newline = _newline(text)
    if text and not text.endswith("\n"):
        text += newline
    if text.strip():
        text += newline
    new = text + table.replace("\n", newline)
    try:
        merged = tomllib.loads(new)
    except tomllib.TOMLDecodeError:
        merged = {}
    if _table(merged, (*tool.keys, SERVER_NAME)) != entry:
        raise CannotMerge(f"a [{'.'.join(tool.keys)}.{SERVER_NAME}] table cannot be added to it")
    return new


def _manual_snippet(tool: Tool, entry: dict[str, Any]) -> str:
    if tool.config.endswith(".toml"):
        return _toml_table(tool, entry)
    nested: dict[str, Any] = {SERVER_NAME: entry}
    for key in reversed(tool.keys):
        nested = {key: nested}
    return json.dumps(nested, indent=2, ensure_ascii=False) + "\n"


def _shown(path: Path, project: Path) -> str:
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else str(path)


def project_folder(arg: str | None, cwd: Path) -> Path:
    """Return the project folder of ``diffdesk setup``.

    Parameters
    ----------
    arg : str or None
        The folder given with ``--project``, if any.
    cwd : Path
        The current folder.

    Returns
    -------
    Path
        `arg` if it is given, else the top folder of the git work tree that
        holds `cwd`, else `cwd`.
    """
    if arg:
        return Path(arg)
    top = gitio.toplevel(str(cwd))
    return Path(top) if top else cwd


def run_setup(tools: list[str], project: Path, *, dry_run: bool = False) -> int:
    """Connect AI tools to diffdesk in a project folder and print what changed.

    For each tool, setup adds a ``diffdesk`` MCP server entry to the
    project configuration file of the tool and copies ``SKILL.md`` to
    ``<skills folder>/diffdesk/SKILL.md``. A file that exists keeps all its
    other content and its key order. An existing ``diffdesk`` entry or skill
    file is left alone, so a second run changes nothing. A file that does not
    parse is not written; setup prints the text to add by hand. If the review
    root that ``config.resolve_root`` selects has no ``diffdesk.toml`` and is
    inside the project folder, setup creates it with ``agent.init_root``.

    Parameters
    ----------
    tools : list of str
        Names from `SETUP_TOOLS`.
    project : Path
        The project folder (see `project_folder`). Every file goes below it,
        and so does the review root if setup creates it.
    dry_run : bool, optional
        Print what would change and write nothing. Default: `False`.

    Returns
    -------
    int
        0, or 1 if a file must be changed by hand.

    Raises
    ------
    NotADirectoryError
        If `project` is not a folder.
    OSError
        If a file cannot be read or written.
    """
    project = project.resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    print(f"project: {project}")
    if shutil.which("diffdesk"):
        command, args = "diffdesk", ["mcp"]
    else:
        command, args = "uvx", ["diffdesk", "mcp"]
    code = 0
    skills_done: set[Path] = set()
    names = list(dict.fromkeys(tools))
    for name in names:
        tool = SETUP_TOOLS[name]
        path = project / tool.config
        shown = _shown(path, project)
        entry = tool.entry(command, args)
        merge = _merge_toml if tool.config.endswith(".toml") else _merge_json
        try:
            text = path.read_bytes().decode("utf-8") if path.exists() else None
            new = merge(tool, text, entry)
        except (UnicodeDecodeError, CannotMerge) as exc:
            reason = "it is not UTF-8 text" if isinstance(exc, UnicodeDecodeError) else exc
            print(f"not changed {shown}: {reason}. Add this by hand:")
            for line in _manual_snippet(tool, entry).splitlines():
                print(f"    {line}")
            code = 1
        else:
            if new is None:
                print(f"left alone {shown} (it already has a {SERVER_NAME} entry)")
            else:
                done, planned = (
                    ("created", "would create") if text is None else ("updated", "would update")
                )
                print(f"{planned if dry_run else done} {shown}")
                if not dry_run:
                    write_atomic(path, new.encode("utf-8"))

        skill = project / tool.skills / SERVER_NAME / "SKILL.md"
        if skill in skills_done:
            continue
        skills_done.add(skill)
        if skill.exists():
            print(f"left alone {_shown(skill, project)} (it exists)")
        else:
            print(f"{'would create' if dry_run else 'created'} {_shown(skill, project)}")
            if not dry_run:
                write_atomic(skill, skill_path().read_bytes())

    root = resolve_root(None, project, create=True).resolve()
    if (root / CONFIG_NAME).is_file():
        print(f"left alone {_shown(root, project)} (review root)")
    elif not root.is_relative_to(project):
        print(f"not created {root} (review root outside the project folder)")
    elif dry_run:
        print(f"would create {_shown(root, project)} (review root, as diffdesk init does)")
    else:
        for path in init_root(root):
            print(f"created {_shown(path, project)}")

    for name in names:
        print(f"{name}: {SETUP_TOOLS[name].step or 'no other step known.'}")
    print("Then tell your agent: use diffdesk")
    return code
