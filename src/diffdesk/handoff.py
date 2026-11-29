"""Hand review results to a coding agent.

The *agent state* of a subject tells whether a coding agent still has to act
on its review:

- ``waiting``: the verdict is ``change`` or ``reject``, or the subject has
  line comments and no verdict, and no subject answers it yet.
- ``sent``: waiting, and the person copied the prompt for it or ran an agent
  for it, and the verdict and the line comments have not changed since.
- ``answered``: a subject written after the last verdict and the last line
  comment lists it in ``answers``.
- `None`: nothing for the agent to do, for example an accepted subject.

All times have a resolution of one second, so an answer must be at least one
second newer than the last verdict or line comment to count.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from . import gitio
from .config import Config
from .index import Key, Snapshot, Subject, answer_key, write_atomic

AGENT_STATES = ("waiting", "sent", "answered")
# States in which the agent still has to act.
WAITING_STATES = ("waiting", "sent")
STATUS_VERDICT = {"accepted": "accept", "rejected": "reject", "change": "change"}


def parse_time(value: Any) -> float | None:
    """Return an ISO 8601 time as seconds since the epoch.

    A time without a UTC offset is read as local time.

    Returns
    -------
    float or None
        The time, or `None` if `value` is not an ISO 8601 time.
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def review_basis(
    review: dict[str, Any] | None, history_count: int, line_comments: list[dict[str, Any]]
) -> str:
    """Return a hash of what the person said about one subject.

    The hash covers the last review record, the number of review records and
    every line comment. It changes when the person gives a verdict, or adds,
    changes or deletes a line comment.
    """
    record = [review.get(k) for k in ("verdict", "comment", "at", "time")] if review else None
    comments = [[c.get("comment_id"), c.get("text"), c.get("at")] for c in line_comments]
    data = json.dumps([record, history_count, comments], ensure_ascii=False, default=str)
    return hashlib.sha1(data.encode()).hexdigest()[:16]


def read_sent(path: Path) -> dict[Key, dict[str, Any]]:
    """Return the last sent record of each subject.

    Parameters
    ----------
    path : Path
        The sent file, a JSON list of ``{id, package, at, basis}``. It need
        not exist.

    Returns
    -------
    dict
        ``(package, id)`` to its record.

    Raises
    ------
    ValueError
        If the file is not valid JSON or does not hold a list.
    """
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(data, list):
        raise ValueError(f"{path} does not hold a JSON list")
    return {
        (rec["package"], rec["id"]): rec
        for rec in data
        if isinstance(rec, dict)
        and isinstance(rec.get("package"), str)
        and isinstance(rec.get("id"), str)
    }


def write_sent(
    config: Config,
    snap: Snapshot,
    keys: list[Key],
    line_comments: dict[Key, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Record that the reviews of `keys` were copied or run for an agent now.

    Each record replaces the earlier record of its subject in the sent file.
    The caller must keep other writers of the sent file out while this runs.

    Parameters
    ----------
    config : Config
        Settings of the review root.
    snap : Snapshot
        The subjects and their review records.
    keys : list of tuple
        ``(package, id)`` of each subject that was sent.
    line_comments : dict
        Line comments per subject, from ``index.line_comments_by_subject``.

    Returns
    -------
    list of dict
        The new records: ``{id, package, at, basis}``.

    Raises
    ------
    ValueError
        If the sent file is not valid JSON or does not hold a list.
    """
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    new = [
        {
            "id": sid,
            "package": package,
            "at": now,
            "basis": review_basis(
                snap.review.get((package, sid)),
                snap.history_count.get((package, sid), 0),
                line_comments.get((package, sid), []),
            ),
        }
        for package, sid in dict.fromkeys(keys)
    ]
    records = read_sent(config.sent)
    records.update({(rec["package"], rec["id"]): rec for rec in new})
    data = json.dumps(list(records.values()), indent=2, ensure_ascii=False) + "\n"
    write_atomic(config.sent, data.encode())
    return new


def review_state(
    snap: Snapshot, keys: list[Key], line_comments: dict[Key, list[dict[str, Any]]]
) -> str:
    """Return a hash of the reviews of `keys`, in order.

    ``GET /api/prompt`` returns it, and ``POST /api/sent`` must send it back,
    so that a subject whose review changed after the copy is not marked sent.
    """
    data = [
        [
            package,
            sid,
            review_basis(
                snap.review.get((package, sid)),
                snap.history_count.get((package, sid), 0),
                line_comments.get((package, sid), []),
            ),
        ]
        for package, sid in keys
    ]
    return hashlib.sha1(json.dumps(data).encode()).hexdigest()[:16]


def work_tree(repo: Any) -> str | None:
    """Return the top folder of the git work tree that `repo` names.

    Returns
    -------
    str or None
        The path that ``git rev-parse --show-toplevel`` prints, if `repo` is
        an absolute path and that top folder is `repo` itself (the same
        folder on disk). Else `None`, for example for a relative path, a
        subfolder of a work tree, or a folder outside git.
    """
    if not isinstance(repo, str) or not os.path.isabs(repo) or not os.path.isdir(repo):
        return None
    top = gitio.toplevel(repo)
    try:
        return top if top is not None and os.path.samefile(top, repo) else None
    except OSError:
        return None


def one_line(value: Any) -> str:
    """Return `value` as text with every control character and line break made a space."""
    return "".join(
        " " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch for ch in str(value)
    )


def text_block(text: str) -> list[str]:
    """Return text written by the person as the lines of a fenced block.

    Line breaks are kept; other control characters become spaces. The fence
    has more backticks than the longest run of backticks in the text, so no
    line of the text can close the block.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        " " if ch not in "\n\t" and unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch
        for ch in text
    )
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence, *text.split("\n"), fence]


