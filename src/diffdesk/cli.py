"""Command line: serve, init, validate, add, reviews, guide, mcp and setup."""

from __future__ import annotations

import argparse
import json
import logging
import os
import shlex
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .agent import GUIDE_PATH, collect_reviews, create_subject, init_root, validate_subjects
from .config import (
    DEFAULT_ROOT_NAME,
    ConfigError,
    RootNotFound,
    load_config,
    project_folder,
    resolve_root,
)
from .gitio import GitError, InvalidInput
from .index import STATUSES
from .mcp import serve_stdio
from .server import DiffdeskServer, is_loopback
from .setup_tools import SETUP_TOOLS, run_setup

log = logging.getLogger(__name__)


def cmd_validate(root: Path) -> int:
    """Check every subject file of a review root and print the problems.

    Returns
    -------
    int
        0 if no problem was found, else 1. Warnings do not change it.
    """
    result = validate_subjects(load_config(root))
    problems, warnings = result["problems"], result["warnings"]
    for line in problems:
        print(f"problem: {line}")
    for line in warnings:
        print(f"warning: {line}")
    print(f"{result['files']} subject files, {len(problems)} problems, {len(warnings)} warnings")
    return 1 if problems else 0


def cmd_init(root: Path) -> int:
    """Create a review root with ``agent.init_root`` and print what was created.

    Returns
    -------
    int
        Always 0.
    """
    created = init_root(root)
    for path in created:
        print(f"created {path}")
    if not created:
        print(f"nothing to create in {root.resolve()}")
    return 0


def cmd_add(root: Path, args: argparse.Namespace) -> int:
    """Write one subject file for a git commit and print where it went.

    Returns
    -------
    int
        Always 0. Errors raise.
    """
    why = args.why
    if args.why_file == "-":
        # Bytes, then UTF-8: text stdin uses the locale encoding on Windows.
        why = sys.stdin.buffer.read().decode("utf-8")
    elif args.why_file is not None:
        why = Path(args.why_file).read_text(encoding="utf-8")
    path, subject = create_subject(
        load_config(root),
        repo=Path(args.repo),
        subject_id=args.id,
        title=args.title,
        commit=args.commit,
        base=args.base,
        head=args.head,
        package=args.package,
        summary=args.summary,
        why=why,
        priority=args.priority,
        recommended=args.recommended,
        tags=args.tags,
        branch=args.branch,
        answers=args.answers,
        force=args.force,
    )
    if args.json:
        print(json.dumps(subject, indent=2))
    else:
        print(
            f"wrote {path} (changed paths: {len(subject['files'])}, "
            f"{subject['base'][:12]}..{subject['head'][:12]})"
        )
    return 0


def cmd_reviews(root: Path, args: argparse.Namespace) -> int:
    """Print the review state of the subjects as JSON or as a short table.

    Returns
    -------
    int
        Always 0. Errors raise.
    """
    items = collect_reviews(
        load_config(root),
        statuses=args.statuses,
        package=args.package,
        subject_id=args.id,
        waiting=args.waiting,
    )
    if args.format == "json":
        print(json.dumps(items, indent=2))
        return 0
    rows = [("STATUS", "AGENT", "SUBJECT", "EDITS", "AT", "TITLE")]
    rows += [
        (
            item["status"],
            item["agent_state"] or "-",
            f"{item['package']}/{item['id']}",
            str(len(item["edits"])),
            str(item["at"] or "-"),
            item["title"],
        )
        for item in items
    ]
    widths = [max(len(row[col]) for row in rows) for col in range(5)]
    for row in rows:
        cells = [cell.ljust(w) for cell, w in zip(row[:5], widths, strict=True)]
        print("  ".join([*cells, row[5]]))
    print(f"{len(items)} subjects")
    return 0


