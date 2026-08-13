"""Deciding what glyphs and color a text render should use.

The renderers themselves (``render.text``) stay destination-blind: given an
explicit ``color``/``charset``, they just render. Figuring out the *right*
value for a given invocation — screen vs. file, tty vs. pipe, UTF-8 vs. not —
is this module's job, called once from the CLI before a renderer runs.

The ASCII glyph set intentionally matches the ``tree(1)`` command's own
``--charset ascii`` convention (``|-- ``, `` `-- ``, ``|   ``) rather than
inventing new punctuation — it is a well-tested, widely recognised choice.
"""

from __future__ import annotations

import os
import sys
from typing import Optional, Tuple

GLYPHS = {
    "unicode": {
        "bar_full": "█",
        "bar_empty": "░",
        "branch_last": "└─ ",
        "branch_mid": "├─ ",
        "vert": "│  ",
        "blank": "   ",
        "repeat": "↺",
        "ellipsis": "…",
        "dot": "·",
    },
    "ascii": {
        "bar_full": "#",
        "bar_empty": "-",
        "branch_last": "`-- ",
        "branch_mid": "|-- ",
        "vert": "|   ",
        "blank": "    ",
        "repeat": "(*)",
        "ellipsis": "...",
        "dot": "-",
    },
}


def _stdout_is_tty(stream=None) -> bool:
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty()


def _stdout_is_utf8(stream=None) -> bool:
    stream = stream or sys.stdout
    encoding = getattr(stream, "encoding", None) or ""
    return "utf" in encoding.lower()


def detect_color(explicit: Optional[bool], out_path: Optional[str], stream=None) -> bool:
    """True if ANSI color codes should be emitted."""
    if explicit is not None:
        return explicit
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    if out_path:  # writing to a file: never color unless asked
        return False
    return _stdout_is_tty(stream)


def detect_charset(explicit: Optional[str], out_path: Optional[str], stream=None) -> str:
    """"unicode" or "ascii" — which glyph table a render should use."""
    if explicit and explicit != "auto":
        return explicit
    if out_path:  # a saved file must be safe to paste anywhere by default
        return "ascii"
    if _stdout_is_tty(stream) and _stdout_is_utf8(stream):
        return "unicode"
    return "ascii"


def resolve_display(
    color_arg: Optional[str],
    charset_arg: Optional[str],
    out_path: Optional[str],
    stream=None,
) -> Tuple[bool, str]:
    """Turn CLI-style ``--color``/``--charset`` choices into resolved values.

    ``color_arg``/``charset_arg`` are the raw ``auto|always|never`` and
    ``auto|unicode|ascii`` strings from argparse (or ``None``); "auto" and
    ``None`` both mean "figure it out."
    """
    color_explicit = {"always": True, "never": False}.get(color_arg or "auto")
    charset_explicit = None if (charset_arg or "auto") == "auto" else charset_arg
    color = detect_color(color_explicit, out_path, stream)
    charset = detect_charset(charset_explicit, out_path, stream)
    return color, charset
