"""Command line: validate, init, the review root and the configuration file."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from conftest import Client, commit, git, write_subject

from diffdesk import cli
from diffdesk.cli import main
from diffdesk.config import (
    Config,
    ConfigError,
    RootNotFound,
    UnsafeFolder,
    load_config,
    resolve_root,
)
from diffdesk.server import DiffdeskServer


def test_validate_accepts_good_root(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", str(root)]) == 0
    out = capsys.readouterr().out
    assert "7 subject files, 0 problems, 1 warnings" in out
    assert "warning: ID DUP is used in packages beta, gamma" in out


def test_validate_reports_problems(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "r"
    write_subject(root, "p", {"id": "GOOD", "title": "t", "files": ["src/a.py"]})
    write_subject(root, "p", {"title": "no id"}, name="noid")
    write_subject(root, "p", {"id": "../up", "title": "t"}, name="badid")
    write_subject(root, "p", {"id": "B", "title": "", "base": "abc", "head": None})
    write_subject(root, "p", {"id": "F", "title": "t", "files": ["../x", "/abs", "a//b"]})
    write_subject(root, "p", {"id": "T", "title": "t", "order": "first", "tags": "x"})
    write_subject(root, "p", {"id": "GOOD", "title": "again"}, name="copy")
    (root / "subjects/p/broken.json").write_text("{", encoding="utf-8")
    assert main(["validate", str(root)]) == 1
    out = capsys.readouterr().out
    expected = [
        "subjects/p/noid.json: $: missing field 'id'",
        "subjects/p/badid.json: $.id: '../up' does not match",
        "subjects/p/B.json: $.title: must not be empty",
        "subjects/p/B.json: 'base' and 'head' must both be set or both be null",
        "subjects/p/F.json: $.files[0]: '../x' does not match",
        "subjects/p/F.json: $.files[1]: '/abs' does not match",
        "subjects/p/F.json: $.files[2]: 'a//b' does not match",
        "subjects/p/T.json: $.order: must be number",
        "subjects/p/T.json: $.tags: must be array",
        "subjects/p/copy.json: same package and ID as subjects/p/GOOD.json",
        "subjects/p/broken.json: cannot read JSON",
    ]
    for text in expected:
        assert text in out, text
    assert "GOOD.json" not in out.replace("as subjects/p/GOOD.json", "")


def test_init_without_git(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "plain"
    assert main(["init", str(root)]) == 0
    assert (root / "diffdesk.toml").is_file()
    assert (root / "subjects").is_dir() and (root / "edits").is_dir()
    assert list((root / "subjects").iterdir()) == []
    assert load_config(root).title == "plain"
    assert main(["init", str(root)]) == 0
    assert "nothing to create" in capsys.readouterr().out


def test_init_in_repo_without_commit(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    assert main(["init", str(tmp_path / "review")]) == 0
    assert list((tmp_path / "review/subjects").iterdir()) == []


def ignored(repo: Path, rel: str) -> bool:
    """Return whether git ignores `rel` in `repo`."""
    res = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", rel], check=False)
    return res.returncode == 0


@pytest.mark.parametrize(
    ("cache", "line"),
    [(None, b"/.diffdesk-cache/\n"), ("c[1]", b"/c\\[1]/\n")],
)
def test_init_makes_git_ignore_only_the_cache(
    tmp_path: Path, cache: str | None, line: bytes
) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    root = tmp_path / "review"
    if cache is not None:
        root.mkdir()
        (root / "diffdesk.toml").write_text(f'[paths]\ncache = "{cache}"\n', encoding="utf-8")
    assert main(["init", str(root)]) == 0
    assert (root / ".gitignore").read_bytes() == line
    name = cache or ".diffdesk-cache"
    for rel in (f"{name}/numstat.json", "reviews.json", "line-comments.json", "edits/a.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x", encoding="utf-8")
    assert ignored(tmp_path, f"review/{name}/numstat.json")
    for rel in ("reviews.json", "line-comments.json", "edits/a.py", "subjects"):
        assert not ignored(tmp_path, f"review/{rel}")


def test_init_keeps_an_existing_gitignore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "review"
    root.mkdir()
    (root / ".gitignore").write_bytes(b"keep\r\n")
    assert main(["init", str(root)]) == 0
    assert (root / ".gitignore").read_bytes() == b"keep\r\n"
    assert ".gitignore" not in capsys.readouterr().out


def test_init_example_points_at_first_commit(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    first = commit(tmp_path, {"hello.py": "print('hi')\n"}, "first")
    commit(tmp_path, {"hello.py": "print('bye')\n"}, "second")
    root = tmp_path / "review"
    assert main(["init", str(root)]) == 0
    example = json.loads((root / "subjects/example/EXAMPLE-1.json").read_text())
    assert example["head"] == first and example["repo"] == str(tmp_path.resolve())
    assert main(["validate", str(root)]) == 0

    srv = DiffdeskServer(load_config(root), "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        client = Client("127.0.0.1", srv.server_address[1])
        data = client.request("GET", "/api/subject?id=EXAMPLE-1").json()
        assert [(f["path"], f["lines_added"], f["size_base"]) for f in data["files"]] == [
            ("hello.py", 1, None)
        ]
        diff = client.request("GET", "/api/diff?id=EXAMPLE-1&path=hello.py").json()
        assert diff["base"] is None and diff["head"] == "print('hi')\n"
    finally:
        srv.shutdown()
        srv.server_close()


def test_config_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.title == tmp_path.name
    assert config.subjects == tmp_path.resolve() / "subjects"
    assert config.cache == tmp_path.resolve() / ".diffdesk-cache"
    assert config.line_comments == tmp_path.resolve() / "line-comments.json"
    assert config.sent == tmp_path.resolve() / "sent.json"
    assert config.ui == {"theme": "system", "editor": "codemirror"}
    assert config.packages == {}


def test_config_values(tmp_path: Path) -> None:
    (tmp_path / "diffdesk.toml").write_text(
        'title = "T"\n[paths]\nsubjects = "s/x"\nreviews = "r.json"\nline_comments = "c/l.json"\n'
        '[packages.a]\ndepends_on = ["b"]\n[ui]\neditor = "monaco"\naccent = "#123456"\n'
    )
    config = load_config(tmp_path)
    assert (config.title, config.subjects.name, config.reviews.name) == ("T", "x", "r.json")
    assert config.line_comments == tmp_path.resolve() / "c" / "l.json"
    assert config.packages == {"a": ["b"]}
    assert config.ui == {"theme": "system", "editor": "monaco", "accent": "#123456"}


@pytest.mark.parametrize(
    "text",
    [
        '[paths]\ncache = "../outside"\n',
        '[paths]\nedits = "/tmp/edits"\n',
        '[paths]\nreviews = ""\n',
        "[packages.a]\ndepends_on = 'b'\n",
        "title = 3\n",
        "not toml = = 1\n",
    ],
)
def test_config_rejects_bad_values(tmp_path: Path, text: str) -> None:
    (tmp_path / "diffdesk.toml").write_text(text)
    with pytest.raises(ConfigError):
        load_config(tmp_path)


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        ('sent = "reviews.json"', "reviews and sent name the same path"),
        ('sent = "Reviews.json"', "reviews and sent name the same path"),
        ('edits = "subjects"', "subjects and edits name the same path"),
        (
            'reviews = "subjects/r.json"',
            "reviews ('subjects/r.json') is inside the folder of subjects",
        ),
        ('cache = "edits/c"', "cache ('edits/c') is inside the folder of edits"),
        ('subjects = "."', "is inside the folder of subjects"),
    ],
)
def test_config_rejects_overlapping_paths(tmp_path: Path, paths: str, message: str) -> None:
    (tmp_path / "diffdesk.toml").write_text(f"[paths]\n{paths}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(tmp_path)


def test_cli_reports_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "diffdesk.toml").write_text('[paths]\ncache = "../x"\n')
    assert main(["validate", str(tmp_path)]) == 2
    assert "must be relative" in capsys.readouterr().err


def choose_root(how: str, wanted: Path, other: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make `wanted` the review root by `how`; return the root argument (empty if none).

    `other` is the current folder for "argument" and "env", and also the value of
    ``DIFFDESK_ROOT`` for "argument", so a wrong order picks `other`.
    """
    if how == "argument":
        monkeypatch.setenv("DIFFDESK_ROOT", str(other))
        monkeypatch.chdir(other)
        return [str(wanted)]
    if how == "env":
        monkeypatch.setenv("DIFFDESK_ROOT", str(wanted))
        monkeypatch.chdir(other)
        return []
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    monkeypatch.chdir(wanted)
    return []


