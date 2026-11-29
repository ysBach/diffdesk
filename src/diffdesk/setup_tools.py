"""``diffdesk setup``: connect AI tools to diffdesk in one project folder.

For each tool, setup adds a ``diffdesk`` entry to the MCP configuration file
that the tool reads in the project, and copies the Agent Skills file into the
skills folder that the tool reads. It also creates the review root if the
project has none. It writes only inside the project folder.

Setup works in two phases. First it computes and checks every change for all
tools. Only if every change is valid does it write the files.
"""

from __future__ import annotations

import codecs
import json
import os
import shutil
import sys
import sysconfig
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agent import init_root, skill_path
from .config import CONFIG_NAME, check_safe_folder, is_root, resolve_root, toml_string
from .gitio import InvalidInput
from .index import write_atomic

SERVER_NAME = "diffdesk"
OPENCODE_SCHEMA = "https://opencode.ai/config.json"


def _plain(command: str, args: list[str]) -> dict[str, Any]:
    return {"command": command, "args": args}


def _stdio(command: str, args: list[str]) -> dict[str, Any]:
    return {"type": "stdio", "command": command, "args": args}


def _vscode(command: str, args: list[str]) -> dict[str, Any]:
    return {"type": "stdio", "command": command, "args": args, "tools": ["*"]}


def _opencode(command: str, args: list[str]) -> dict[str, Any]:
    return {"type": "local", "command": [command, *args]}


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
    "vscode": Tool(".mcp.json", ("mcpServers",), ".github/skills", _vscode),
    "devin": Tool(".devin/mcp_config.json", ("mcpServers",), ".agents/skills", _plain),
    "grok": Tool(".grok/config.toml", ("mcp_servers",), ".agents/skills", _plain),
}


class CannotMerge(ValueError):
    """An existing configuration file that setup cannot change safely."""


def _on_path_outside_environment() -> bool:
    """Whether a ``diffdesk`` command is on PATH outside the running environment.

    ``uvx`` and ``uv run`` put the scripts folder of a temporary environment
    on PATH, so a command found there disappears later. The folders are
    compared without resolving symbolic links, so a ``uv tool`` or ``pipx``
    link in a folder such as ``~/.local/bin`` counts.
    """
    own = {
        os.path.normcase(os.path.abspath(folder))
        for folder in (Path(sys.executable).parent, sysconfig.get_path("scripts"))
    }
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or os.path.normcase(os.path.abspath(folder)) in own:
            continue
        if shutil.which(SERVER_NAME, path=folder):
            return True
    return False


def mcp_command(choice: str | None = None) -> tuple[str, list[str]]:
    """Return the command and the arguments that start the diffdesk MCP server.

    Parameters
    ----------
    choice : str or None, optional
        ``"diffdesk"``, ``"uvx"`` or the absolute path of a ``diffdesk``
        command. `None` picks ``"diffdesk"`` if such a command is on PATH
        outside the running environment, else ``"uvx"``.

    Returns
    -------
    command : str
        The command.
    args : list of str
        Its arguments.

    Raises
    ------
    InvalidInput
        If `choice` is none of the values above.
    """
    if choice is None:
        choice = SERVER_NAME if _on_path_outside_environment() else "uvx"
    if choice == "uvx":
        return "uvx", [SERVER_NAME, "mcp"]
    if choice == SERVER_NAME or Path(choice).is_absolute():
        return choice, ["mcp"]
    raise InvalidInput(f"The command must be diffdesk, uvx or an absolute path: {choice}")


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