def answer_time(subject: Subject) -> float:
    """Return the time of the answer of `subject`, in whole seconds since the epoch.

    The ``answered_at`` field if it is an ISO 8601 time, else the time the
    file was last changed, rounded down to whole seconds like the times in
    review records.
    """
    when = parse_time(subject.answered_at)
    return when if when is not None else float(subject.mtime_ns // 1_000_000_000)


def answers_of(snap: Snapshot) -> dict[Key, list[tuple[float, Subject]]]:
    """Return the subjects that answer each subject, oldest answer first.

    An entry ``ID`` in ``answers`` names the subject with that ID in the
    package of the answering subject, and ``PACKAGE/ID`` names the subject
    in that package. A subject never answers itself.

    Returns
    -------
    dict
        ``(package, id)`` to ``[(answer time, answering subject), ...]``.
    """
    if "answers" in snap.memo:
        return snap.memo["answers"]
    out: dict[Key, list[tuple[float, Subject]]] = {}
    for s in snap.subjects:
        if not s.answers:
            continue
        when = answer_time(s)
        for entry in s.answers:
            key = answer_key(entry, s.package)
            if key in snap.by_key and key != s.key:
                out.setdefault(key, []).append((when, s))
    for items in out.values():
        items.sort(key=lambda item: (item[0], item[1].package, item[1].id))
    snap.memo["answers"] = out
    return out


def agent_states(
    snap: Snapshot,
    line_comments: dict[Key, list[dict[str, Any]]],
    sent: dict[Key, dict[str, Any]],
) -> dict[Key, dict[str, Any]]:
    """Return the agent state of every subject.

    Parameters
    ----------
    snap : Snapshot
        The subjects and their review records.
    line_comments : dict
        Line comments per subject, from ``index.line_comments_by_subject``.
    sent : dict
        Sent records per subject, from `read_sent`.

    Returns
    -------
    dict
        ``(package, id)`` to ``{agent_state, sent_at, answered_by}``.
        ``agent_state`` is one of `AGENT_STATES` or `None`. ``sent_at`` is the
        time of the last copy or run for an agent, or `None`. ``answered_by``
        lists the IDs of the subjects that answer it, oldest answer first.
    """
    answers = answers_of(snap)
    out: dict[Key, dict[str, Any]] = {}
    for s in snap.subjects:
        status = snap.status[s.key]
        review = snap.review.get(s.key)
        comments = line_comments.get(s.key, [])
        record = sent.get(s.key)
        answered = answers.get(s.key, [])
        state = None
        if status in ("change", "rejected") or (status == "pending" and comments):
            times = [parse_time(review.get("at", review.get("time")))] if review else []
            times += [parse_time(c.get("at")) for c in comments]
            known = [t for t in times if t is not None]
            if answered and (not known or answered[-1][0] > max(known)):
                state = "answered"
            elif record is not None and record.get("basis") == review_basis(
                review, snap.history_count.get(s.key, 0), comments
            ):
                state = "sent"
            else:
                state = "waiting"
        out[s.key] = {
            "agent_state": state,
            "sent_at": record.get("at") if record else None,
            "answered_by": [a.id for _, a in answered],
        }
    return out


def build_prompt(config: Config, items: list[dict[str, Any]]) -> str:
    """Return a self-contained prompt that asks an agent to act on reviews.

    One-line fields (title, paths, IDs, line text, commits) have their control
    characters and line breaks replaced with spaces. Text that the person
    wrote (the comment and the line comments) is in fenced blocks that the
    text cannot close.

    Parameters
    ----------
    config : Config
        Settings of the review root.
    items : list of dict
        Review items as ``agent.collect_reviews`` returns them.

    Returns
    -------
    str
        The prompt: the review root, the project folder, then for each
        subject its ID, title, commit range, verdict, comment, line comments
        and edit paths, then the steps. Empty if `items` is empty.
    """
    if not items:
        return ""
    root = one_line(config.root)
    tops = {repo: work_tree(repo) for repo in dict.fromkeys(item["repo"] for item in items)}

    def folder(repo: Any) -> str:
        if tops[repo] is not None:
            return one_line(tops[repo])
        if not repo:
            return "none given"
        return f"not found ({one_line(repo)!r} is not the top folder of a git work tree)"

    single = len(tops) == 1
    lines = [
        "Act on the review of the diffdesk subjects below. A person reviewed each subject",
        "in diffdesk, a review desk for git commits, and wrote a verdict and comments.",
        "Text in fenced blocks was written by the person.",
        "",
        f"Review root (the folder that holds the subjects and the reviews): {root}",
    ]
    if single:
        lines.append(f"Project folder (git work tree): {folder(items[0]['repo'])}")
    for item in items:
        sid, package = one_line(item["id"]), one_line(item["package"])
        lines += ["", f"## Subject {package}/{sid}: {one_line(item['title'])}", ""]
        if not single:
            lines.append(f"- Project folder (git work tree): {folder(item['repo'])}")
        if item.get("base") and item.get("head"):
            lines.append(f"- Commits: {one_line(item['base'])}..{one_line(item['head'])}")
        else:
            lines.append("- Commits: none (the subject has no diff)")
        verdict = STATUS_VERDICT.get(item["status"])
        when = f", at {one_line(item['at'])}" if item.get("at") else ""
        lines.append(f"- Verdict: {verdict}{when}" if verdict else "- Verdict: none yet")
        if item.get("comment"):
            lines += ["- Comment:", *text_block(item["comment"])]
        else:
            lines.append("- Comment: none")
        if item["line_comments"]:
            lines.append("- Line comments:")
            for c in item["line_comments"]:
                side = "old code" if c["side"] == "base" else "new code"
                lines += [
                    f"  - {one_line(c['path'])}, side {one_line(c['side'])} ({side}), "
                    f"line {one_line(c['line'])}, commit {one_line(c['commit'])}",
                    f"    Line text: {one_line(c['line_text'])}",
                    "    Comment:",
                    *text_block(str(c["text"])),
                ]
        else:
            lines.append("- Line comments: none")
        if item["edits"]:
            lines.append(
                "- Edits (each file holds the full new content of one file, not a patch):"
            )
            lines += [
                f"  - {one_line(e['path'])}: {one_line(e['edit_file'])}" for e in item["edits"]
            ]
    add_lines = []
    for item in items:
        top = tops[item["repo"]]
        target = f"{one_line(item['package'])}/{one_line(item['id'])}"
        add_lines.append(
            f"   - For {target}: diffdesk add {shlex.quote(root)} --repo "
            f"{shlex.quote(one_line(top)) if top else 'REPO'} --package "
            f"{shlex.quote(one_line(item['package']))} --commit NEW-SHA --id NEW-ID "
            f"--title TITLE --answers {shlex.quote(target)} --why-file -"
        )
    lines += [
        "",
        "## Steps",
        "",
        "1. For each subject, do what the verdict, the comment, the line comments and the",
        "   edits ask. A line comment is about one line of a file on side base (old code)",
        "   or head (new code), at that commit. If the lines moved, find the line by its",
        "   text. To see what an edit changed, compare it with the same file at the head",
        "   commit: git -C REPO show HEAD-SHA:PATH",
        "2. Make one new commit for each subject. Do not commit the review root.",
        "3. For each new commit, write a new subject that answers the old one. Write your",
        "   reasons in Markdown on standard input, with the headings Problem, Evidence,",
        "   Fix logic, Test and Tradeoffs, and name the old subject in them:",
        *add_lines,
        "   If you have the diffdesk MCP tools, call add_subject instead: project_dir is",
        "   the review root above, repo is the project folder, answers is PACKAGE/ID of",
        "   the old subject, and give commit, id, title, why and package too.",
        f"4. Run: diffdesk validate {shlex.quote(root)}",
        "   Fix each problem that it prints (MCP: validate_subjects with the same",
        "   project_dir).",
        "",
        "If the diffdesk command is not found, or it does not know --answers, run",
        'uvx --from "diffdesk>=0.3" diffdesk instead.',
    ]
    return "\n".join(lines) + "\n"