ROOT_SOURCES = ["argument", "env", "cwd"]


@pytest.mark.parametrize("how", ROOT_SOURCES)
@pytest.mark.parametrize(
    ("command", "expected"),
    [(["validate"], "7 subject files"), (["reviews", "--format", "text"], "7 subjects")],
)
def test_root_order_for_reading_commands(
    root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    how: str,
    command: list[str],
    expected: str,
) -> None:
    other = tmp_path / "other"
    write_subject(other, "p", {"id": "X", "title": "t"})
    arg = choose_root(how, root, other, monkeypatch)
    assert main([command[0], *arg, *command[1:]]) == 0
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("how", ROOT_SOURCES)
def test_root_order_for_init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    wanted, other = tmp_path / "wanted", tmp_path / "other"
    wanted.mkdir()
    other.mkdir()
    assert main(["init", *choose_root(how, wanted, other, monkeypatch)]) == 0
    created = wanted / "review" if how == "cwd" else wanted
    assert (created / "diffdesk.toml").is_file()
    assert sorted(p.name for p in wanted.iterdir()) == (
        ["review"] if how == "cwd" else [".gitignore", "diffdesk.toml", "edits", "subjects"]
    )
    assert not (other / "diffdesk.toml").exists() and not (other / "review").exists()


@pytest.mark.parametrize("how", ROOT_SOURCES)
def test_root_order_for_serve_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    wanted, other = tmp_path / "wanted", tmp_path / "other"
    wanted.mkdir()
    other.mkdir()
    (wanted / "diffdesk.toml").write_text("", encoding="utf-8")
    seen: list[Path] = []
    root_args: list[str | None] = []

    def no_server(config: Config, host: str, port: int, agent_command: Any = None) -> None:
        seen.append(config.root)
        raise OSError("no server in this test")

    def no_stdio(root_arg: str | None) -> int:
        root_args.append(root_arg)
        return 0

    monkeypatch.setattr(cli, "DiffdeskServer", no_server)
    monkeypatch.setattr(cli, "serve_stdio", no_stdio)
    arg = choose_root(how, wanted, other, monkeypatch)
    assert main(["serve", *arg]) == 1
    assert main(["mcp", *(["--root", *arg] if arg else [])]) == 0
    assert seen == [wanted.resolve()]
    assert root_args == [arg[0] if arg else None]


