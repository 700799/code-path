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
import shutil
import sys
from typing import Dict, Optional, Tuple

# Unicode picks stay inside box-drawing, geometric shapes and arrows — the
# blocks with the widest font coverage. Anything more exotic renders as a
# replacement box on plenty of real terminals, which defeats the point.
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
        # -- dense rail ------------------------------------------------
        "entry": "◆",
        "node": "◇",
        "arrow_last": "└─→ ",
        "arrow_mid": "├─→ ",
        "arrow_vert": "│   ",
        "arrow_blank": "    ",
        "leader": "_",
        "rule": "─",
        "route": "▸",
        "risk": "!",
        "dead": "✗",
        "stub": "~",
        "callout": "◀──",
        "box_h": "─",
        "box_v": "│",
        "box_tl": "┌",
        "box_tr": "┐",
        "box_bl": "└",
        "box_br": "┘",
        "card_end": "╵",
        "card_body": "│",
        "box_ml": "├",
        "box_mr": "┤",
        "arrow_call": "→",
        "arrow_eff": "⇒",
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
        # -- dense rail ------------------------------------------------
        "entry": "*",
        "node": "o",
        "arrow_last": "`-> ",
        "arrow_mid": "|-> ",
        "arrow_vert": "|   ",
        "arrow_blank": "    ",
        "leader": "_",
        "rule": "-",
        "route": ">",
        "risk": "!",
        "dead": "x",
        "stub": "~",
        "callout": "<--",
        "box_h": "-",
        "box_v": "|",
        "box_tl": "+",
        "box_tr": "+",
        "box_bl": "+",
        "box_br": "+",
        "card_end": "'",
        "card_body": "|",
        "box_ml": "+",
        "box_mr": "+",
        "arrow_call": "->",
        "arrow_eff": "=>",
    },
}

STYLES = ("hybrid", "dense", "box", "classic")

# Effect kind (from signatures.py) -> the short code shown on the rail.
# Kept to five characters so the behaviour column stays narrow.
EFFECT_CODES: Dict[str, str] = {
    "http": "HTTP",
    "llm": "LLM",
    "db": "DB",
    "cache": "CACHE",
    "cloud": "CLOUD",
    "queue": "QUEUE",
    "fs": "FS",
    "process": "PROC",
    "net": "NET",
    "crypto": "CRY",
    "env": "ENV",
    "ml": "ML",
    "api": "API",
    "io": "IO",
}

# What each code means, for the reference chart.
EFFECT_HELP: Dict[str, str] = {
    "HTTP": "outbound http request",
    "LLM": "model provider",
    "DB": "database / vector store",
    "CACHE": "redis / memcached",
    "CLOUD": "aws / gcp / azure sdk",
    "QUEUE": "celery / kafka / rabbitmq",
    "FS": "filesystem read or write",
    "PROC": "subprocess / shell",
    "NET": "socket / smtp / ssh",
    "CRY": "hashing / signing / jwt",
    "ENV": "environment / secrets",
    "ML": "local model / tensor library",
    "API": "third-party product api",
    "IO": "stdin / console",
}

FILE_WIDTH = 100
MAX_TERMINAL_WIDTH = 110


def layout_width(out_path: Optional[str] = None, fallback: int = FILE_WIDTH) -> int:
    """How wide the text report may lay itself out.

    A file gets a fixed width on purpose: the same command must produce the
    same bytes regardless of the terminal it happened to run in, or reports
    stop being diffable between machines.
    """
    if out_path:
        return fallback
    try:
        return min(shutil.get_terminal_size((fallback, 24)).columns, MAX_TERMINAL_WIDTH)
    except (OSError, ValueError):
        return fallback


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