def find_program(name: str, windows: bool = os.name == "nt") -> str:
    """Find the program of the agent command, never in the current folder.

    ``shutil.which`` is not used, because on Windows it can look in the
    current folder first: always in Python 3.11, and in Python 3.12 to 3.15
    unless ``NoDefaultCurrentDirectoryInExePath`` is set.

    Parameters
    ----------
    name : str
        A program name, looked up in the absolute folders of ``PATH`` only,
        or an absolute path.
    windows : bool, optional
        Also try the extensions in ``PATHEXT``, as Windows does. Default:
        `True` on Windows.

    Returns
    -------
    str
        The absolute path of the program.

    Raises
    ------
    ValueError
        If `name` is a relative path with a folder part, or no program is found.
    """
    if os.path.isabs(name):
        candidates = [name]
    elif os.sep in name or "/" in name or (os.altsep and os.altsep in name):
        raise ValueError(
            f"Give the agent program as a name on PATH or as an absolute path, not {name!r}"
        )
    else:
        folders = os.environ.get("PATH", os.defpath).split(os.pathsep)
        # An empty or relative entry of PATH means a folder below the current one.
        candidates = [os.path.join(folder, name) for folder in folders if os.path.isabs(folder)]
    suffixes = [""]
    if windows:
        pathext = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
        known = any(name.upper().endswith(e.upper()) for e in pathext)
        suffixes = ([""] if known else []) + pathext
    for candidate in candidates:
        for suffix in suffixes:
            path = candidate + suffix
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return os.path.abspath(path)
    raise ValueError(f"Agent command not found: {name}")


def split_agent_command(text: str) -> list[str]:
    """Split the agent command into a program and its arguments.

    The text is split with the rules of a POSIX shell (``shlex.split``), and
    the program is found with `find_program`.

    Parameters
    ----------
    text : str
        The value of ``--agent-command`` or ``DIFFDESK_AGENT_COMMAND``.

    Returns
    -------
    list of str
        The absolute path of the program, then the arguments.

    Raises
    ------
    ValueError
        If the text has an open quote, holds no program, or the program is
        not found.
    """
    try:
        argv = shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"Cannot split the agent command {text!r}: {exc}") from None
    if not argv:
        raise ValueError("The agent command is empty")
    return [find_program(argv[0]), *argv[1:]]


