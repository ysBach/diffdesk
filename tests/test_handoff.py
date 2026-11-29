"""Agent state of the subjects, the sent file and the prompt for agents."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import Repo, write_subject

from diffdesk.agent import collect_reviews
from diffdesk.cli import main
from diffdesk.config import load_config
from diffdesk.handoff import review_basis

T0 = "2026-03-01T10:00:00+00:00"
T1 = "2026-03-01T10:00:01+00:00"
T2 = "2026-03-01T10:05:00+00:00"


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def line_comment(package: str, sid: str, at: str, text: str = "Fix this") -> dict[str, Any]:
    return {
        "comment_id": os.urandom(8).hex(),
        "id": sid,
        "package": package,
        "path": "a.py",
        "side": "head",
        "line": 1,
        "line_text": "one",
        "commit": "0" * 40,
        "text": text,
        "at": at,
    }


def states(root: Path) -> dict[tuple[str, str], Any]:
    return {(i["package"], i["id"]): i for i in collect_reviews(load_config(root))}


def test_agent_state_rules(root: Path) -> None:
    write_json(
        root / "reviews.json",
        [
            {"id": "A-3", "package": "alpha", "verdict": "change", "comment": "x", "at": T0},
            {"id": "A-12", "package": "alpha", "verdict": "accept", "comment": "", "at": T0},
            {"id": "B-1", "package": "beta", "verdict": "reject", "comment": "no", "at": T0},
            {"id": "DUP", "verdict": "reject", "comment": "both", "at": T0},
        ],
    )
    write_json(
        root / "line-comments.json",
        [line_comment("alpha", "A-12", T0), line_comment("alpha", "A-2", T0)],
    )
    items = states(root)
    assert {key: item["agent_state"] for key, item in items.items()} == {
        ("alpha", "A-note"): None,
        ("alpha", "A-12"): None,  # accepted: line comments do not make it wait
        ("alpha", "A-3"): "waiting",
        ("alpha", "A-2"): "waiting",  # line comments and no verdict
        ("beta", "DUP"): "waiting",
        ("beta", "B-1"): "waiting",
        ("gamma", "DUP"): "waiting",
    }
    assert all(i["sent_at"] is None and i["answered_by"] == [] for i in items.values())

    # A later answer closes B-1; an answer in the same second as the verdict does not count.
    write_subject(
        root, "beta", {"id": "ANS-1", "title": "a", "answers": ["B-1"], "answered_at": T1}
    )
    write_subject(
        root, "alpha", {"id": "ANS-2", "title": "a", "answers": ["A-3"], "answered_at": T0}
    )
    # ANS-3 has no answered_at: the file time counts.
    ans3 = write_subject(root, "alpha", {"id": "ANS-3", "title": "a", "answers": ["A-2"]})
    stamp = datetime.fromisoformat(T2).timestamp()
    os.utime(ans3, (stamp, stamp))
    # The same package wins: only DUP of beta is answered.
    write_subject(
        root, "beta", {"id": "ANS-4", "title": "a", "answers": ["DUP"], "answered_at": T1}
    )
    items = states(root)
    assert (items["beta", "B-1"]["agent_state"], items["beta", "B-1"]["answered_by"]) == (
        "answered",
        ["ANS-1"],
    )
    assert (items["alpha", "A-3"]["agent_state"], items["alpha", "A-3"]["answered_by"]) == (
        "waiting",
        ["ANS-2"],
    )
    assert items["alpha", "A-2"]["agent_state"] == "answered"
    assert items["beta", "DUP"]["agent_state"] == "answered"
    assert items["gamma", "DUP"]["agent_state"] == "waiting"

    # A subject in a package without DUP answers DUP in every package.
    write_subject(
        root, "alpha", {"id": "ANS-5", "title": "a", "answers": ["DUP"], "answered_at": T1}
    )
    assert states(root)["gamma", "DUP"]["agent_state"] == "answered"

    # A new line comment after the answer makes B-1 wait again.
    comments = json.loads((root / "line-comments.json").read_text(encoding="utf-8"))
    write_json(root / "line-comments.json", [*comments, line_comment("beta", "B-1", T2)])
    b1 = states(root)["beta", "B-1"]
    assert (b1["agent_state"], b1["answered_by"]) == ("waiting", ["ANS-1"])


def test_sent_lasts_until_the_review_changes(root: Path) -> None:
    record = {"id": "A-3", "package": "alpha", "verdict": "change", "comment": "x", "at": T0}
    write_json(root / "reviews.json", [record])
    basis = review_basis(record, 1, [])
    sent = [{"id": "A-3", "package": "alpha", "at": T1, "basis": basis}]
    write_json(root / "sent.json", sent)
    a3 = states(root)["alpha", "A-3"]
    assert (a3["agent_state"], a3["sent_at"]) == ("sent", T1)

    write_json(root / "line-comments.json", [line_comment("alpha", "A-3", T2)])
    a3 = states(root)["alpha", "A-3"]
    assert (a3["agent_state"], a3["sent_at"]) == ("waiting", T1)

    (root / "sent.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="does not hold a JSON list"):
        states(root)


def test_reviews_waiting_filter(
    root: Path, repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    write_json(
        root / "reviews.json",
        [
            {"id": "A-3", "package": "alpha", "verdict": "change", "comment": "x", "at": T0},
            {"id": "B-1", "package": "beta", "verdict": "change", "comment": "y", "at": T0},
            {"id": "A-12", "package": "alpha", "verdict": "accept", "comment": "", "at": T0},
        ],
    )
    write_subject(
        root, "beta", {"id": "ANS-1", "title": "a", "answers": ["B-1"], "answered_at": T1}
    )
    assert main(["reviews", str(root), "--waiting"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert [(i["id"], i["agent_state"]) for i in items] == [("A-3", "waiting")]
    assert items[0]["base"] == repo.commits[1]
    assert main(["reviews", str(root), "--waiting", "--package", "beta"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert main(["reviews", str(root), "--format", "text", "--package", "beta"]) == 0
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert lines[0] == ["STATUS", "AGENT", "SUBJECT", "EDITS", "AT", "TITLE"]
    assert ["change", "answered", "beta/B-1", "0", T0, "Beta", "one"] in lines
