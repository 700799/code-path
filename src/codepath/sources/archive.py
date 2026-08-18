"""Unpack a zip or tarball and analyze what is inside.

Archives are the classic path-traversal vector: a member named
``../../.bashrc`` or ``/etc/cron.d/x`` writes outside the directory you thought
you were extracting into. Every member is checked before anything is written,
and a bad archive is refused whole rather than partially extracted.
"""

from __future__ import annotations

import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import List

from .base import ResolvedSource, Source, SourceError

SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz")
FETCH_TIMEOUT = 120
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024


def _is_archive_name(name: str) -> bool:
    low = name.lower().split("?", 1)[0]
    return low.endswith(SUFFIXES)


def _unsafe(member: str) -> bool:
    """Reject absolute paths, drive letters, and any traversal above the root."""
    if not member or member.startswith(("/", "\\")):
        return True
    if len(member) > 1 and member[1] == ":":
        return True
    parts = Path(member.replace("\\", "/")).parts
    return ".." in parts


class ArchiveSource(Source):
    name = "archive"

    def matches(self, target: str) -> bool:
        if not _is_archive_name(target):
            return False
        return target.startswith(("http://", "https://")) or Path(target).exists()

    def resolve(self, target: str, keep: bool = False) -> ResolvedSource:
        tmp = tempfile.TemporaryDirectory(prefix="codepath-")
        root = Path(tmp.name) / "unpacked"
        root.mkdir(parents=True)
        meta = {}

        try:
            if target.startswith(("http://", "https://")):
                local = Path(tmp.name) / Path(target.split("?", 1)[0]).name
                _download(target, local)
                meta["url"] = target
                archive = local
            else:
                archive = Path(target).expanduser().resolve()
                if not archive.exists():
                    raise SourceError(f"no such archive: {target}")

            _extract(archive, root)
        except SourceError:
            tmp.cleanup()
            raise
        except Exception as exc:
            tmp.cleanup()
            raise SourceError(f"could not unpack {target}: {exc}") from None

        # archives usually wrap everything in one top directory; step into it so
        # module names do not all gain a `repo-main.` prefix
        entries = [p for p in root.iterdir() if not p.name.startswith(".")]
        path = entries[0] if len(entries) == 1 and entries[0].is_dir() else root

        return ResolvedSource(
            path=path, kind="archive", origin=target, meta=meta,
            _cleanup=None if keep else tmp,
        )


def _download(url: str, dest: Path) -> None:
    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as response:  # noqa: S310
            data = response.read(MAX_ARCHIVE_BYTES + 1)
    except Exception as exc:
        raise SourceError(f"could not download {url}: {exc}") from None
    if len(data) > MAX_ARCHIVE_BYTES:
        raise SourceError(f"archive is larger than {MAX_ARCHIVE_BYTES // 1024 // 1024} MB")
    dest.write_bytes(data)


def _extract(archive: Path, root: Path) -> None:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            _check_members([info.filename for info in zf.infolist()], archive)
            zf.extractall(root)
        return
    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tf:
            members = tf.getmembers()
            _check_members([m.name for m in members], archive)
            for m in members:
                if m.issym() or m.islnk():
                    raise SourceError(
                        f"refusing {archive.name}: it contains links, which can "
                        "point outside the extracted directory"
                    )
            tf.extractall(root)
        return
    raise SourceError(f"{archive.name} is not a zip or tar archive")


def _check_members(names: List[str], archive: Path) -> None:
    bad = [n for n in names if _unsafe(n)]
    if bad:
        raise SourceError(
            f"refusing {archive.name}: {len(bad)} member(s) would write outside "
            f"the extraction directory, starting with {bad[0]!r}"
        )