def cmd_serve(
    root: Path, host: str, port: int, open_browser: bool, agent_command: list[str] | None
) -> int:
    """Run the HTTP server until interrupted."""
    config = load_config(root)
    try:
        httpd = DiffdeskServer(config, host, port, agent_command)
    except OSError as exc:
        print(f"diffdesk: cannot listen on {host}:{port}: {exc}", file=sys.stderr)
        return 1
    bound = httpd.server_address[1]
    shown = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    url = f"http://{f'[{shown}]' if ':' in shown else shown}:{bound}/"
    if httpd.token is not None:
        # The page reads the token from the fragment, which the browser never sends.
        url += f"#token={httpd.token}"
    print(f"diffdesk {__version__} on {url} (root: {config.root})", flush=True)
    if agent_command:
        print(f"Run agent: {shlex.join(agent_command)}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one subcommand.

    Returns
    -------
    int
        Exit code.
    """
    parser = argparse.ArgumentParser(prog="diffdesk", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"diffdesk {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every request")
    sub = parser.add_subparsers(dest="command", required=True)
    found = (
        "$DIFFDESK_ROOT, else the nearest folder from the current folder up to the top "
        "of its git work tree that holds diffdesk.toml or review/diffdesk.toml"
    )
    root_help = f"review root (default: {found})"
    root_arg = argparse.ArgumentParser(add_help=False)
    root_arg.add_argument("root", nargs="?", help=root_help)
    serve = sub.add_parser(
        "serve", parents=[root_arg], help="serve the review desk on a local port"
    )
    serve.add_argument("--host", default="127.0.0.1", help="address to bind (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8765, help="port (default: 8765; 0: any)")
    serve.add_argument("--open", action="store_true", help="open the page in the browser")
    serve.add_argument(
        "--agent-command",
        metavar="COMMAND",
        help=(
            "turn on Run agent: the command that starts a coding agent in the repository "
            "of a subject, with the prompt on standard input (default: "
            "$DIFFDESK_AGENT_COMMAND; none: Run agent is off)"
        ),
    )
    init = sub.add_parser("init", help="create a review root")
    init.add_argument(
        "root", nargs="?", help=f"review root (default: {found}, else PROJECT/review)"
    )
    sub.add_parser("validate", parents=[root_arg], help="check every subject file")

    add = sub.add_parser("add", parents=[root_arg], help="write a subject file for a git commit")
    add.add_argument("--repo", default=".", help="folder inside the git work tree (default: .)")
    add.add_argument("--commit", help="commit to review against its first parent (default: HEAD)")
    add.add_argument("--base", help="old side of the diff; use with --head")
    add.add_argument("--head", help="new side of the diff; use with --base")
    add.add_argument("--id", required=True, help="subject ID, unique inside its package")
    add.add_argument("--title", required=True, help="one-line title")
    add.add_argument("--package", help="package name (default: name of the work tree folder)")
    add.add_argument("--summary", help="one sentence: what is wrong and what the change does")
    why = add.add_mutually_exclusive_group()
    why.add_argument("--why", help="reasons for the change, in Markdown")
    why.add_argument(
        "--why-file", metavar="PATH", help="read the reasons from PATH ('-': standard input)"
    )
    add.add_argument("--priority", help="for example P1, P2 or P3")
    add.add_argument("--recommended", help="suggested verdict, for example accept")
    add.add_argument("--tag", action="append", dest="tags", help="free label (repeatable)")
    add.add_argument("--branch", help="branch name for the tree (default: the checked-out one)")
    add.add_argument(
        "--answers",
        action="append",
        metavar="PACKAGE/ID",
        help=(
            "older subject whose review this commit answers: PACKAGE/ID, or ID in the same "
            "package (repeatable)"
        ),
    )
    add.add_argument("--force", action="store_true", help="replace an existing subject file")
    add.add_argument("--json", action="store_true", help="print the written subject as JSON")

    reviews = sub.add_parser("reviews", parents=[root_arg], help="print verdicts and edits")
    reviews.add_argument(
        "--status",
        action="append",
        dest="statuses",
        choices=STATUSES,
        help="keep only subjects with this status (repeatable)",
    )
    reviews.add_argument(
        "--waiting",
        action="store_true",
        help="keep only subjects that wait for the agent (agent state waiting or sent)",
    )
    reviews.add_argument("--package", help="keep only subjects of this package")
    reviews.add_argument("--id", help="keep only subjects with this ID")
    reviews.add_argument(
        "--format", choices=("json", "text"), default="json", help="output (default: json)"
    )

    sub.add_parser("guide", help="print the guide for coding agents")
    mcp = sub.add_parser("mcp", help="run an MCP server on standard input and output")
    mcp.add_argument(
        "--root",
        help=(
            "review root of every tool call (default: $DIFFDESK_ROOT, else the root "
            "found from the project_dir argument of each call)"
        ),
    )
    setup = sub.add_parser(
        "setup", help="connect AI tools to diffdesk in the current project folder"
    )
    setup.add_argument(
        "--project",
        metavar="DIR",
        help="project folder (default: top folder of the git work tree, else the current folder)",
    )
    setup.add_argument(
        "tools", nargs="+", choices=list(SETUP_TOOLS), metavar="TOOL", help=", ".join(SETUP_TOOLS)
    )
    setup.add_argument(
        "--command",
        dest="server_command",
        metavar="COMMAND",
        help=(
            "server command to write: diffdesk, uvx or an absolute path (default: diffdesk "
            "if it is on PATH outside this environment, else uvx)"
        ),
    )
    setup.add_argument(
        "--dry-run", action="store_true", help="print what would change and write nothing"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.command == "guide":
        sys.stdout.write(GUIDE_PATH.read_text(encoding="utf-8"))
        return 0
    if args.command == "mcp":
        return serve_stdio(args.root)
    try:
        if args.command == "setup":
            project = Path(args.project) if args.project else project_folder(Path.cwd())
            return run_setup(
                args.tools, project, command=args.server_command, dry_run=args.dry_run
            )
        agent_command = None
        if args.command == "serve":
            text = args.agent_command or os.environ.get("DIFFDESK_AGENT_COMMAND")
            try:
                if text and not is_loopback(args.host):
                    raise ValueError(
                        f"Run agent needs a loopback --host (127.0.0.1, ::1 or localhost), "
                        f"not {args.host!r}"
                    )
                agent_command = split_agent_command(text) if text else None
            except ValueError as exc:
                print(f"diffdesk: {exc}", file=sys.stderr)
                return 2
        root = resolve_root(args.root, Path.cwd(), create=args.command == "init")
        if args.command == "serve":
            return cmd_serve(root, args.host, args.port, args.open, agent_command)
        if args.command == "init":
            return cmd_init(root)
        if args.command == "add":
            return cmd_add(root, args)
        if args.command == "reviews":
            return cmd_reviews(root, args)
        return cmd_validate(root)
    except ConfigError as exc:
        print(f"diffdesk: {exc}", file=sys.stderr)
        return 2
    except RootNotFound as exc:
        hint = f"Run 'diffdesk init' to create {exc.project / DEFAULT_ROOT_NAME}."
        print(f"diffdesk: {exc}. {hint}", file=sys.stderr)
        return 1
    except (InvalidInput, GitError, OSError, ValueError) as exc:
        print(f"diffdesk: {exc}", file=sys.stderr)
        return 1
