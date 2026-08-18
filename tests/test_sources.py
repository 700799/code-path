"""Where code comes from: dispatch, safety, and the parse-only guarantee.

The safety tests here matter more than the happy paths. This is the part of
codepath that touches things a person has not read yet.
"""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import zipfile

import pytest

from codepath import scan_project, sources
from codepath.sources import SourceError

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _repo(path):
    """A tiny real git repository."""
    path.mkdir(parents=True, exist_ok=True)
    (path / "app.py").write_text(
        "def helper():\n    return 1\n\n\ndef main():\n    return helper()\n\n\n"
        'if __name__ == "__main__":\n    main()\n'
    )
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    for key, value in (("user.email", "t@example.test"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(path), "config", key, value], check=True)
    subprocess.run(["git", "-C", str(path), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(path), "commit", "-qm", "init"], check=True,
        capture_output=True,
    )
    return path


# ------------------------------------------------------------------ dispatch


@pytest.mark.parametrize(
    "target,expected",
    [
        ("src", "local"),
        (".", "local"),
        ("https://github.com/psf/requests", "git"),
        ("git@github.com:org/repo", "git"),
        ("github.com/org/repo", "git"),
        ("org/repo", "git"),
        ("org/repo@v1.2", "git"),
        ("https://example.test/x.tar.gz", "archive"),
        ("https://github.com/o/r/archive/main.zip", "archive"),
    ],
)
def test_dispatch(target, expected):
    source = sources.get_source(target)
    assert source is not None and source.name == expected


def test_a_real_path_beats_the_org_repo_shorthand(tmp_path, monkeypatch):
    """`src/codepath` is both a valid path and a valid `org/repo` string."""
    (tmp_path / "org").mkdir()
    (tmp_path / "org" / "repo").mkdir()
    monkeypatch.chdir(tmp_path)
    assert sources.get_source("org/repo").name == "local"


def test_missing_path_is_a_clear_error():
    with pytest.raises(SourceError, match="no such file or directory"):
        sources.resolve_target("does/not/exist/anywhere")


# -------------------------------------------------------------------- safety


def test_ext_transport_is_refused():
    """git's ext:: transport runs a command; it must never be cloned."""
    with pytest.raises(SourceError, match="executes a command"):
        sources.resolve_target("ext::sh -c whoami")


def test_zip_path_traversal_is_refused(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("ok.py", "x = 1\n")
        zf.writestr("../escape.py", "x = 2\n")
    with pytest.raises(SourceError, match="outside the extraction directory"):
        sources.resolve_target(str(archive))
    assert not (tmp_path.parent / "escape.py").exists()


def test_absolute_member_is_refused(tmp_path):
    archive = tmp_path / "abs.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("/etc/passwd", "x = 1\n")
    with pytest.raises(SourceError, match="outside the extraction directory"):
        sources.resolve_target(str(archive))


def test_tar_with_links_is_refused(tmp_path):
    """A symlink member can point anywhere once extracted."""
    payload = tmp_path / "ok.py"
    payload.write_text("x = 1\n")
    link = tmp_path / "link"
    link.symlink_to("/etc/passwd")
    archive = tmp_path / "evil.tar"
    with tarfile.open(archive, "w") as tf:
        tf.add(payload, arcname="ok.py")
        tf.add(link, arcname="link")
    with pytest.raises(SourceError, match="links"):
        sources.resolve_target(str(archive))


def test_scanning_never_executes_the_code(tmp_path):
    """The guarantee that makes it safe to point this at a stranger's repo.

    codepath reads text and runs ast.parse over it. If it ever imported or
    executed what it scanned, this module would raise and leave a marker.
    """
    marker = tmp_path / "SIDE_EFFECT_HAPPENED"
    (tmp_path / "hostile.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed')\n"
        "raise RuntimeError('module level code ran')\n\n\n"
        "def main():\n    return 1\n"
    )
    report = scan_project([str(tmp_path)])
    assert not marker.exists(), "scanning executed the file it was reading"
    assert any(n["name"] == "main" for n in report["nodes"])


# ----------------------------------------------------------------------- git


@needs_git
def test_clone_and_scan_a_real_repo(tmp_path):
    origin = _repo(tmp_path / "origin")
    resolved = sources.resolve_target(f"file://{origin}")
    try:
        assert resolved.kind == "git"
        assert resolved.meta["commit"]
        assert (resolved.path / "app.py").exists()
        report = scan_project([str(resolved.path)])
        assert {n["name"] for n in report["nodes"]} >= {"main", "helper"}
    finally:
        resolved.release()


@needs_git
def test_temporary_clone_is_removed_on_release(tmp_path):
    origin = _repo(tmp_path / "origin")
    resolved = sources.resolve_target(f"file://{origin}")
    path = resolved.path
    assert path.exists()
    resolved.release()
    assert not path.exists()


@needs_git
def test_keep_leaves_the_clone_behind(tmp_path):
    origin = _repo(tmp_path / "origin")
    resolved = sources.resolve_target(f"file://{origin}", keep=True)
    path = resolved.path
    resolved.release()
    assert path.exists(), "--keep should survive release"
    shutil.rmtree(path.parent, ignore_errors=True)


@needs_git
def test_clone_failure_reports_why(tmp_path):
    with pytest.raises(SourceError, match="could not clone"):
        sources.resolve_target(f"file://{tmp_path / 'not-a-repo'}")


# ------------------------------------------------------------------ registry


def test_a_custom_source_can_be_registered(tmp_path):
    from codepath.sources.base import ResolvedSource, Source

    (tmp_path / "mod.py").write_text("def only_here():\n    return 1\n")

    class MemoSource(Source):
        name = "memo"

        def matches(self, target):
            return target.startswith("memo:")

        def resolve(self, target, keep=False):
            return ResolvedSource(path=tmp_path, kind="memo", origin=target)

    sources.register(MemoSource())
    try:
        assert sources.get_source("memo:anything").name == "memo"
        report = scan_project(["memo:anything"])
        assert any(n["name"] == "only_here" for n in report["nodes"])
        assert report["meta"]["source"]["kind"] == "memo"
    finally:
        sources.unregister("memo")
    assert sources.get_source("memo:anything").name == "local"
