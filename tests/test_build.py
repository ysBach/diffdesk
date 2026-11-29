"""The source distribution takes its files only from the top of the source tree."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

SOURCE_TREE = Path(__file__).resolve().parents[1]
TOP_FILES = ["pyproject.toml", "README.md", "CHANGELOG.md", "LICENSE", ".gitignore"]
TOP_FOLDERS = ["src", "tests", "vendor-src"]


def test_sdist_ignores_nested_copies(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    tree = tmp_path / "tree"
    tree.mkdir()
    for name in TOP_FILES:
        shutil.copy2(SOURCE_TREE / name, tree / name)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules")
    for name in TOP_FOLDERS:
        shutil.copytree(SOURCE_TREE / name, tree / name, ignore=ignore)
    # A nested folder like a git worktree of another branch.
    nested = tree / ".claude" / "worktrees" / "other"
    for rel in ("README.md", "tests/test_x.py", "src/diffdesk/x.py", "vendor-src/build.mjs"):
        (nested / rel).parent.mkdir(parents=True, exist_ok=True)
        (nested / rel).write_text("x\n", encoding="utf-8")

    out = tmp_path / "dist"
    build = subprocess.run(
        [uv, "build", "--sdist", "--out-dir", str(out), str(tree)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert build.returncode == 0, build.stderr
    [sdist] = out.glob("diffdesk-*.tar.gz")
    with tarfile.open(sdist) as archive:
        names = [name.split("/", 1)[1] for name in archive.getnames() if "/" in name]
    assert not [name for name in names if name.startswith(".claude")]
    for name in ("README.md", "src/diffdesk/skill/SKILL.md", "tests/test_build.py"):
        assert name in names
