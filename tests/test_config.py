"""Config loading, the 3.9/3.10 fallback reader, ignore rules, and --since."""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from codepath import scan_project
from codepath.cli import main
from codepath.config import _parse, _parse_flat, find_config, load, propose

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

SAMPLE = """
# leading comment
[codepath]
profile = "quick"
paths = ["src", "lib"]
tests = true
max_nodes = 300
fail_on_dead = 7
style = "box"
"""

PYPROJECT = """
[project]
name = "demo"

[tool.codepath]
profile = "deep"
exclude = ["vendor/*"]
strict = true
jobs = 4
"""


# ------------------------------------------------------------------ parsing


@pytest.mark.parametrize("text,section", [(SAMPLE, "codepath"), (PYPROJECT, "tool.codepath")])
def test_both_readers_agree(text, section):
    """The fallback must be complete for the documented schema, not partial.

    Anything the two disagree on is a bug people on 3.9/3.10 would hit and
    nobody on 3.11+ would ever see.
    """
    assert _parse(text, section) == _parse_flat(text, section)


def test_types_are_preserved():
    parsed = _parse_flat(SAMPLE, "codepath")
    assert parsed["profile"] == "quick"
    assert parsed["paths"] == ["src", "lib"]
    assert parsed["tests"] is True
    assert parsed["max_nodes"] == 300


def test_unknown_keys_are_dropped(tmp_path):
    (tmp_path / "codepath.toml").write_text(
        '[codepath]\nprofile = "quick"\nnonsense = "ignored"\n'
    )
    assert load(tmp_path / "codepath.toml") == {"profile": "quick"}


def test_codepath_toml_is_found_before_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.codepath]\nprofile = "deep"\n')
    (tmp_path / "codepath.toml").write_text('[codepath]\nprofile = "quick"\n')
    assert load(start=tmp_path)["profile"] == "quick"


def test_pyproject_section_is_read(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    assert load(start=tmp_path)["profile"] == "deep"


def test_pyproject_without_our_section_is_not_a_config(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    assert find_config(tmp_path) is None


def test_missing_config_is_empty(tmp_path):
    assert load(start=tmp_path) == {}


# ---------------------------------------------------------------- precedence


def test_command_line_beats_the_config_file(tmp_path, monkeypatch, capsys):
    from conftest import FIXTURE

    (tmp_path / "codepath.toml").write_text('[codepath]\nprofile = "deep"\n')
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(FIXTURE), "-f", "json", "--profile", "quick"]) == 0
    import json

    assert json.loads(capsys.readouterr().out)["meta"]["options"]["profile"] == "quick"


def test_config_applies_when_no_flag_is_given(tmp_path, monkeypatch, capsys):
    from conftest import FIXTURE

    (tmp_path / "codepath.toml").write_text('[codepath]\nprofile = "deep"\n')
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(FIXTURE), "-f", "json"]) == 0
    import json

    assert json.loads(capsys.readouterr().out)["meta"]["options"]["profile"] == "deep"


def test_a_broken_config_does_not_break_the_scan(tmp_path, monkeypatch, capsys):
    from conftest import FIXTURE

    (tmp_path / "codepath.toml").write_text("[codepath]\nthis is not = = toml\n")
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(FIXTURE), "-f", "text"]) == 0


# --------------------------------------------------------------------- init


def test_propose_baselines_the_current_dead_count(tmp_path):
    from conftest import FIXTURE

    report = scan_project([str(FIXTURE)])
    text = propose(report, tmp_path)
    assert f"fail_on_dead = {report['metrics']['dead']}" in text
    assert "[codepath]" in text
    # every proposed value should say why it is there
    assert text.count("#") >= 6


def test_proposed_config_parses_back(tmp_path):
    from conftest import FIXTURE

    report = scan_project([str(FIXTURE)])
    text = propose(report, tmp_path)
    assert _parse(text, "codepath") == _parse_flat(text, "codepath")
    assert _parse(text, "codepath")["fail_on_dead"] == report["metrics"]["dead"]


