"""MCP server on standard input and output (``diffdesk mcp``).

The server supports both eras of the Model Context Protocol:

- Revision 2026-07-28: every request carries its protocol version in
  ``params._meta`` and is answered without session state. ``server/discover``
  lists the supported versions.
- Revisions 2025-11-25 and 2025-06-18: the client opens with ``initialize``,
  and the negotiated version holds for the life of the process.

The server offers tools and prompts. It declares both capabilities in the
``server/discover`` result of 2026-07-28 and in the ``initialize`` result of
the older revisions.

Each message is one line of UTF-8 JSON. Standard output carries protocol
messages only; logs go to standard error. The server exits at end of input.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .agent import (
    GUIDE_PATH,
    collect_reviews,
    create_subject,
    init_root,
    schema_errors,
    validate_subjects,
)
from .config import DEFAULT_ROOT_NAME, RootNotFound, is_root, load_config, resolve_root
from .gitio import GitError, InvalidInput
from .index import STATUSES

log = logging.getLogger(__name__)

MODERN_VERSIONS = ("2026-07-28",)
# Newest first: an ``initialize`` that asks for another version gets the first.
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18")

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER = "io.modelcontextprotocol/serverInfo"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
UNSUPPORTED_VERSION = -32022

SERVER_INFO = {"name": "diffdesk", "version": __version__}
CAPABILITIES = {"tools": {}, "prompts": {}}
# Caching hints of 2026-07-28 for ``server/discover``, ``tools/list`` and
# ``prompts/list``. The answers change only when diffdesk is upgraded, and any
# positive time-to-live would be an arbitrary number, so the server makes no
# freshness claim.
CACHE_HINTS = {"ttlMs": 0, "cacheScope": "public"}

INSTRUCTIONS = (
    "diffdesk is a review desk for commits: you write one subject per commit, "
    "a person reviews it, and you read the verdicts back. Always pass project_dir, "
    "the absolute path of your project folder, to every tool: diffdesk finds the "
    "review root from there. If there is no review root, call init_review first; it "
    "creates the folder review in the top folder of the git work tree that holds "
    "project_dir, else in project_dir. Call get_agent_guide once before "
    "your first add_subject call. After each commit, call add_subject. "
    "Later, call list_reviews with waiting true: it lists the subjects that wait for "
    "you, each with its verdict, comment, line_comments (comments on single lines) and "
    "edits. For each one, do what the comment, the line_comments and the edits ask, "
    "make a new commit and call add_subject for it with a new id and answers set to "
    "PACKAGE/ID of the old subject, so that the old subject no longer waits. Name the old "
    "subject id in why."
)

_TEXT = {"type": "string", "minLength": 1}
_PROJECT_DIR = {
    **_TEXT,
    "description": (
        "Absolute path of your project folder. Always give it. diffdesk checks this "
        "folder and each parent folder up to the top folder of its git work tree: a "
        "folder with diffdesk.toml is the review root, else its review subfolder if that "
        "holds diffdesk.toml. The server option --root and the variable DIFFDESK_ROOT "
        "come first. Default: the folder in which the server started."
    ),
}
_NO_ARGUMENTS = {
    "type": "object",
    "properties": {"project_dir": _PROJECT_DIR},
    "additionalProperties": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "init_review",
        "title": "Create the review root",
        "description": (
            "Create the review root, as 'diffdesk init' does: diffdesk.toml, the "
            "subjects folder, the edits folder and a .gitignore that makes git ignore "
            "the cache folder. If no review root is found from "
            "project_dir, the new root is the folder review in the top folder of the git "
            "work tree that holds project_dir, else in project_dir; never in the home "
            "folder or a filesystem root. If the root is "
            "inside a git repository that has a commit, and the root has no subject yet, "
            "it also writes one example subject for the first commit. Existing files are "
            "kept, so it is safe to call again. Returns root and created (the paths that "
            "this call made). Always give project_dir."
        ),
        "inputSchema": _NO_ARGUMENTS,
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "add_subject",
        "title": "Add a review subject",
        "description": (
            "Write a review subject for one git commit or a commit range, so that a "
            "person can review the change in diffdesk. Make the commit first. diffdesk "
            "reads the full commit IDs, the work tree path and the changed files from "
            "git, checks the subject against the schema and writes "
            "<review root>/subjects/<package>/<id>.json. Returns the file path and the "
            "subject. By default the diff is HEAD^..HEAD. An existing subject is not "
            "replaced unless force is true. Always give project_dir."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": _PROJECT_DIR,
                "repo": {
                    **_TEXT,
                    "description": (
                        "Absolute path of a folder inside the git work tree that holds the commit."
                    ),
                },
                "id": {
                    **_TEXT,
                    "description": (
                        "Subject ID, unique inside its package. Letters, digits, '.', "
                        "'_' and '-'; starts with a letter or digit; no '..'. "
                        "Example: FIX-12."
                    ),
                },
                "title": {**_TEXT, "description": "One-line title of the change."},
                "commit": {
                    **_TEXT,
                    "description": (
                        "Commit to review against its first parent. Default: HEAD. "
                        "Do not give it together with base and head."
                    ),
                },
                "base": {**_TEXT, "description": "Old side of a commit range. Give head too."},
                "head": {**_TEXT, "description": "New side of a commit range. Give base too."},
                "package": {
                    **_TEXT,
                    "description": (
                        "Package name, same rules as id. Default: the name of the work "
                        "tree folder."
                    ),
                },
                "summary": {
                    **_TEXT,
                    "description": "One sentence: what is wrong and what the change does.",
                },
                "why": {
                    **_TEXT,
                    "description": (
                        "Reasons for the change, in Markdown, with the headings that "
                        "get_agent_guide gives: Problem, Evidence, Fix logic, Test, "
                        "Tradeoffs."
                    ),
                },
                "priority": {**_TEXT, "description": "For example P1, P2 or P3."},
                "recommended": {
                    **_TEXT,
                    "description": "Suggested verdict: accept, reject or user-decision.",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Free labels.",
                },
                "branch": {
                    **_TEXT,
                    "description": "Branch name for the review tree. Default: none.",
                },
                "answers": {
                    "type": "array",
                    "items": _TEXT,
                    "description": (
                        "The older subjects whose review this commit answers, as "
                        'PACKAGE/ID, for example ["mypkg/FIX-1"]. A bare ID names a subject '
                        "in the package of the new subject. Give it for every commit that "
                        "acts on a review, so that the old subject no longer waits for you."
                    ),
                },
                "force": {
                    "type": "boolean",
                    "description": (
                        "Replace an existing subject with the same package and ID, for "
                        "example after a rebase or an amend. Default: false."
                    ),
                },
            },
            "required": ["repo", "id", "title"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
    },
    {
        "name": "list_reviews",
        "title": "List reviews and edits",
        "description": (
            "Read the review state of the subjects, in the order of the review tree. "
            "Each item has id, package, title, status (pending, accepted, rejected or "
            "change), agent_state (waiting, sent, answered or null), the last verdict, "
            "comment and time, history_count, sent_at, answered_by, repo, base, head, "
            "edits: [{path, edit_file}], and line_comments: [{path, side, line, line_text, "
            "commit, text, at}]. An edit file holds the full new content of "
            "one file as the person changed it, not a patch: compare it with that file "
            "at the subject's head commit. A line comment is about one line of path on "
            "side base or head, at that commit. If the lines moved, find the line by "
            "line_text. To find the work to do, give waiting true: it keeps the subjects "
            "whose agent_state is waiting or sent. For each one, do what the comment, the "
            "line comments and the edits ask, make a new commit and call add_subject "
            "for it with a new id and answers set to PACKAGE/ID of the old subject. Name "
            "the old subject id "
            "in why. Always give project_dir."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": _PROJECT_DIR,
                "statuses": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(STATUSES)},
                    "description": "Keep only subjects with one of these statuses. Default: all.",
                },
                "waiting": {
                    "type": "boolean",
                    "description": (
                        "true: keep only subjects that wait for you (agent_state waiting "
                        "or sent). Default: false."
                    ),
                },
                "package": {**_TEXT, "description": "Keep only subjects of this package."},
                "id": {**_TEXT, "description": "Keep only subjects with this ID."},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_agent_guide",
        "title": "Get the agent guide",
        "description": (
            "Return the diffdesk guide for coding agents, in Markdown: the steps, how to "
            "write 'why', the fields of each review and the subject fields. Read it once "
            "before the first add_subject call. The guide shows shell commands; these "
            "tools do the same work: 'diffdesk init' is init_review, 'diffdesk add' is "
            "add_subject, 'diffdesk reviews' is list_reviews and 'diffdesk validate' is "
            "validate_subjects. This tool ignores project_dir."
        ),
        "inputSchema": _NO_ARGUMENTS,
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "validate_subjects",
        "title": "Validate all subjects",
        "description": (
            "Check every subject file of the review root against the subject schema, "
            "and check that no two files hold the same package and ID. Returns root, "
            "files (the number of subject files), problems and warnings. Each problem "
            "starts with the file path relative to the root. Problems do not make "
            "this call fail. Always give project_dir."
        ),
        "inputSchema": _NO_ARGUMENTS,
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]
TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}
MODERN_METHODS = ("server/discover", "tools/list", "tools/call", "prompts/list", "prompts/get")


def _require_root(root: Path) -> None:
    """Raise if `root`, given with ``--root`` or ``DIFFDESK_ROOT``, is not a review root yet.

    Raises
    ------
    FileNotFoundError
        If `root` is not a review root (see ``config.is_root``). The message
        tells the agent to call ``init_review``.
    """
    if not is_root(root):
        raise FileNotFoundError(
            f"No review root at {root}. Call init_review to create it, then call this tool again."
        )


def _init_review(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    created = init_root(root)
    return {"root": str(root), "created": [str(path) for path in created]}


def _add_subject(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    _require_root(root)
    path, subject = create_subject(
        load_config(root),
        repo=args["repo"],
        subject_id=args["id"],
        title=args["title"],
        commit=args.get("commit"),
        base=args.get("base"),
        head=args.get("head"),
        package=args.get("package"),
        summary=args.get("summary"),
        why=args.get("why"),
        priority=args.get("priority"),
        recommended=args.get("recommended"),
        tags=args.get("tags"),
        branch=args.get("branch"),
        answers=args.get("answers"),
        force=args.get("force", False),
    )
    return {"path": str(path), "subject": subject}


def _list_reviews(root: Path, args: dict[str, Any]) -> list[dict[str, Any]]:
    _require_root(root)
    return collect_reviews(
        load_config(root),
        statuses=args.get("statuses"),
        package=args.get("package"),
        subject_id=args.get("id"),
        waiting=args.get("waiting", False),
    )


def _validate_subjects(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    config = load_config(root)
    return {"root": str(config.root), **validate_subjects(config)}


# Tools that create the review root if no root is found.
CREATES_ROOT = frozenset({"init_review"})
# Tools that do not use a review root, and ignore project_dir.
NO_ROOT = frozenset({"get_agent_guide"})
HANDLERS: dict[str, Callable[[Any, dict[str, Any]], Any]] = {
    "init_review": _init_review,
    "add_subject": _add_subject,
    "list_reviews": _list_reviews,
    "get_agent_guide": lambda root, args: GUIDE_PATH.read_text(encoding="utf-8"),
    "validate_subjects": _validate_subjects,
}


class ProtocolError(Exception):
    """A request that gets a JSON-RPC error response instead of a result."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": error}


