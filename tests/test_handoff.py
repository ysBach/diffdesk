"""Agent state of the subjects, the sent file and the prompt for agents."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import Client, Repo, commit, git, write_subject

from diffdesk import cli
from diffdesk.agent import collect_reviews
from diffdesk.cli import main
from diffdesk.config import load_config
from diffdesk.handoff import review_basis
from diffdesk.server import DiffdeskServer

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


def test_prompt_and_sent_endpoints(client: Client, root: Path, repo: Repo) -> None:
    c = repo.commits
    empty = client.request("GET", "/api/prompt").json()
    assert empty == {"text": "", "subjects": []}
    review = {"id": "A-3", "verdict": "change", "comment": "Rename x to count."}
    assert client.request("POST", "/api/review", review).status == 200
    line = {"id": "A-3", "path": "a.py", "side": "head", "line": 4, "text": "Say why four"}
    assert client.request("POST", "/api/line-comment", line).status == 200
    edit = {"id": "A-3", "path": "a.py", "content": "one\n2\nthree\n4\n"}
    assert client.request("POST", "/api/edit", edit).status == 200
    line = {"id": "B-1", "path": "b.txt", "side": "head", "line": 1, "text": "Keep x"}
    assert client.request("POST", "/api/line-comment", line).status == 200

    meta = client.request("GET", "/api/meta").json()
    assert meta["counts"]["by_agent_state"] == {"waiting": 2, "sent": 0, "answered": 0}
    items = client.request("GET", "/api/subjects?package=alpha").json()["items"]
    assert {i["id"]: i["agent_state"] for i in items} == {
        "A-note": None,
        "A-12": None,
        "A-3": "waiting",
        "A-2": None,
    }

    res = client.request("GET", "/api/prompt").json()
    assert res["subjects"] == [{"id": "A-3", "package": "alpha"}, {"id": "B-1", "package": "beta"}]
    text = res["text"]
    review_root = str(root.resolve())
    for part in [
        f"Review root (the folder that holds the subjects and the reviews): {review_root}",
        f"Project folder (git work tree): {repo.path}",
        "## Subject A-3 (package alpha): Third",
        f"- Commits: {c[1]}..{c[2]}",
        "- Verdict: change, at ",
        "- Comment: Rename x to count.",
        f"  - a.py, side head (new code), line 4, commit {c[2]}",
        "    Line text: four",
        "    Comment: Say why four",
        f"  - a.py: {root.resolve() / 'edits' / 'alpha' / 'A-3' / 'a.py'}",
        "## Subject B-1 (package beta): Beta one",
        "- Verdict: none yet",
        f"  - b.txt, side head (new code), line 1, commit {c[1]}",
        "--package alpha --commit NEW-SHA --id NEW-ID --title TITLE --answers A-3 --why-file -",
        "--answers B-1",
        "4. Run: diffdesk validate ",
        "call add_subject instead: project_dir is\n   the review root above, repo is the "
        "project folder",
    ]:
        assert part in text, part

    one = client.request("GET", "/api/prompt?id=B-1").json()
    assert one["subjects"] == [{"id": "B-1", "package": "beta"}]
    assert "Subject A-3" not in one["text"]
    # A subject with nothing to send, or an ambiguous ID, is refused.
    assert client.request("GET", "/api/prompt?id=A-12").status == 400
    assert client.request("GET", "/api/prompt?id=DUP").status == 400
    assert client.request("GET", "/api/prompt?id=NOPE").status == 404

    assert client.request("POST", "/api/sent", {"subjects": []}).status == 400
    assert client.request("POST", "/api/sent", {"subjects": "A-3"}).status == 400
    sent = client.request("POST", "/api/sent", {"subjects": res["subjects"]}).json()["sent"]
    assert [(s["id"], s["package"]) for s in sent] == [("A-3", "alpha"), ("B-1", "beta")]
    meta = client.request("GET", "/api/meta").json()
    assert meta["counts"]["by_agent_state"] == {"waiting": 0, "sent": 2, "answered": 0}
    a3 = client.request("GET", "/api/subject?id=A-3").json()
    assert (a3["agent_state"], a3["sent_at"], a3["answered_by"]) == ("sent", sent[0]["at"], [])

    # A new verdict on A-3 makes it wait again; B-1 stays sent.
    review = {"id": "A-3", "verdict": "reject", "comment": "Start again."}
    assert client.request("POST", "/api/review", review).status == 200
    states = {
        (i["package"], i["id"]): i["agent_state"] for i in collect_reviews(load_config(root))
    }
    assert (states["alpha", "A-3"], states["beta", "B-1"]) == ("waiting", "sent")
    stored = json.loads((root / "sent.json").read_text(encoding="utf-8"))
    assert [(r["package"], r["id"]) for r in stored] == [("alpha", "A-3"), ("beta", "B-1")]


FAKE_AGENT = """\
import json, os, pathlib, sys, time
out = pathlib.Path(sys.argv[1])
out.write_bytes(sys.stdin.buffer.read())
info = {"cwd": os.getcwd(), "root": os.environ.get("DIFFDESK_ROOT")}
out.with_name(out.name + ".json").write_text(json.dumps(info), encoding="utf-8")
print("agent done", flush=True)
release = pathlib.Path(sys.argv[2])
while not release.exists():
    time.sleep(0.05)
