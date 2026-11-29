"""The Agent Skills file that ships in the package."""

from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from diffdesk.agent import skill_path

SOURCE_TREE = Path(__file__).resolve().parents[1]
# Rules of the Agent Skills format: the name is 1 to 64 lowercase letters,
# digits and single hyphens, and the description is 1 to 1024 characters.
NAME_PATTERN = r"[a-z0-9]+(-[a-z0-9]+)*"
NAME_MAX = 64
DESCRIPTION_MAX = 1024
# Characters that may not start a plain YAML value.
YAML_INDICATORS = "-?:,[]{}#&*!|>'\"%@`"


def front_matter(text: str) -> tuple[dict[str, str], list[str]]:
    """Return the fields of the front matter and the lines of the body.

    Each field must be one line ``key: value``. `splitlines` also splits
    CRLF line endings, so a Windows checkout gives the same result.
    """
    lines = text.splitlines()
    assert lines[0] == "---"
    end = lines.index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(": ")
        assert sep and key and value, line
        fields[key] = value
    return fields, lines[end + 1 :]


def test_skill_file() -> None:
    path = skill_path()
    assert path.is_absolute() and path.is_file()
    text = path.read_text(encoding="utf-8")
    assert len(text.splitlines()) < 80
    fields, body = front_matter(text)
    assert sorted(fields) == ["description", "name"]
    assert fields["name"] == "diffdesk"
    assert re.fullmatch(NAME_PATTERN, fields["name"]) and len(fields["name"]) <= NAME_MAX
    assert 0 < len(fields["description"]) <= DESCRIPTION_MAX
    assert '"use diffdesk"' in fields["description"]
    for value in fields.values():
        # A plain YAML value ends at ": " and a comment starts at " #".
        assert ": " not in value and " #" not in value
        assert value[0] not in YAML_INDICATORS

    steps = "\n".join(body)
    for text in (
        "diffdesk init",
        "diffdesk add --commit SHA",
        "diffdesk validate",
        "diffdesk reviews --waiting",
        "--answers PACKAGE/ID",
        "diffdesk guide",
        "`project_dir`",
        "`init_review`",
        "`add_subject`",
        "`validate_subjects`",
        "`list_reviews`",
        "`get_agent_guide`",
    ):
        assert text in steps


def test_wheel_holds_skill_file(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    build = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(tmp_path), str(SOURCE_TREE)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert build.returncode == 0, build.stderr
    [wheel] = tmp_path.glob("diffdesk-*.whl")
    with zipfile.ZipFile(wheel) as archive:
        assert archive.read("diffdesk/skill/SKILL.md") == skill_path().read_bytes()