def _toml_value(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return toml_string(value)


def _toml_table(tool: Tool, entry: dict[str, Any]) -> str:
    lines = [f"[{'.'.join((*tool.keys, SERVER_NAME))}]"]
    lines += [f"{key} = {_toml_value(value)}" for key, value in entry.items()]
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


def _merge_file(tool: Tool, raw: bytes | None, entry: dict[str, Any]) -> bytes | None:
    """Return the new bytes of a configuration file, or `None` if it has an entry.

    A UTF-8 byte order mark is accepted and kept.

    Raises
    ------
    CannotMerge
        If the file is not UTF-8 text, cannot be merged, or the result is
        not valid Unicode (for example a lone surrogate escape in JSON).
    """
    bom = b""
    text = None
    if raw is not None:
        if raw.startswith(codecs.BOM_UTF8):
            bom = codecs.BOM_UTF8
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise CannotMerge("it is not UTF-8 text") from None
    merge = _merge_toml if tool.config.endswith(".toml") else _merge_json
    new = merge(tool, text, entry)
    if new is None:
        return None
    try:
        return bom + new.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CannotMerge(f"it holds text that is not valid Unicode ({exc.reason})") from None


def _manual_snippet(tool: Tool, entry: dict[str, Any]) -> str:
    if tool.config.endswith(".toml"):
        return _toml_table(tool, entry)
    nested: dict[str, Any] = {SERVER_NAME: entry}
    for key in reversed(tool.keys):
        nested = {key: nested}
    return json.dumps(nested, indent=2, ensure_ascii=False) + "\n"


def _link_between(project: Path, target: Path) -> Path | None:
    """Return the first symbolic link or junction from below `project` down to `target`."""
    isjunction = getattr(os.path, "isjunction", None)
    current = project
    for part in target.relative_to(project).parts:
        current = current / part
        if current.is_symlink() or (isjunction is not None and isjunction(current)):
            return current
    return None


def _shown(path: Path, project: Path) -> str:
    return path.relative_to(project).as_posix() if path.is_relative_to(project) else str(path)


@dataclass
class _Action:
    """One planned change: its dry-run line, its line after the work, and the work."""

    planned: str
    done: str
    run: Callable[[], list[str]] | None = None


def _write(path: Path, data: bytes) -> Callable[[], list[str]]:
    def run() -> list[str]:
        write_atomic(path, data)
        return []

    return run


def run_setup(
    tools: list[str], project: Path, *, command: str | None = None, dry_run: bool = False
) -> int:
    """Connect AI tools to diffdesk in a project folder and print what changed.

    For each tool, setup adds a ``diffdesk`` MCP server entry to the
    project configuration file of the tool and copies ``SKILL.md`` to
    ``<skills folder>/diffdesk/SKILL.md``. A file that exists keeps all its
    other content, its key order, its line endings and its byte order mark.
    An existing ``diffdesk`` entry or skill file is left alone, so a second
    run changes nothing. If the review root that ``config.resolve_root``
    selects has no ``diffdesk.toml`` and is inside the project folder, setup
    creates it with ``agent.init_root``.

    Setup first computes every change. If a file cannot be changed safely (it
    does not parse, or a symbolic link leads to it), setup prints the text to
    add by hand and writes nothing at all.

    Parameters
    ----------
    tools : list of str
        Names from `SETUP_TOOLS`.
    project : Path
        The project folder. Every file goes below it, and so does the review
        root if setup creates it.
    command : str or None, optional
        Server command, see `mcp_command`. Default: `None`.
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
    UnsafeFolder
        If `project` is the home folder or a filesystem root.
    InvalidInput
        If `command` is not valid.
    OSError
        If a file cannot be read or written.
    """
    project = project.resolve()
    if not project.is_dir():
        raise NotADirectoryError(f"Project folder not found: {project}")
    check_safe_folder(project)
    server, args = mcp_command(command)
    print(f"project: {project}")

    actions: list[_Action] = []
    problems: list[str] = []
    # New content of each file that an earlier tool of this run changes.
    planned: dict[Path, bytes] = {}
    skills_done: set[Path] = set()
    names = list(dict.fromkeys(tools))
    for name in names:
        tool = SETUP_TOOLS[name]
        entry = tool.entry(server, args)
        path = project / tool.config
        shown = _shown(path, project)
        link = _link_between(project, path)
        try:
            if link is not None:
                raise CannotMerge(f"{_shown(link, project)} is a symbolic link")
            if path in planned:
                raw: bytes | None = planned[path]
            else:
                raw = path.read_bytes() if path.exists() else None
            new = _merge_file(tool, raw, entry)
        except CannotMerge as exc:
            problems.append(f"not changed {shown}: {exc}. Add this by hand:")
            problems += [f"    {line}" for line in _manual_snippet(tool, entry).splitlines()]
        else:
            if new is None:
                line = f"left alone {shown} (it already has a {SERVER_NAME} entry)"
                actions.append(_Action(line, line))
            else:
                verb, done = ("create", "created") if raw is None else ("update", "updated")
                actions.append(
                    _Action(f"would {verb} {shown}", f"{done} {shown}", _write(path, new))
                )
                planned[path] = new

        skill = project / tool.skills / SERVER_NAME / "SKILL.md"
        if skill in skills_done:
            continue
        skills_done.add(skill)
        shown = _shown(skill, project)
        link = _link_between(project, skill)
        if link is not None:
            problems.append(
                f"not changed {shown}: {_shown(link, project)} is a symbolic link. "
                f"Copy {skill_path()} there by hand."
            )
        elif skill.exists():
            line = f"left alone {shown} (it exists)"
            actions.append(_Action(line, line))
        else:
            data = skill_path().read_bytes()
            actions.append(
                _Action(f"would create {shown}", f"created {shown}", _write(skill, data))
            )

    root = Path(os.path.abspath(resolve_root(None, project, create=True)))
    shown = "the project folder" if root == project else _shown(root, project)
    if (root / CONFIG_NAME).is_file():
        line = f"left alone {shown} (review root)"
        actions.append(_Action(line, line))
    elif not root.is_relative_to(project):
        line = f"not created {root} (review root outside the project folder)"
        actions.append(_Action(line, line))
    elif (link := _link_between(project, root)) is not None:
        problems.append(f"not created {shown}: {_shown(link, project)} is a symbolic link.")
    else:
        if is_root(root):
            plan = f"would add {CONFIG_NAME} to {shown} (review root without {CONFIG_NAME})"
        else:
            plan = f"would create {shown} (review root, as diffdesk init does)"
        actions.append(
            _Action(
                plan,
                "",
                lambda: [f"created {_shown(path, project)}" for path in init_root(root)],
            )
        )

    if problems or dry_run:
        for action in actions:
            print(action.planned)
        for line in problems:
            print(line)
        if problems:
            print("Nothing was written. Fix the problems above, then run setup again.")
            return 1
    else:
        for action in actions:
            if action.done:
                print(action.done)
            for line in action.run() if action.run else []:
                print(line)
    for name in names:
        print(f"{name}: {SETUP_TOOLS[name].step or 'no other step known.'}")
    print("Then tell your agent: use diffdesk")
    return 0
