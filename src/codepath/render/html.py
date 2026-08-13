"""Self-contained HTML report.

Everything — stylesheet, script, data — is inlined, so the file works from
``file://``, inside an artifact host, or attached to a PR comment with no network
access and no build step.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

ASSETS = Path(__file__).parent / "assets"


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


def _safe_json(payload: Dict[str, object]) -> str:
    """Embed JSON in a <script> without letting a string close the tag."""
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def _chips(payload: Dict[str, object]) -> str:
    meta: Dict[str, object] = payload["meta"]  # type: ignore[assignment]
    metrics: Dict[str, object] = payload["metrics"]  # type: ignore[assignment]
    opts: Dict[str, object] = meta["options"]  # type: ignore[index]
    items = [
        f"{meta['files']} files",
        f"{metrics['loc']:,} lines",
        f"{metrics['functions']} functions",
        f"profile: {opts['profile']}",
    ]
    if opts.get("focus"):
        items.append(f"focus: {opts['focus']}")
    if opts.get("only"):
        items.append(f"only: {opts['only']}")
    if opts.get("include_tests"):
        items.append("tests included")
    if meta.get("truncated"):
        items.append(f"{meta['dropped_nodes']} nodes trimmed")
    items.append(str(meta["generated"])[:16].replace("T", " "))
    return "".join(f'<span class="chip">{_esc(x)}</span>' for x in items)


def _esc(text: object) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render(payload: Dict[str, object], title: str = "") -> str:
    meta: Dict[str, object] = payload["meta"]  # type: ignore[assignment]
    root = str(meta["root"])
    short_root = root if len(root) <= 64 else "…" + root[-63:]
    html = _asset("template.html")
    return (
        html.replace("__CSS__", _asset("report.css"))
        .replace("__JS__", _asset("report.js"))
        .replace("__TITLE__", _esc(title or f"codepath · {Path(root).name}"))
        .replace("__ROOT_FULL__", _esc(root))
        .replace("__ROOT__", _esc(short_root))
        .replace("__CHIPS__", _chips(payload))
        .replace("__DATA__", _safe_json(payload))
    )


def write(payload: Dict[str, object], out_path: str, title: str = "") -> str:
    text = render(payload, title=title)
    path = Path(out_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path.resolve())