def make_files(base: Path, files: list[str]) -> None:
    """Create empty files below `base`."""
    for rel in files:
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text("", encoding="utf-8")


@pytest.mark.parametrize(
    ("files", "start", "expected"),
    [
        (["p/diffdesk.toml"], "p", "p"),
        (["p/review/diffdesk.toml"], "p", "p/review"),
        (["p/review/diffdesk.toml"], "p/src/deep", "p/review"),
        (["p/review/diffdesk.toml"], "p/review/subjects", "p/review"),
        (["p/diffdesk.toml", "p/review/diffdesk.toml"], "p", "p"),
        (["p/diffdesk.toml", "p/src/review/diffdesk.toml"], "p/src/deep", "p/src/review"),
        (["p/review/diffdesk.toml", "p/src/diffdesk.toml"], "p/src/deep", "p/src"),
    ],
)
def test_resolve_root_searches_up_to_the_git_top_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: list[str],
    start: str,
    expected: str,
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    base = tmp_path / "base"
    git(tmp_path, "init", "-q", "-b", "main", str(base / "p"))
    make_files(base, files)
    (base / start).mkdir(parents=True, exist_ok=True)
    for create in (False, True):
        assert resolve_root(None, base / start, create=create) == (base / expected).resolve()


def test_resolve_root_never_searches_above_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    make_files(tmp_path, ["review/diffdesk.toml", "diffdesk.toml"])
    repo, plain = tmp_path / "repo", tmp_path / "plain"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "src").mkdir()
    (plain / "src").mkdir(parents=True)
    for start, project in ((repo / "src", repo), (plain / "src", plain / "src")):
        with pytest.raises(RootNotFound) as exc:
            resolve_root(None, start)
        assert exc.value.project == project.resolve()
        assert resolve_root(None, start, create=True) == project.resolve() / "review"


def test_resolve_root_given_and_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    start = tmp_path / "project"
    start.mkdir()
    assert resolve_root("given", start) == Path("given")
    monkeypatch.setenv("DIFFDESK_ROOT", str(tmp_path / "env"))
    assert resolve_root(None, start, create=True) == tmp_path / "env"
    assert resolve_root("given", start) == Path("given")
    monkeypatch.setenv("DIFFDESK_ROOT", "")
    with pytest.raises(RootNotFound):
        resolve_root(None, start)