PROMPTS: list[dict[str, Any]] = [
    {
        "name": "add-subjects",
        "title": "Send commits for review",
        "description": "Write diffdesk subjects for my recent commits, so that I can review them.",
        "arguments": [
            {
                "name": "count",
                "description": "Number of recent commits, for example 3. Default: 1.",
                "required": False,
            },
            {
                "name": "revisions",
                "description": (
                    "One commit (for example a1b2c3d) or a commit range (for example "
                    "main..HEAD), in place of count."
                ),
                "required": False,
            },
        ],
    },
    {
        "name": "apply-reviews",
        "title": "Apply the review results",
        "description": (
            "Read the reviews that wait for the agent, do what each asks, commit, and "
            "write a new subject that answers the old ID."
        ),
    },
]
PROMPTS_BY_NAME = {prompt["name"]: prompt for prompt in PROMPTS}

ADD_SUBJECTS_TEXT = """\
Commits to send for review: {scope}. Write one diffdesk subject for each of \
these commits, oldest first. Give project_dir, the absolute path of this \
project, in every diffdesk tool call.

1. If you have not read the diffdesk guide yet, call get_agent_guide.
2. For each commit, call add_subject with commit set to the commit ID, a new id, \
a title, a summary and a why. In why, use the headings of the guide: Problem, \
Evidence, Fix logic, Test, Tradeoffs.
3. If add_subject says that there is no review root, call init_review, then try again.
4. Call validate_subjects and fix each problem that it reports.
"""