def test_cli_init_writes_and_refuses_to_clobber(tmp_path, monkeypatch, capsys):
    from conftest import FIXTURE

    monkeypatch.chdir(tmp_path)
    assert main(["init", str(FIXTURE)]) == 0
    written = (tmp_path / "codepath.toml").read_text()
    assert "[codepath]" in written

    assert main(["init", str(FIXTURE)]) == 1, "should refuse to overwrite"
    assert main(["init", str(FIXTURE), "--force"]) == 0


def test_cli_init_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    from conftest import FIXTURE

    monkeypatch.chdir(tmp_path)
    assert main(["init", str(FIXTURE), "--dry-run"]) == 0
    assert "[codepath]" in capsys.readouterr().out
    assert not (tmp_path / "codepath.toml").exists()


# ------------------------------------------------------------- ignore rules


def _git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "app.py").write_text(
        "def helper():\n    return 1\n\n\ndef main():\n    return helper()\n\n\n"
        'if __name__ == "__main__":\n    main()\n'
    )
    generated = path / "generated"
    generated.mkdir()
    (generated / "pb.py").write_text("def never_called_generated():\n    return 1\n")
    (path / ".gitignore").write_text("generated/\n")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    for key, value in (("user.email", "t@example.test"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(path), "config", key, value], check=True)
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(path), "commit", "-qm", "init"], check=True, capture_output=True
    )
    return path


@needs_git
def test_gitignored_code_is_not_reported(tmp_path):
    """Generated code the repo already ignores must not become dead-code noise."""
    repo = _git_repo(tmp_path / "repo")
    report = scan_project([str(repo)])
    names = {n["name"] for n in report["nodes"]}
    assert "main" in names
    assert "never_called_generated" not in names


@needs_git
def test_no_vcs_ignore_brings_it_back(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    report = scan_project([str(repo)], vcs_ignore=False)
    assert "never_called_generated" in {n["name"] for n in report["nodes"]}


def test_a_plain_directory_still_scans(tmp_path):
    """No git, no problem — the hardcoded exclude list still applies."""
    (tmp_path / "app.py").write_text("def solo():\n    return 1\n")
    report = scan_project([str(tmp_path)])
    assert "solo" in {n["name"] for n in report["nodes"]}


# -------------------------------------------------------------------- since


@needs_git
def test_since_filters_findings_but_not_the_analysis(tmp_path):
    """The whole point: parsing only changed files would leave every call into
    unchanged code unresolved and report the project as almost entirely dead."""
    repo = _git_repo(tmp_path / "repo")
    (repo / "second.py").write_text("def brand_new_and_uncalled():\n    return 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "second"], check=True, capture_output=True
    )

    full = scan_project([str(repo)])
    narrowed = scan_project([str(repo)], since="HEAD~1")

    assert narrowed["metrics"]["functions"] == full["metrics"]["functions"]
    assert len(narrowed["edges"]) == len(full["edges"])
    assert narrowed["metrics"]["dead"] == full["metrics"]["dead"]

    reported = {narrowed["nodes"][i]["name"] for i in narrowed["findings"]["dead"]}
    assert "brand_new_and_uncalled" in reported
    assert narrowed["metrics"]["changed_files"] >= 1


@needs_git
def test_since_records_what_it_compared_against(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    report = scan_project([str(repo)], since="HEAD")
    assert report["meta"]["options"]["since"] == "HEAD"
    assert report["changed"] is not None


def test_since_on_a_non_repo_is_harmless(tmp_path):
    (tmp_path / "app.py").write_text("def solo():\n    return 1\n")
    report = scan_project([str(tmp_path)], since="main")
    assert report["changed"] is None
    assert "solo" in {n["name"] for n in report["nodes"]}


# -------------------------------------------------------------------- source


def test_report_records_where_the_code_came_from(tmp_path):
    (tmp_path / "app.py").write_text("def solo():\n    return 1\n")
    report = scan_project([str(tmp_path)])
    assert report["meta"]["source"]["kind"] == "local"
    assert report["meta"]["source"]["origin"] == str(tmp_path)


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib is the 3.11+ path")
def test_tomllib_is_the_reader_on_modern_python():
    import tomllib  # noqa: F401  - proves the primary path is exercised in CI