@pytest.mark.parametrize(
    ("files", "content", "legacy"),
    [
        (["reviews.json"], "[]", True),
        (["subjects/pkg/A-1.json"], '{"id": "A-1", "title": "t"}', True),
        (["subjects/pkg/A-1.json"], "{}", False),
        (["subjects/pkg/A-1.json"], "not json", False),
        (["subjects/A-1.json"], '{"id": "A-1", "title": "t"}', False),
        (["subjects/bert/notes.txt"], "", False),
    ],
)
def test_legacy_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    files: list[str],
    content: str,
    legacy: bool,
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    project = tmp_path / "project"
    git(tmp_path, "init", "-q", "-b", "main", str(project))
    for rel in files:
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_text(content, encoding="utf-8")
    (project / "src").mkdir()
    if legacy:
        assert resolve_root(None, project / "src") == project.resolve()
        assert f"diffdesk init {project.resolve()}" in caplog.text
        assert resolve_root(None, project / "src", create=True) == project.resolve()
    else:
        with pytest.raises(RootNotFound):
            resolve_root(None, project / "src")
        assert resolve_root(None, project, create=True) == project.resolve() / "review"


def test_init_adds_a_config_file_to_a_legacy_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    project = tmp_path / "project"
    git(tmp_path, "init", "-q", "-b", "main", str(project))
    commit(project, {"a.py": "a\n"}, "first")
    old = write_subject(project, "pkg", {"id": "OLD-1", "title": "old"})
    (project / "reviews.json").write_text("[]", encoding="utf-8")
    before = old.read_bytes()
    monkeypatch.chdir(project)
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert (project / "diffdesk.toml").is_file() and (project / "edits").is_dir()
    assert old.read_bytes() == before
    assert not (project / "subjects" / "example").exists() and not (project / "review").exists()
    assert "created" in out and "EXAMPLE" not in out
    assert main(["reviews", "--format", "text"]) == 0
    assert "pkg/OLD-1" in capsys.readouterr().out


def test_commands_need_a_review_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    project = tmp_path / "project"
    git(tmp_path, "init", "-q", "-b", "main", str(project))
    commit(project, {"src/a.py": "a\n"}, "first")
    (project / "subjects" / "bert").mkdir(parents=True)
    monkeypatch.chdir(project / "src")
    for command in (["add", "--id", "S-1", "--title", "t"], ["validate"], ["reviews"]):
        assert main(command) == 1
        err = capsys.readouterr().err
        assert "No review root found" in err
        assert "Run 'diffdesk init' to create" in err
    assert sorted(p.name for p in project.iterdir()) == [".git", "src", "subjects"]
    assert list((project / "subjects").rglob("*.json")) == []


def test_no_root_in_the_home_folder_or_a_filesystem_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(home)
    for args in (["init"], ["init", str(home)]):
        assert main(args) == 1
        assert "home folder or a filesystem root" in capsys.readouterr().err
    assert list(home.iterdir()) == []
    with pytest.raises(UnsafeFolder):
        resolve_root(None, Path(tmp_path.anchor), create=True)


def test_init_title_outside_the_basic_multilingual_plane(tmp_path: Path) -> None:
    root = tmp_path / "rev\U0001f600"
    assert main(["init", str(root)]) == 0
    assert load_config(root).title == "rev\U0001f600"


def test_commands_find_the_root_from_a_subfolder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    project = tmp_path / "project"
    git(project.parent, "init", "-q", "-b", "main", str(project))
    commit(project, {"src/deep/a.py": "a\n"}, "first")
    monkeypatch.chdir(project)
    assert main(["init"]) == 0
    root = project.resolve() / "review"
    assert (root / "diffdesk.toml").is_file()
    capsys.readouterr()

    monkeypatch.chdir(project / "src" / "deep")
    assert main(["init"]) == 0
    assert "nothing to create in " in capsys.readouterr().out
    assert sorted(path.name for path in root.iterdir()) == [
        ".gitignore",
        "diffdesk.toml",
        "edits",
        "subjects",
    ]
    assert main(["add", "--id", "S-1", "--title", "t", "--package", "p"]) == 0
    assert (root / "subjects" / "p" / "S-1.json").is_file()
    assert main(["validate"]) == 0
    assert "2 subject files" in capsys.readouterr().out
    assert main(["reviews", "--format", "text"]) == 0
    assert "2 subjects" in capsys.readouterr().out