APPLY_REVIEWS_TEXT = """\
Apply the diffdesk review results. Give project_dir, the absolute path of this \
project, in every diffdesk tool call.

1. Call list_reviews with waiting true. If the list is empty, tell me that there \
is nothing to do, and stop.
2. For each subject in the list, read comment, line_comments and edits. A line \
comment is about one line of path on side base or head, at that commit. If the \
lines moved, find the line by line_text. An edit file holds the full new content \
of one file, not a patch: compare it with that file at the subject's head commit.
3. Do what the comment, the line comments and the edits ask, and make a new commit.
4. Call add_subject for the new commit with a new id and answers set to PACKAGE/ID \
of the old subject (its package and id). Name the old subject id in why.
5. Call validate_subjects and fix each problem that it reports.
"""


def _add_subjects_text(args: dict[str, str]) -> str:
    # Some clients send an empty string for an argument that the user left out.
    count = args.get("count", "").strip()
    revisions = args.get("revisions", "").strip()
    if count and revisions:
        raise ProtocolError(INVALID_PARAMS, "Give 'count' or 'revisions', not both")
    if count:
        if not count.isdecimal() or int(count) < 1:
            raise ProtocolError(INVALID_PARAMS, "Argument 'count' must be a number, 1 or more")
        scope = "my last commit" if int(count) == 1 else f"my last {int(count)} commits"
    elif ".." in revisions:
        scope = f"the commits in the range {revisions}"
    elif revisions:
        scope = f"the commit {revisions}"
    else:
        scope = "my last commit"
    return ADD_SUBJECTS_TEXT.format(scope=scope)