"""


@pytest.fixture
def agent_server(root: Path, tmp_path: Path) -> Iterator[tuple[DiffdeskServer, Client, Path]]:
    """A server whose agent command is a Python script that writes standard input to a file.

    Yields the server, a client and the folder of the script. The script ends
    when the file ``release`` appears in that folder.
    """
    folder = tmp_path / "agent"
    folder.mkdir()
    script = folder / "fake_agent.py"
    script.write_text(FAKE_AGENT, encoding="utf-8")
    (root / "diffdesk.toml").write_text('agent_command = "nope"\n', encoding="utf-8")
    command = [sys.executable, str(script), str(folder / "stdin.txt"), str(folder / "release")]
    srv = DiffdeskServer(load_config(root), "127.0.0.1", 0, command)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, Client("127.0.0.1", srv.server_address[1]), folder
    (folder / "release").touch()
    for run in srv.runs.values():
        run.process.wait(timeout=30)
    srv.shutdown()
    srv.server_close()


def test_run_agent_is_off_by_default(client: Client, root: Path) -> None:
    assert client.request("GET", "/api/meta").json()["agent_run"] is False
    assert client.request("GET", "/api/agent-run").json() == {"enabled": False, "runs": []}
    review = {"id": "A-3", "verdict": "change", "comment": "x"}
    assert client.request("POST", "/api/review", review).status == 200
    body = {"subjects": [{"id": "A-3"}], "command": [sys.executable, "-c", "pass"]}
    res = client.request("POST", "/api/agent-run", body)
    assert res.status == 404 and "--agent-command" in res.json()["error"]
    assert not (root / ".diffdesk-cache" / "agent-runs").exists()


def test_run_agent(
    agent_server: tuple[DiffdeskServer, Client, Path], root: Path, repo: Repo
) -> None:
    srv, client, folder = agent_server
    assert client.request("GET", "/api/meta").json()["agent_run"] is True
    assert client.request("POST", "/api/agent-run", {}).json() == {
        "error": "No subject waits for the agent"
    }
    for sid in ("A-3", "B-1", "A-note"):
        review = {"id": sid, "verdict": "change", "comment": f"Fix {sid}"}
        assert client.request("POST", "/api/review", review).status == 200

    # A cross-site request starts nothing.
    evil = {"Origin": "http://evil.example"}
    body = {"subjects": [{"id": "A-3"}]}
    assert client.request("POST", "/api/agent-run", body, evil).status == 403
    assert srv.runs == {}
    # A subject without a repository, and all waiting subjects (A-note has none).
    res = client.request("POST", "/api/agent-run", {"subjects": [{"id": "A-note"}]})
    assert res.status == 400 and "has no repository" in res.json()["error"]
    assert client.request("POST", "/api/agent-run", {}).status == 400

    res = client.request("POST", "/api/agent-run", {**body, "command": ["evil"]})
    assert res.status == 200, res.json()
    run = res.json()
    repo_path = str(repo.path.resolve())
    assert (run["repo"], run["subjects"], run["running"]) == (
        repo_path,
        [{"id": "A-3", "package": "alpha"}],
        True,
    )
    log, prompt = Path(run["log"]), Path(run["prompt"])
    assert log.parent == root.resolve() / ".diffdesk-cache" / "agent-runs"
    assert ":" not in log.name and log.name.endswith("-alpha-A-3.log")
    # A second run in the same repository waits for the first.
    res = client.request("POST", "/api/agent-run", {"subjects": [{"id": "B-1"}]})
    assert res.status == 409 and str(log) in res.json()["error"]
    a3 = client.request("GET", "/api/subject?id=A-3").json()
    assert a3["agent_state"] == "sent"

    (folder / "release").touch()
    srv.runs[repo_path].process.wait(timeout=30)
    [done] = client.request("GET", "/api/agent-run").json()["runs"]
    assert (done["running"], done["exit_code"]) == (False, 0)
    text = prompt.read_text(encoding="utf-8")
    assert "## Subject A-3 (package alpha): Third" in text
    assert (folder / "stdin.txt").read_text(encoding="utf-8") == text
    info = json.loads((folder / "stdin.txt.json").read_text(encoding="utf-8"))
    assert Path(info["cwd"]).resolve() == repo.path.resolve()
    assert info["root"] == str(root.resolve())
    assert "agent done" in log.read_text(encoding="utf-8")

    (folder / "release").unlink()
    res = client.request("POST", "/api/agent-run", {"subjects": [{"id": "B-1"}]})
    assert res.status == 200 and res.json()["running"] is True


def test_run_agent_refuses_two_repositories(
    agent_server: tuple[DiffdeskServer, Client, Path], root: Path, tmp_path: Path
) -> None:
    _, client, _ = agent_server
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    c0 = commit(other, {"x.txt": "1\n"}, "c0")
    c1 = commit(other, {"x.txt": "2\n"}, "c1")
    subject = {"id": "O-1", "title": "Other", "repo": str(other), "base": c0, "head": c1}
    write_subject(root, "other", subject)
    for sid in ("A-3", "O-1"):
        review = {"id": sid, "verdict": "change", "comment": "x"}
        assert client.request("POST", "/api/review", review).status == 200
    body = {"subjects": [{"id": "A-3"}, {"id": "O-1"}]}
    res = client.request("POST", "/api/agent-run", body)
    assert res.status == 400 and "2 repositories" in res.json()["error"]


def test_agent_command_from_option_or_environment(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Any] = []

    def no_server(config: Any, host: str, port: int, agent_command: Any = None) -> None:
        seen.append(agent_command)
        raise OSError("no server in this test")

    monkeypatch.setattr(cli, "DiffdeskServer", no_server)
    monkeypatch.delenv("DIFFDESK_AGENT_COMMAND", raising=False)
    script = root / "agent script.py"
    text = shlex.join([sys.executable, str(script), "--effort", "low"])
    assert main(["serve", str(root)]) == 1
    assert main(["serve", str(root), "--agent-command", text]) == 1
    monkeypatch.setenv("DIFFDESK_AGENT_COMMAND", text)
    assert main(["serve", str(root)]) == 1
    assert main(["serve", str(root), "--agent-command", shlex.join([sys.executable, "-V"])]) == 1
    program = os.path.abspath(shutil.which(sys.executable) or sys.executable)
    full = [program, str(script), "--effort", "low"]
    assert seen == [None, full, full, [program, "-V"]]
    capsys.readouterr()

    for bad, message in [
        ("'open quote", "Cannot split the agent command"),
        ("   ", "The agent command is empty"),
        ("no-such-agent-program-x1 -p", "Agent command not found"),
    ]:
        assert main(["serve", str(root), "--agent-command", bad]) == 2
        assert message in capsys.readouterr().err
    assert len(seen) == 4
