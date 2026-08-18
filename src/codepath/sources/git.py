"""Clone a repository and analyze it.

Nothing fetched here is ever imported, executed, or evaluated. codepath reads
file *text* and runs ``ast.parse`` over it — that is the whole analysis. Pointing
this at a repository you have not read is therefore safe in the way that
``pip install`` or importing the package is not, which is exactly the situation
this source exists for.

The clone itself is hardened against the parts of git that *can* run code:
the ``ext::`` transport is refused outright and disabled by config, submodules
are not recursed, and the URL is passed after ``--`` so it cannot be read as an
option.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional

from .base import ResolvedSource, Source, SourceError

CLONE_TIMEOUT = 300

_SCHEMES = ("https://", "http://", "git://", "ssh://", "file://")
_HOSTS = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "git.sr.ht")
_SCP_LIKE = re.compile(r"^[\w.-]+@[\w.-]+:[\w./~-]+$")  # git@github.com:org/repo
_SHORTHAND = re.compile(r"^[\w.-]+/[\w.-]+$")  # org/repo


def git_available() -> bool:
    return shutil.which("git") is not None


def _looks_like_archive(target: str) -> bool:
    from .archive import _is_archive_name

    return _is_archive_name(target)


def split_ref(target: str) -> tuple[str, Optional[str]]:
    """``org/repo@main`` -> ``("org/repo", "main")``.

    Only applied where an ``@`` cannot be credentials, i.e. after the last
    slash of a shorthand or a plain URL path.
    """
    head, sep, tail = target.rpartition("@")
    if not sep or "/" in tail or ":" in tail:
        return target, None
    return head, tail or None


class GitSource(Source):
    name = "git"

    def matches(self, target: str) -> bool:
        candidate, _ref = split_ref(target)
        if candidate.startswith("ext::"):
            return True  # matched so we can refuse it with a clear message
        if _looks_like_archive(candidate):
            return False  # https://…/x.tar.gz belongs to the archive source
        if candidate.startswith(_SCHEMES):
            return True
        if _SCP_LIKE.match(candidate):
            return True
        if any(candidate.startswith(host + "/") for host in _HOSTS):
            return True
        # `org/repo` is also a perfectly good relative path, so only claim it
        # when nothing of that name exists on disk
        if _SHORTHAND.match(candidate) and not Path(candidate).exists():
            return True
        return False

    def resolve(self, target: str, keep: bool = False) -> ResolvedSource:
        url, ref = split_ref(target)
        if url.startswith("ext::"):
            raise SourceError(
                "refusing an ext:: URL — that git transport executes a command"
            )
        if not git_available():
            raise SourceError("git is not installed, so remote sources are unavailable")

        if _SHORTHAND.match(url) and not url.startswith(_SCHEMES):
            url = f"https://github.com/{url}"
        elif any(url.startswith(host + "/") for host in _HOSTS):
            url = f"https://{url}"

        tmp = tempfile.TemporaryDirectory(prefix="codepath-")
        dest = Path(tmp.name) / "repo"
        cmd: List[str] = [
            "git",
            "-c", "protocol.ext.allow=never",
            "-c", "advice.detachedHead=false",
            "clone", "--depth", "1", "--quiet", "--no-recurse-submodules",
        ]
        if ref:
            cmd += ["--branch", ref]
        cmd += ["--", url, str(dest)]

        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=CLONE_TIMEOUT, check=False
            )
        except subprocess.TimeoutExpired:
            tmp.cleanup()
            raise SourceError(f"timed out cloning {url} after {CLONE_TIMEOUT}s") from None
        except OSError as exc:
            tmp.cleanup()
            raise SourceError(f"could not run git: {exc}") from None

        if proc.returncode != 0:
            tmp.cleanup()
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            reason = detail[-1] if detail else f"exit {proc.returncode}"
            raise SourceError(f"could not clone {url}: {reason}")

        meta = {"url": url}
        if ref:
            meta["ref"] = ref
        commit = _rev_parse(dest)
        if commit:
            meta["commit"] = commit

        if keep:
            kept = Path(tempfile.mkdtemp(prefix="codepath-kept-")) / "repo"
            shutil.move(str(dest), str(kept))
            tmp.cleanup()
            return ResolvedSource(path=kept, kind="git", origin=target, meta=meta)

        return ResolvedSource(
            path=dest, kind="git", origin=target, meta=meta, _cleanup=tmp
        )


def _rev_parse(repo: Path) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip()[:12] if proc.returncode == 0 else None