PROMPT_TEXT: dict[str, Callable[[dict[str, str]], str]] = {
    "add-subjects": _add_subjects_text,
    "apply-reviews": lambda args: APPLY_REVIEWS_TEXT,
}


def _get_prompt(params: dict[str, Any]) -> dict[str, Any]:
    """Return the result of ``prompts/get``: one user message with the prompt text.

    Raises
    ------
    ProtocolError
        If the name is unknown, or an argument is unknown, not a string or
        not valid.
    """
    name = params.get("name")
    args = params.get("arguments", {})
    if (
        not isinstance(name, str)
        or not isinstance(args, dict)
        or not all(isinstance(value, str) for value in args.values())
    ):
        raise ProtocolError(
            INVALID_PARAMS,
            "prompts/get needs 'name' (a string) and 'arguments' (an object of strings)",
        )
    prompt = PROMPTS_BY_NAME.get(name)
    if prompt is None:
        raise ProtocolError(INVALID_PARAMS, f"Unknown prompt: {name}")
    unknown = sorted(set(args) - {arg["name"] for arg in prompt.get("arguments", [])})
    if unknown:
        raise ProtocolError(
            INVALID_PARAMS, f"Unknown argument of prompt {name}: {', '.join(unknown)}"
        )
    text = PROMPT_TEXT[name](args)
    return {
        "description": prompt["description"],
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


class McpServer:
    """Answer MCP messages.

    Each tool call finds its review root with ``config.resolve_root``, from
    the ``project_dir`` argument of the call, and reads ``diffdesk.toml``
    again, so a bad file makes that call fail, not the server.

    Parameters
    ----------
    root_arg : str or None
        The review root given with ``--root``, if any.

    Attributes
    ----------
    legacy_version : str or None
        Version negotiated by ``initialize``, or `None` before it.
    """

    def __init__(self, root_arg: str | None) -> None:
        self.root_arg = root_arg
        self.legacy_version: str | None = None

    def handle(self, message: Any) -> dict[str, Any] | None:
        """Return the response to one decoded message.

        Parameters
        ----------
        message : Any
            One decoded JSON value from the client.

        Returns
        -------
        dict or None
            The response, or `None` for a notification or a response from
            the client, which get no reply.
        """
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, "A message must be one JSON-RPC object")
        msg_id = message.get("id")
        has_id = "id" in message
        if "method" not in message and ("result" in message or "error" in message):
            log.debug("ignored a response from the client (id %r)", msg_id)
            return None
        method = message.get("method")
        if not has_id and isinstance(method, str):
            log.debug("notification %s", method)
            return None
        valid_id = isinstance(msg_id, str | int) and not isinstance(msg_id, bool)
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str) or not valid_id:
            return _error(
                msg_id if valid_id else None,
                INVALID_REQUEST,
                "Invalid request: needs jsonrpc '2.0', a string method and a string or integer id",
            )
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _error(msg_id, INVALID_PARAMS, "params must be an object")
        log.debug("request %s (id %r)", method, msg_id)
        try:
            result = self.dispatch(method, params)
        except ProtocolError as exc:
            return _error(msg_id, exc.code, exc.message, exc.data)
        except Exception:
            log.exception("request %s failed", method)
            return _error(
                msg_id, INTERNAL_ERROR, f"Internal error in {method}; see the server log"
            )
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Return the result of one request.

        A request whose ``_meta`` holds a protocol version follows revision
        2026-07-28. Other requests follow the version negotiated by
        ``initialize``.

        Raises
        ------
        ProtocolError
            If the request gets a JSON-RPC error.
        """
        meta = params.get("_meta")
        if isinstance(meta, dict) and META_VERSION in meta:
            return self._modern(method, params, meta)
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if self.legacy_version is None:
            if method in MODERN_METHODS:
                raise ProtocolError(
                    INVALID_PARAMS,
                    f"Missing _meta field '{META_VERSION}'. Send 'initialize' first "
                    f"(protocol {' or '.join(LEGACY_VERSIONS)}), or give the request _meta "
                    f"of protocol {' or '.join(MODERN_VERSIONS)}.",
                )
            raise ProtocolError(METHOD_NOT_FOUND, f"Method not found: {method}")
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            return self._call(params)
        if method == "prompts/list":
            return {"prompts": PROMPTS}
        if method == "prompts/get":
            return _get_prompt(params)
        raise ProtocolError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            raise ProtocolError(INVALID_PARAMS, "initialize needs 'protocolVersion' (a string)")
        # 2025-11-25 lifecycle: answer with the requested version if supported,
        # else with another supported version, which SHOULD be the latest.
        self.legacy_version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
        log.info("initialize: client asked for %s, using %s", requested, self.legacy_version)
        return {
            "protocolVersion": self.legacy_version,
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        }

    def _modern(self, method: str, params: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
        version = meta.get(META_VERSION)
        if not isinstance(version, str) or not isinstance(meta.get(META_CAPABILITIES), dict):
            raise ProtocolError(
                INVALID_PARAMS,
                f"_meta needs '{META_VERSION}' (a string) and '{META_CAPABILITIES}' (an object)",
            )
        if version not in MODERN_VERSIONS:
            raise ProtocolError(
                UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                {"supported": list(MODERN_VERSIONS), "requested": version},
            )
        if method == "server/discover":
            result = {
                "supportedVersions": list(MODERN_VERSIONS),
                "capabilities": CAPABILITIES,
                "instructions": INSTRUCTIONS,
                **CACHE_HINTS,
            }
        elif method == "tools/list":
            result = {"tools": TOOLS, **CACHE_HINTS}
        elif method == "tools/call":
            result = self._call(params)
        elif method == "prompts/list":
            result = {"prompts": PROMPTS, **CACHE_HINTS}
        elif method == "prompts/get":
            result = _get_prompt(params)
        else:
            raise ProtocolError(METHOD_NOT_FOUND, f"Method not found: {method}")
        return {"resultType": "complete", **result, "_meta": {META_SERVER: SERVER_INFO}}

    def _call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ProtocolError(
                INVALID_PARAMS, "tools/call needs 'name' (a string) and 'arguments' (an object)"
            )
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            raise ProtocolError(INVALID_PARAMS, f"Unknown tool: {name}")
        schema = tool["inputSchema"]
        errors = schema_errors(args, schema, schema, "arguments")
        if errors:
            return _tool_result("; ".join(errors), is_error=True)
        try:
            root = None if name in NO_ROOT else self._root(name, args)
            value = HANDLERS[name](root, args)
        except RootNotFound as exc:
            log.info("tool %s failed: %s", name, exc)
            hint = (
                f"Call init_review with the same project_dir to create "
                f"{exc.project / DEFAULT_ROOT_NAME}, then call this tool again."
            )
            return _tool_result(f"{exc}. {hint}", is_error=True)
        except (InvalidInput, GitError, OSError, ValueError) as exc:
            log.info("tool %s failed: %s", name, exc)
            return _tool_result(str(exc), is_error=True)
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return _tool_result(text, is_error=False)

    def _root(self, name: str, args: dict[str, Any]) -> Path:
        """Return the absolute review root of one tool call.

        Raises
        ------
        InvalidInput
            If ``project_dir`` is not the absolute path of a folder.
        """
        project_dir = args.get("project_dir")
        if project_dir is None:
            start = Path.cwd()
        else:
            start = Path(project_dir)
            if not start.is_absolute() or not start.is_dir():
                raise InvalidInput(
                    f"project_dir must be the absolute path of a folder: {project_dir}"
                )
        return resolve_root(self.root_arg, start, create=name in CREATES_ROOT).resolve()


def _tool_result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def serve_stdio(root_arg: str | None) -> int:
    """Answer MCP messages on standard input until it ends.

    Parameters
    ----------
    root_arg : str or None
        The review root given with ``--root``, if any.

    Returns
    -------
    int
        Exit code 0.
    """
    server = McpServer(root_arg)
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    log.info("diffdesk %s MCP server on stdio (--root: %s)", __version__, root_arg)
    for line in iter(stdin.readline, b""):
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except (ValueError, RecursionError) as exc:
            reply = _error(None, PARSE_ERROR, f"Parse error: {exc}")
        else:
            reply = server.handle(message)
        if reply is not None:
            # ASCII JSON without indentation has no line breaks inside.
            stdout.write(json.dumps(reply).encode("ascii") + b"\n")
            stdout.flush()
    log.info("end of input; MCP server stops")
    return 0
