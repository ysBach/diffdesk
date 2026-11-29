"""``diffdesk setup``: MCP entries, skill files and the review root of a project."""

from __future__ import annotations

import codecs
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from conftest import git

from diffdesk import setup_tools
from diffdesk.agent import skill_path
from diffdesk.cli import main
from diffdesk.gitio import InvalidInput

PLAIN = {"command": "diffdesk", "args": ["mcp"]}
STDIO = {"type": "stdio", **PLAIN}
VSCODE = {**STDIO, "tools": ["*"]}
OPENCODE = {"type": "local", "command": ["diffdesk", "mcp"]}
# Tool: (configuration file, its content after setup in an empty project, skills folder).
EXPECTED: dict[str, tuple[str, dict[str, Any], str]] = {
    "claude-code": (".mcp.json", {"mcpServers": {"diffdesk": PLAIN}}, ".claude/skills"),
    "codex": (".codex/config.toml", {"mcp_servers": {"diffdesk": PLAIN}}, ".agents/skills"),
    "gemini": (".gemini/settings.json", {"mcpServers": {"diffdesk": PLAIN}}, ".agents/skills"),
    "cursor": (".cursor/mcp.json", {"mcpServers": {"diffdesk": STDIO}}, ".agents/skills"),
    "opencode": (
        "opencode.json",
        {"$schema": "https://opencode.ai/config.json", "mcp": {"servers": {"diffdesk": OPENCODE}}},
        ".agents/skills",
    ),
    "vscode": (".mcp.json", {"mcpServers": {"diffdesk": VSCODE}}, ".github/skills"),
    "devin": (".devin/mcp_config.json", {"mcpServers": {"diffdesk": PLAIN}}, ".agents/skills"),
    "grok": (".grok/config.toml", {"mcp_servers": {"diffdesk": PLAIN}}, ".agents/skills"),
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty git project as the current folder."""
    path = tmp_path / "project"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    monkeypatch.chdir(path)
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    return path


def parse(path: Path) -> Any:
    data = path.read_bytes()
    return tomllib.loads(data.decode()) if path.suffix == ".toml" else json.loads(data)


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every file below `folder`, outside ``.git``, with its content."""
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(folder).parts
    }


def setup(
    *args: str, capsys: pytest.CaptureFixture[str], code: int = 0, project: Path | None = None
) -> list[str]:
    """Run setup; check that the first line names the project folder; return the other lines.

    The server command is ``diffdesk`` unless `args` choose another one.
    """
    if "--command" not in args:
        args = (*args, "--command", "diffdesk")
    assert main(["setup", *args]) == code
    first, *rest = capsys.readouterr().out.splitlines()
    assert first.startswith("project: ")
    assert Path(first.removeprefix("project: ")) == (project or Path.cwd()).resolve()
    return rest


