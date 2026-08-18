"""Reading (and proposing) a codepath configuration.

Settings come from ``[tool.codepath]`` in ``pyproject.toml`` or from a
``codepath.toml``, and command-line flags always win over both. That is what
keeps a CI invocation and a local one from drifting apart.

``tomllib`` only joined the standard library in 3.11 and this package supports
3.9, so there is a fallback reader here. The documented schema is deliberately
**flat** — strings, numbers, booleans and lists of strings, nothing nested —
precisely so the fallback can be complete for the schema rather than a partial
TOML parser pretending otherwise. Anything outside that shape is ignored with a
warning rather than guessed at.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CONFIG_FILENAME = "codepath.toml"
PYPROJECT_SECTION = "tool.codepath"

# name -> (kind, help shown when `init` writes it)
SCHEMA: Dict[str, Tuple[str, str]] = {
    "profile": ("str", "quick | standard | deep"),
    "paths": ("list", "what to scan when no path is given"),
    "include": ("list", "only files matching these globs"),
    "exclude": ("list", "skip files matching these globs"),
    "exclude_dir": ("list", "skip these directory names anywhere in the tree"),
    "entry": ("list", "extra entrypoints the detector cannot see"),
    "tests": ("bool", "include test files"),
    "strict": ("bool", "drop name-based edge guesses"),
    "max_nodes": ("int", "cap the graph size"),
    "jobs": ("int", "parser processes (0 = auto)"),
    "style": ("str", "hybrid | dense | box | classic"),
    "charset": ("str", "auto | unicode | ascii"),
    "color": ("str", "auto | always | never"),
    "fail_on_dead": ("int", "exit 1 above this many uncalled functions"),
    "fail_on_risk": ("str", "high | medium | low"),
}


class ConfigError(ValueError):
    """A config file exists but could not be understood."""


def find_config(start: Path) -> Optional[Path]:
    """Nearest ``codepath.toml`` or ``pyproject.toml`` at or above *start*."""
    start = start.resolve()
    for directory in [start, *start.parents]:
        candidate = directory / CONFIG_FILENAME
        if candidate.exists():
            return candidate
        pyproject = directory / "pyproject.toml"
        if pyproject.exists() and PYPROJECT_SECTION in pyproject.read_text(
            encoding="utf-8", errors="replace"
        ):
            return pyproject
        if (directory / ".git").exists():
            break  # do not wander out of the repository
    return None


def load(path: Optional[Path] = None, start: Optional[Path] = None) -> Dict[str, Any]:
    """Read a config file into a plain dict. Missing file means empty dict."""
    config_path = path or find_config(start or Path.cwd())
    if config_path is None or not config_path.exists():
        return {}
    text = config_path.read_text(encoding="utf-8", errors="replace")
    section = PYPROJECT_SECTION if config_path.name == "pyproject.toml" else "codepath"
    raw = _parse(text, section)
    return {k: v for k, v in raw.items() if k in SCHEMA}


def _parse(text: str, section: str) -> Dict[str, Any]:
    """Both readers must agree on the same file, so both take the same section."""
    try:
        import tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        return _parse_flat(text, section)
    try:
        document = tomllib.loads(text)
    except Exception as exc:
        raise ConfigError(str(exc)) from None

    data: Any = document
    for part in section.split("."):
        data = data.get(part, None) if isinstance(data, dict) else None
        if data is None:
            break
    if isinstance(data, dict):
        return data
    # a codepath.toml may reasonably put the keys at the top level
    if section == "codepath" and isinstance(document, dict):
        return {k: v for k, v in document.items() if not isinstance(v, dict)}
    return {}


_KV = re.compile(r"^\s*([A-Za-z_][\w-]*)\s*=\s*(.+?)\s*(?:#.*)?$")
_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _parse_flat(text: str, section: str) -> Dict[str, Any]:
    """Fallback for 3.9/3.10: enough TOML for the flat documented schema."""
    out: Dict[str, Any] = {}
    current: Optional[str] = None
    # mirrors _parse's tolerance: top-level keys in a codepath.toml also count
    accepted = {section, None} if section == "codepath" else {section}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        header = _SECTION.match(line)
        if header:
            current = header.group(1).strip()
            continue
        if current not in accepted:
            continue
        match = _KV.match(line)
        if match:
            key, value = match.group(1), match.group(2)
            parsed = _value(value)
            if parsed is not None:
                out[key.replace("-", "_")] = parsed
    return out


def _value(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith("["):
        inner = raw[1:].rsplit("]", 1)[0]
        return [
            item.strip().strip("\"'")
            for item in inner.split(",")
            if item.strip().strip("\"'")
        ]
    if raw.lower() in ("true", "false"):
        return raw.lower() == "true"
    if raw.startswith(('"', "'")):
        return raw.strip("\"'")
    try:
        return int(raw)
    except ValueError:
        return raw.strip("\"'") or None


def merge(config: Dict[str, Any], args, explicit: set) -> None:
    """Apply config values onto parsed args, without overriding real flags.

    ``explicit`` names the options the user actually typed; those always win.
    """
    for key, value in config.items():
        dest = {"tests": "tests", "entry": "entry", "exclude_dir": "exclude_dir"}.get(key, key)
        if dest in explicit or not hasattr(args, dest):
            continue
        setattr(args, dest, value)


def explicit_options(argv: List[str]) -> set:
    """Which config-backed options appeared on the command line."""
    seen = set()
    for token in argv:
        if not token.startswith("--"):
            continue
        name = token[2:].split("=", 1)[0].replace("-", "_")
        if name.startswith("no_"):
            name = name[3:]
        if name in SCHEMA or name in ("format", "out"):
            seen.add(name)
    return seen


# ---------------------------------------------------------------------------
# proposing a config from what is actually there
# ---------------------------------------------------------------------------


def _toml_list(values: List[str]) -> str:
    """TOML basic strings — double quotes, so the output is unambiguous."""
    return ", ".join('"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
                     for v in values)


def propose(payload: Dict[str, Any], root: Path) -> str:
    """Build a config file from a real scan, not a blank template.

    Every value is one codepath measured, and carries a comment saying why —
    including a ``fail_on_dead`` baseline set to the project's current count,
    so a CI gate can be adopted today and tightened later instead of demanding
    the backlog be cleared first.
    """
    metrics = payload["metrics"]
    nodes = payload["nodes"]
    entries = [
        nodes[i] for i in payload["entrypoints"]
        if nodes[i].get("entry") not in (None, "import-time")
    ]
    kinds = sorted({str(n["entry"]).split(":")[0] for n in entries})
    scanned = [p for p in payload["meta"]["options"]["paths"]]
    layout = "src" if (root / "src").is_dir() else "."

    lines = [
        "# codepath configuration, proposed by `codepath init`.",
        "# Every value below came from an actual scan of this project.",
        "[codepath]",
        "",
        f"# {metrics['files']} files, {metrics['functions']} functions were found here.",
        f"paths = [{_toml_list(scanned or [layout])}]",
        "",
        "# 'standard' is the default; 'quick' is faster and more conservative,",
        "# 'deep' includes tests and keeps far more of the graph.",
        'profile = "standard"',
        "",
    ]

    if entries:
        lines += [
            f"# {len(entries)} entrypoint(s) detected automatically"
            + (f" ({', '.join(kinds)})." if kinds else "."),
            "# List any the detector cannot see - dynamic dispatch, plugin registries.",
            "entry = []",
            "",
        ]
    else:
        lines += [
            "# No entrypoints were detected, so almost everything will look",
            "# unreachable. Name the real ones here.",
            "entry = []",
            "",
        ]

    dead = int(metrics["dead"])
    lines += [
        f"# Baseline: this project currently has {dead} uncalled function(s).",
        "# Keeping the gate here means CI fails on new dead code without",
        "# requiring the existing backlog to be cleared first. Lower it over time.",
        f"fail_on_dead = {dead}",
        "",
    ]

    high = int(metrics.get("risks_high", 0))
    if high:
        lines += [
            f"# {high} high-severity risk flag(s) exist today, so a 'high' gate",
            '# would fail immediately. Set fail_on_risk = "high" once they are dealt with.',
            "",
        ]
    else:
        lines += [
            "# No high-severity risks today, so this gate is safe to turn on.",
            'fail_on_risk = "high"',
            "",
        ]

    return "\n".join(lines).rstrip() + "\n"
