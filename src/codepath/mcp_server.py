"""A minimal MCP server over stdio, implemented on the standard library.

Speaks newline-delimited JSON-RPC 2.0, which is what the MCP stdio transport
uses, so no extra dependency is needed to plug this into Claude Code:

    claude mcp add codepath -- codepath mcp
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

from . import __version__

PROTOCOL_VERSION = "2024-11-05"

_CACHE: Dict[Tuple, Dict[str, object]] = {}

_SCOPE_PROPS = {
    "path": {"type": "string", "description": "Directory or file to analyze. Defaults to '.'."},
    "profile": {
        "type": "string",
        "enum": ["quick", "standard", "deep"],
        "description": "How much to keep. 'quick' is fastest and smallest.",
    },
    "include_tests": {"type": "boolean", "description": "Include test files."},
    "refresh": {"type": "boolean", "description": "Ignore the cached analysis and rescan."},
}


def _payload(args: Dict[str, Any]) -> Dict[str, object]:
    from .analyze import ScanOptions, scan
    from .report import build_payload

    path = args.get("path") or "."
    profile = args.get("profile") or "standard"
    tests = bool(args.get("include_tests"))
    key = (path, profile, tests)
    if args.get("refresh"):
        _CACHE.pop(key, None)
    if key not in _CACHE:
        _CACHE[key] = build_payload(
            scan(ScanOptions(paths=[path], profile=profile, include_tests=tests))
        )
    return _CACHE[key]


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


def tool_overview(args: Dict[str, Any]) -> str:
    from .render.markdown import render

    payload = _payload(args)
    return render(payload, budget_tokens=args.get("budget") or 2500, include_diagram=True)


def tool_dead_code(args: Dict[str, Any]) -> str:
    payload = _payload(args)
    nodes = payload["nodes"]
    wanted = args.get("confidence")
    allowed = {
        "certain": {"certain"},
        "likely": {"certain", "likely"},
        "maybe": {"certain", "likely", "maybe"},
    }.get(wanted or "maybe", {"certain", "likely", "maybe"})
    rows = [nodes[i] for i in payload["findings"]["dead"] if nodes[i].get("dead") in allowed]
    limit = int(args.get("limit") or 60)
    if not rows:
        return "No uncalled functions matched."
    out = [f"{len(rows)} uncalled function(s). Confidence is about how sure we are "
           "that nothing outside the project calls it.\n"]
    out.append("| confidence | function | lines | location | why |")
    out.append("|---|---|---|---|---|")
    for n in rows[:limit]:
        out.append(
            f"| {n.get('dead')} | `{n['module']}.{n.get('qual')}` | {n['loc']} | "
            f"{n['file']}:{n['line']} | {n.get('why', '')} |"
        )
    if len(rows) > limit:
        out.append(f"| … | {len(rows) - limit} more | | | |")
    islands = payload["findings"]["islands"]
    if islands:
        out.append(f"\n{len(islands)} dead cluster(s) — groups that only call each other:\n")
        for cluster in islands[:8]:
            names = ", ".join(f"`{nodes[i]['name']}`" for i in cluster[:8])
            out.append(f"- {len(cluster)} functions in `{nodes[cluster[0]]['module']}`: {names}")
    return "\n".join(out)


def tool_trace(args: Dict[str, Any]) -> str:
    from .render.markdown import render_trace
    from .report import find_node

    payload = _payload(args)
    symbol = args.get("symbol") or ""
    idx = find_node(payload, symbol)
    if idx is None:
        near = [
            f"{n['module']}.{n.get('qual')}"
            for n in payload["nodes"]
            if symbol.lower()[:4] and symbol.lower()[:4] in str(n["name"]).lower()
        ][:12]
        hint = ("\n\nClosest names: " + ", ".join(near)) if near else ""
        return f"No function matching {symbol!r}.{hint}"
    return render_trace(payload, idx, max_depth=int(args.get("depth") or 4))


def tool_api_calls(args: Dict[str, Any]) -> str:
    payload = _payload(args)
    nodes = payload["nodes"]
    kind_filter = args.get("kind")
    out: List[str] = []

    routes = [(n, r) for n in nodes for r in (n.get("routes") or [])]
    if routes:
        out.append("## Inbound surface\n")
        out.append("| method | path | handler | at |")
        out.append("|---|---|---|---|")
        for n, r in routes[:80]:
            out.append(
                f"| {r['m']} | `{r['p']}` | `{n['module']}.{n.get('qual')}` | {n['file']}:{r['ln']} |"
            )
        out.append("")

    by_provider: Dict[str, List[str]] = {}
    total = 0
    for n in nodes:
        for e in n.get("eff", []) or []:
            if kind_filter and e["k"] != kind_filter:
                continue
            total += 1
            by_provider.setdefault(str(e["p"]), []).append(
                f"- `{e['l']}`{' → ' + str(e['t']) if e.get('t') else ''} "
                f"— from `{n['module']}.{n.get('qual')}` at {n['file']}:{e['ln']}"
            )
    if not by_provider:
        out.append("No external calls detected.")
    else:
        out.append(f"## Outbound calls ({total})\n")
        for provider in sorted(by_provider, key=lambda k: -len(by_provider[k])):
            rows = by_provider[provider]
            out.append(f"**{provider}** — {len(rows)} call site(s)")
            out.extend(rows[:20])
            if len(rows) > 20:
                out.append(f"- … {len(rows) - 20} more")
            out.append("")
    return "\n".join(out)


def tool_find(args: Dict[str, Any]) -> str:
    from .report import find_node

    payload = _payload(args)
    nodes = payload["nodes"]
    symbol = args.get("symbol") or ""
    idx = find_node(payload, symbol)
    if idx is None:
        return f"No function matching {symbol!r}."
    n = nodes[idx]
    adj_in: List[int] = []
    adj_out: List[int] = []
    for row in payload["edges"]:
        if row[1] == idx:
            adj_in.append(int(row[0]))
        if row[0] == idx:
            adj_out.append(int(row[1]))

    def name(i: int) -> str:
        return f"`{nodes[i]['module']}.{nodes[i].get('qual')}` ({nodes[i]['file']}:{nodes[i]['line']})"

    out = [f"# {n['module']}.{n.get('qual')}", "", f"{n['file']}:{n['line']}"]
    if n.get("sig"):
        out.append(f"\n```python\n{n['sig']}\n```")
    if n.get("doc"):
        out.append(f"\n> {n['doc']}")
    facts = [
        f"complexity {n['cx']}", f"{n['loc']} lines",
        f"called by {n['fanin']}", f"calls {n['fanout']}",
    ]
    if n.get("entry"):
        facts.append(f"entrypoint ({n['entry']})")
    if n.get("dead"):
        facts.append(f"uncalled ({n['dead']}: {n.get('why', '')})")
    if n.get("depth") is not None:
        facts.append(f"{n['depth']} hops from an entrypoint")
    out.append("\n" + " · ".join(facts))
    if n.get("eff"):
        out.append("\n**External calls:** " + ", ".join(
            f"{e['k']} `{e['l']}` (line {e['ln']})" for e in n["eff"][:12]
        ))
    if adj_in:
        out.append("\n**Callers:**")
        out.extend(f"- {name(i)}" for i in sorted(set(adj_in))[:25])
    else:
        out.append("\n**Callers:** none found in this project.")
    if adj_out:
        out.append("\n**Calls:**")
        out.extend(f"- {name(i)}" for i in sorted(set(adj_out))[:25])
    return "\n".join(out)


def tool_report(args: Dict[str, Any]) -> str:
    from .render.html import write

    payload = _payload(args)
    out_path = args.get("out") or "codepath-report.html"
    written = write(payload, out_path)
    m = payload["metrics"]
    return (
        f"Wrote an interactive report to {written}\n\n"
        f"{m['functions']} functions · {m['reachable_pct']}% reachable · "
        f"{m['dead']} uncalled · {m['effects']} external calls · {m['risks']} risk flags.\n"
        "Open it in a browser: the graph starts at the entrypoints and fans out on click."
    )


TOOLS = [
    {
        "name": "codepath_overview",
        "description": (
            "Map a Python codebase: key metrics, entrypoints, a mermaid diagram of the "
            "main flow, external services it calls, uncalled functions, and risk flags. "
            "Start here when you need to understand an unfamiliar or agent-generated project."
        ),
        "handler": tool_overview,
        "schema": {
            "type": "object",
            "properties": dict(
                _SCOPE_PROPS,
                budget={"type": "integer", "description": "Approximate token budget (default 2500)."},
            ),
        },
    },
    {
        "name": "codepath_dead_code",
        "description": (
            "List functions that nothing in the project calls, with a confidence level and "
            "the reason. Also reports dead clusters — groups of uncalled functions that only "
            "call each other, which usually means a whole abandoned feature."
        ),
        "handler": tool_dead_code,
        "schema": {
            "type": "object",
            "properties": dict(
                _SCOPE_PROPS,
                confidence={
                    "type": "string",
                    "enum": ["certain", "likely", "maybe"],
                    "description": "Minimum confidence to report.",
                },
                limit={"type": "integer", "description": "Maximum rows (default 60)."},
            ),
        },
    },
    {
        "name": "codepath_trace",
        "description": (
            "Show the call tree under one function, with the external calls each step makes. "
            "Use this to answer 'what actually happens when X runs'."
        ),
        "handler": tool_trace,
        "schema": {
            "type": "object",
            "required": ["symbol"],
            "properties": dict(
                _SCOPE_PROPS,
                symbol={"type": "string", "description": "Function name, qualname, or module:qualname."},
                depth={"type": "integer", "description": "Tree depth (default 4)."},
            ),
        },
    },
    {
        "name": "codepath_api_calls",
        "description": (
            "Inventory every outbound call the project makes (HTTP, LLM providers, databases, "
            "cloud SDKs, subprocesses) and every inbound surface it exposes (routes, CLI "
            "commands, tasks), with file and line for each."
        ),
        "handler": tool_api_calls,
        "schema": {
            "type": "object",
            "properties": dict(
                _SCOPE_PROPS,
                kind={"type": "string", "description": "Filter to one effect kind, e.g. http, llm, db."},
            ),
        },
    },
    {
        "name": "codepath_find",
        "description": (
            "Look up one function: signature, docstring, complexity, its callers, what it "
            "calls, and whether anything reaches it."
        ),
        "handler": tool_find,
        "schema": {
            "type": "object",
            "required": ["symbol"],
            "properties": dict(_SCOPE_PROPS, symbol={"type": "string"}),
        },
    },
    {
        "name": "codepath_report",
        "description": (
            "Generate the interactive HTML report — a metrics dashboard plus a call graph "
            "that starts at the entrypoints and fans out on click. Returns the file path."
        ),
        "handler": tool_report,
        "schema": {
            "type": "object",
            "properties": dict(
                _SCOPE_PROPS,
                out={"type": "string", "description": "Output path (default codepath-report.html)."},
            ),
        },
    },
]

BY_NAME = {t["name"]: t for t in TOOLS}


# ---------------------------------------------------------------------------
# JSON-RPC plumbing
# ---------------------------------------------------------------------------


def handle(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = message.get("method")
    mid = message.get("id")

    if method == "initialize":
        return _ok(mid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "codepath", "version": __version__},
        })

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return _ok(mid, {})

    if method == "tools/list":
        return _ok(mid, {
            "tools": [
                {"name": t["name"], "description": t["description"], "inputSchema": t["schema"]}
                for t in TOOLS
            ]
        })

    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name")
        tool = BY_NAME.get(name)
        if tool is None:
            return _err(mid, -32602, f"Unknown tool: {name}")
        try:
            text = tool["handler"](params.get("arguments") or {})
            return _ok(mid, {"content": [{"type": "text", "text": text}]})
        except Exception as exc:  # a bad path should not kill the server
            detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            return _ok(mid, {
                "content": [{"type": "text", "text": f"codepath failed: {detail}"}],
                "isError": True,
            })

    if mid is None:
        return None
    return _err(mid, -32601, f"Method not found: {method}")


def _ok(mid, result) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(message, list):  # batch
            replies = [r for r in (handle(m) for m in message) if r is not None]
            if replies:
                stdout.write(json.dumps(replies) + "\n")
                stdout.flush()
            continue
        reply = handle(message)
        if reply is not None:
            stdout.write(json.dumps(reply, default=str) + "\n")
            stdout.flush()
    return 0