@pytest.mark.parametrize("tool", list(EXPECTED))
def test_setup_each_tool(project: Path, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    config, content, skills = EXPECTED[tool]
    out = setup(tool, capsys=capsys)
    assert parse(project / config) == content
    skill = project / skills / "diffdesk" / "SKILL.md"
    assert skill.read_bytes() == skill_path().read_bytes()
    assert (project / "review" / "diffdesk.toml").is_file()
    assert out[:2] == [f"created {config}", f"created {skills}/diffdesk/SKILL.md"]
    assert "created review/diffdesk.toml" in out
    assert out[-2].startswith(f"{tool}: ")
    assert out[-1] == "Then tell your agent: use diffdesk"

    before = snapshot(project)
    again = setup(tool, capsys=capsys)
    assert snapshot(project) == before
    assert again[:3] == [
        f"left alone {config} (it already has a diffdesk entry)",
        f"left alone {skills}/diffdesk/SKILL.md (it exists)",
        "left alone review (review root)",
    ]


def test_setup_command_option(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    setup("claude-code", "opencode", "--command", "uvx", capsys=capsys)
    uvx = {"command": "uvx", "args": ["diffdesk", "mcp"]}
    assert parse(project / ".mcp.json") == {"mcpServers": {"diffdesk": uvx}}
    opencode = parse(project / "opencode.json")["mcp"]["servers"]["diffdesk"]
    assert opencode == {"type": "local", "command": ["uvx", "diffdesk", "mcp"]}

    exe = str(project.parent / "bin" / "diffdesk")
    setup("devin", "--command", exe, capsys=capsys)
    assert parse(project / ".devin" / "mcp_config.json")["mcpServers"]["diffdesk"] == {
        "command": exe,
        "args": ["mcp"],
    }
    before = snapshot(project)
    assert main(["setup", "grok", "--command", "bin/diffdesk"]) == 1
    assert "must be diffdesk, uvx or an absolute path" in capsys.readouterr().err
    assert snapshot(project) == before


def fake_command(folder: Path) -> Path:
    """Create an executable ``diffdesk`` file in `folder` that `shutil.which` finds."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("diffdesk.exe" if sys.platform == "win32" else "diffdesk")
    path.write_bytes(b"")
    path.chmod(0o755)
    return path


def test_command_choice_ignores_the_running_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = Path(sys.executable).parent
    other = tmp_path / "local-bin"
    monkeypatch.setenv("PATH", str(own))
    assert setup_tools.mcp_command() == ("uvx", ["diffdesk", "mcp"])
    fake_command(other)
    monkeypatch.setenv("PATH", os.pathsep.join([str(own), str(other)]))
    assert setup_tools.mcp_command() == ("diffdesk", ["mcp"])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert setup_tools.mcp_command() == ("uvx", ["diffdesk", "mcp"])
    assert setup_tools.mcp_command("uvx") == ("uvx", ["diffdesk", "mcp"])
    with pytest.raises(InvalidInput):
        setup_tools.mcp_command("relative/diffdesk")


def test_command_choice_counts_a_link_to_the_running_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = fake_command(tmp_path / "env-bin")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "env-bin" / "python"))
    shims = tmp_path / "shims"
    shims.mkdir()
    try:
        (shims / target.name).symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not available")
    monkeypatch.setenv("PATH", str(tmp_path / "env-bin"))
    assert setup_tools.mcp_command()[0] == "uvx"
    monkeypatch.setenv("PATH", str(shims))
    assert setup_tools.mcp_command()[0] == "diffdesk"


def test_setup_merges_existing_files(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mcp_json = project / ".mcp.json"
    lines = ["{", '  "z": 1,', '  "mcpServers": {"other": {"command": "o"}},', '  "a": ["é"]', "}"]
    mcp_json.write_bytes("\r\n".join(lines).encode())
    codex = project / ".codex" / "config.toml"
    codex.parent.mkdir()
    old_toml = 'model = "m"\n\n[mcp_servers.other]\ncommand = "o"'
    codex.write_bytes(old_toml.encode())
    opencode = project / "opencode.json"
    opencode.write_text('{"mcp": {"servers": {"other": {"type": "local"}}}}', encoding="utf-8")

    out = setup("claude-code", "codex", "opencode", capsys=capsys)
    assert "updated .mcp.json" in out and "updated .codex/config.toml" in out
    data = parse(mcp_json)
    assert list(data) == ["z", "mcpServers", "a"] and data["a"] == ["é"]
    assert list(data["mcpServers"]) == ["other", "diffdesk"]
    raw = mcp_json.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") > 0

    text = codex.read_bytes().decode()
    assert text.startswith(old_toml + "\n")
    assert tomllib.loads(text) == {
        "model": "m",
        "mcp_servers": {"other": {"command": "o"}, "diffdesk": PLAIN},
    }
    servers = parse(opencode)["mcp"]["servers"]
    assert list(servers) == ["other", "diffdesk"] and "$schema" not in parse(opencode)


def test_setup_keeps_a_byte_order_mark(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mcp_json = project / ".mcp.json"
    mcp_json.write_bytes(codecs.BOM_UTF8 + b'{"mcpServers": {}}\n')
    assert "updated .mcp.json" in setup("claude-code", capsys=capsys)
    raw = mcp_json.read_bytes()
    assert raw.startswith(codecs.BOM_UTF8) and raw.count(codecs.BOM_UTF8) == 1
    assert json.loads(raw.decode("utf-8-sig")) == {"mcpServers": {"diffdesk": PLAIN}}


def test_setup_tools_that_share_a_file(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = setup("vscode", "claude-code", capsys=capsys)
    assert out[:3] == [
        "created .mcp.json",
        "created .github/skills/diffdesk/SKILL.md",
        "left alone .mcp.json (it already has a diffdesk entry)",
    ]
    assert parse(project / ".mcp.json") == {"mcpServers": {"diffdesk": VSCODE}}


def test_setup_leaves_existing_entries(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    own = {"command": "/opt/diffdesk", "args": ["mcp", "--root", "x"]}
    (project / ".mcp.json").write_text(json.dumps({"mcpServers": {"diffdesk": own}}))
    (project / "opencode.json").write_text(json.dumps({"mcp": {"diffdesk": {"type": "local"}}}))
    grok = project / ".grok" / "config.toml"
    grok.parent.mkdir()
    grok.write_text('[mcp_servers.diffdesk]\ncommand = "mine"\n')
    skill = project / ".claude" / "skills" / "diffdesk" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("my own skill\n")
    before = snapshot(project)

    out = setup("claude-code", "opencode", "grok", capsys=capsys)
    for config in (".mcp.json", "opencode.json", ".grok/config.toml"):
        assert f"left alone {config} (it already has a diffdesk entry)" in out
    assert "left alone .claude/skills/diffdesk/SKILL.md (it exists)" in out
    after = snapshot(project)
    assert {name: after[name] for name in before} == before


@pytest.mark.parametrize(
    ("tool", "config", "data", "snippet"),
    [
        (
            "claude-code",
            ".mcp.json",
            b'{\n  // comment\n  "mcpServers": {}\n}\n',
            '  "mcpServers": {',
        ),
        ("vscode", ".mcp.json", b'{"note": "\\ud800", "mcpServers": {}}', '      "tools": ['),
        ("gemini", ".gemini/settings.json", b'{"mcpServers": []}', '  "mcpServers": {'),
        ("gemini", ".gemini/settings.json", b"\xff\xfe{}", '    "diffdesk": {'),
        ("cursor", ".cursor/mcp.json", b"[1]", '    "diffdesk": {'),
        ("codex", ".codex/config.toml", b"model = = 1\n", "[mcp_servers.diffdesk]"),
        (
            "grok",
            ".grok/config.toml",
            b'mcp_servers = { o = { command = "o" } }\n',
            'args = ["mcp"]',
        ),
    ],
)
def test_setup_writes_nothing_if_a_file_cannot_be_merged(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    tool: str,
    config: str,
    data: bytes,
    snippet: str,
) -> None:
    path = project / config
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    before = snapshot(project)
    out = setup("devin", tool, "opencode", capsys=capsys, code=1)
    assert snapshot(project) == before and not (project / "review").exists()
    [line] = [line for line in out if line.startswith(f"not changed {config}: ")]
    assert line.endswith("Add this by hand:")
    assert f"    {snippet}" in out
    assert "would create .devin/mcp_config.json" in out
    assert out[-1] == "Nothing was written. Fix the problems above, then run setup again."


def make_link(link: Path, target: Path) -> None:
    """Create a symbolic link, or skip the test where the OS does not allow it."""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symbolic links are not available")


@pytest.mark.parametrize(
    ("link", "tool", "problem"),
    [
        (".mcp.json", "claude-code", "not changed .mcp.json: .mcp.json is a symbolic link"),
        (".codex", "codex", "not changed .codex/config.toml: .codex is a symbolic link"),
        (
            ".agents",
            "devin",
            "not changed .agents/skills/diffdesk/SKILL.md: .agents is a symbolic",
        ),
        ("review", "devin", "not created review: review is a symbolic link"),
    ],
)
def test_setup_does_not_write_through_links(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    link: str,
    tool: str,
    problem: str,
) -> None:
    outside = tmp_path / "outside"
    target = outside / "file.json" if link.endswith(".json") else outside / "folder"
    if link.endswith(".json"):
        target.parent.mkdir(parents=True)
        target.write_text('{"mcpServers": {}}', encoding="utf-8")
    else:
        target.mkdir(parents=True)
    make_link(project / link, target)
    before = snapshot(outside)
    out = setup(tool, capsys=capsys, code=1)
    assert any(line.startswith(problem) for line in out), out
    assert snapshot(outside) == before
    assert not (project / ".devin").exists() and not (project / ".claude").exists()


def test_setup_dry_run_writes_nothing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = snapshot(project)
    out = setup("claude-code", "codex", "--dry-run", capsys=capsys)
    assert snapshot(project) == before and not (project / "review").exists()
    assert out == [
        "would create .mcp.json",
        "would create .claude/skills/diffdesk/SKILL.md",
        "would create .codex/config.toml",
        "would create .agents/skills/diffdesk/SKILL.md",
        "would create review (review root, as diffdesk init does)",
        "claude-code: " + setup_tools.SETUP_TOOLS["claude-code"].step,
        "codex: " + setup_tools.SETUP_TOOLS["codex"].step,
        "Then tell your agent: use diffdesk",
    ]


def test_setup_writes_a_shared_skill_once(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = setup("codex", "gemini", "cursor", "codex", capsys=capsys)
    assert out.count("created .agents/skills/diffdesk/SKILL.md") == 1
    assert not any("agents/skills" in line for line in out if line.startswith("left alone"))
    assert [line.split(":")[0] for line in out[-4:-1]] == ["codex", "gemini", "cursor"]


@pytest.mark.parametrize(
    ("found", "shown"),
    [("diffdesk.toml", "the project folder"), ("review/diffdesk.toml", "review")],
)
def test_setup_keeps_a_root_that_exists(
    project: Path, capsys: pytest.CaptureFixture[str], found: str, shown: str
) -> None:
    (project / found).parent.mkdir(exist_ok=True)
    (project / found).write_text("", encoding="utf-8")
    out = setup("devin", capsys=capsys)
    root = (project / found).parent
    assert f"left alone {shown} (review root)" in out
    assert not (root / "subjects").exists()


def test_setup_rejects_unknown_tool(project: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["setup", "notepad"])
    assert exc.value.code == 2


def test_setup_from_a_subfolder_writes_at_the_top_folder(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sub = project / "src" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    setup("claude-code", "codex", capsys=capsys, project=project)
    assert parse(project / ".mcp.json") == {"mcpServers": {"diffdesk": PLAIN}}
    assert (project / ".codex" / "config.toml").is_file()
    assert (project / ".agents" / "skills" / "diffdesk" / "SKILL.md").is_file()
    assert (project / "review" / "diffdesk.toml").is_file()
    assert [p.name for p in sub.iterdir()] == []

    before = snapshot(project)
    again = setup("claude-code", "codex", capsys=capsys, project=project)
    assert snapshot(project) == before
    assert all(line.startswith("left alone") for line in again[:5])


def test_setup_project_option(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    setup("devin", "--project", str(other), capsys=capsys, project=other)
    assert (other / ".devin" / "mcp_config.json").is_file()
    assert (other / "review" / "diffdesk.toml").is_file()
    assert sorted(p.name for p in project.iterdir()) == [".git"]

    assert main(["setup", "devin", "--project", str(tmp_path / "missing")]) == 1
    assert "Project folder not found" in capsys.readouterr().err


def test_setup_outside_git_uses_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    monkeypatch.delenv("DIFFDESK_ROOT", raising=False)
    setup("grok", "--dry-run", capsys=capsys, project=plain)
    assert list(plain.iterdir()) == []


def test_setup_creates_no_root_outside_the_project(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outside = tmp_path / "outside"
    monkeypatch.setenv("DIFFDESK_ROOT", str(outside))
    out = setup("devin", capsys=capsys)
    assert f"not created {outside} (review root outside the project folder)" in out
    assert not outside.exists() and not (project / "review").exists()


def test_setup_refuses_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    assert main(["setup", "devin", "--command", "uvx", "--project", str(home)]) == 1
    assert "home folder or a filesystem root" in capsys.readouterr().err
    assert list(home.iterdir()) == []


def test_setup_adds_a_config_file_to_a_legacy_root(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = project / "subjects" / "pkg" / "OLD-1.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"id": "OLD-1", "title": "old"}', encoding="utf-8")
    dry = setup("devin", "--dry-run", capsys=capsys)
    assert (
        "would add diffdesk.toml to the project folder (review root without diffdesk.toml)" in dry
    )
    out = setup("devin", capsys=capsys)
    assert "created diffdesk.toml" in out
    assert (project / "diffdesk.toml").is_file() and not (project / "review").exists()
    assert sorted(p.name for p in (project / "subjects").iterdir()) == ["pkg"]
