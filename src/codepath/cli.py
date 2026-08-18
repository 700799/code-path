"""Command line interface.

``codepath`` with no subcommand behaves like ``codepath scan``, which is what a
person typing it for the first time expects.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser
from pathlib import Path
from typing import Optional, Sequence

from . import __version__
from .analyze import PROFILES, ScanOptions, scan
from .render.display import STYLES
from .report import build_payload, find_node

COMMANDS = ("scan", "brief", "dead", "api", "trace", "seq", "legend", "mcp",
            "init", "init-skill", "version")

EPILOG = """\
examples:
  codepath                              scan . and write codepath-report.html
  codepath src --open                   scan src/ and open the report
  codepath --profile quick -f text      fast terminal summary
  codepath brief --budget 3000          markdown digest sized for an agent
  codepath dead --fail-on-dead 0        fail CI when anything is uncalled
  codepath trace main --depth 5         print the call tree under main()
  codepath seq                          what each entrypoint does, in order
  codepath legend                       what every symbol and colour means
  codepath init                         propose a codepath.toml from a real scan
  codepath https://github.com/org/repo  clone, scan, report, clean up
  codepath scan -f mermaid -o flow.mmd  diagram for a PR description
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="codepath",
        description="Map what a Python codebase actually does: call flow, external "
        "calls, and the functions nothing calls.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"codepath {__version__}")
    sub = p.add_subparsers(dest="command")

    def common(sp: argparse.ArgumentParser, with_format: bool = True) -> None:
        sp.add_argument("paths", nargs="*", default=["."],
                        help="paths, a repository URL, or an archive (default: .)")
        scope = sp.add_argument_group("scope")
        scope.add_argument("--since", metavar="REF",
                           help="only report findings in files changed against this git "
                           "ref; the whole project is still analysed, so the call graph "
                           "stays correct")
        scope.add_argument("--no-vcs-ignore", action="store_true",
                           help="scan files the repository's .gitignore excludes")
        scope.add_argument("--keep", action="store_true",
                           help="keep a cloned or unpacked source instead of deleting it")
        scope.add_argument("--include", action="append", default=[], metavar="GLOB",
                           help="only files matching this glob (repeatable)")
        scope.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                           help="skip files matching this glob (repeatable)")
        scope.add_argument("--exclude-dir", action="append", default=[], metavar="DIR",
                           help="skip a directory name anywhere in the tree (repeatable)")
        scope.add_argument("--tests", action="store_true",
                           help="include test files (excluded by default)")
        scope.add_argument("--entry", action="append", default=[], metavar="NAME",
                           help="treat this function as an entrypoint (repeatable)")

        size = sp.add_argument_group("size and depth")
        size.add_argument("--profile", choices=sorted(PROFILES), default="standard",
                          help="preset for how much to keep (default: standard)")
        size.add_argument("--max-nodes", type=int, metavar="N",
                          help="cap the graph, keeping the most informative nodes")
        size.add_argument("--max-files", type=int, default=0, metavar="N",
                          help="stop after N files")
        size.add_argument("--focus", metavar="SYMBOL",
                          help="keep only the neighbourhood of this function")
        size.add_argument("--hops", type=int, metavar="N", default=None,
                          help="radius for --focus (default: 3)")
        size.add_argument("--only", choices=("reachable", "dead", "effects"),
                          help="keep only one slice of the graph")

        tune = sp.add_argument_group("analysis")
        tune.add_argument("--strict", action="store_true",
                          help="drop the unique-name fallback; fewer edges, no guesses")
        tune.add_argument("--no-import-entries", action="store_true",
                          help="do not treat module-level code as an entrypoint")
        tune.add_argument("--jobs", "-j", type=int, default=0, metavar="N",
                          help="parser processes (0 = auto)")

        if with_format:
            outg = sp.add_argument_group("output")
            outg.add_argument("--format", "-f", default=None,
                              choices=("html", "json", "md", "text", "mermaid", "dot"),
                              help="output format")
            outg.add_argument("--out", "-o", metavar="PATH", help="write to a file")
            outg.add_argument("--open", action="store_true", dest="open_browser",
                              help="open the written report")
            outg.add_argument("--quiet", "-q", action="store_true", help="no progress notes")
        sp.add_argument("--fail-on-dead", type=int, metavar="N", default=None,
                        help="exit 1 if more than N functions are uncalled")
        sp.add_argument("--fail-on-risk", choices=("high", "medium", "low"), default=None,
                        help="exit 1 if a risk of this severity or worse is found")

    sp_scan = sub.add_parser("scan", help="analyze a project and write a report")
    common(sp_scan)
    sp_scan.add_argument("--title", help="title for the HTML report")
    sp_scan.add_argument("--direction", choices=("LR", "TD"), default="LR",
                         help="mermaid/dot layout direction")
    txt = sp_scan.add_argument_group("text format (-f text)")
    txt.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                     help="ANSI color (default: auto — on for an interactive terminal)")
    txt.add_argument("--charset", choices=("auto", "unicode", "ascii"), default="auto",
                     help="glyph set (default: auto — plain ASCII when writing to a file "
                     "or a non-UTF-8 terminal, Unicode box-drawing otherwise)")
    txt.add_argument("--tree-depth", type=int, default=3, metavar="N",
                     help="how many hops the CALL FLOW section fans out (default: 3)")
    txt.add_argument("--no-flow", action="store_true",
                     help="omit the CALL FLOW section, just the metrics dashboard")
    txt.add_argument("--style", choices=STYLES, default="hybrid",
                     help="hybrid: boxed entrypoint cards over a dense rail (default). "
                     "dense: rail only. box: full wireframe panels. "
                     "classic: plain indented tree")
    txt.add_argument("--no-legend", action="store_true",
                     help="omit the symbol key from the CALL FLOW header")

    sp_brief = sub.add_parser("brief", help="markdown digest sized for an agent's context")
    common(sp_brief, with_format=False)
    sp_brief.add_argument("--budget", type=int, default=None, metavar="TOKENS",
                          help="approximate token budget for the output")
    sp_brief.add_argument("--no-diagram", action="store_true", help="skip the mermaid diagram")
    sp_brief.add_argument("--out", "-o", metavar="PATH")

    sp_dead = sub.add_parser("dead", help="list functions nothing calls")
    common(sp_dead, with_format=False)
    sp_dead.add_argument("--format", "-f", default="text", choices=("text", "json", "md"))
    sp_dead.add_argument("--confidence", choices=("certain", "likely", "maybe"), default=None,
                         help="only report at least this confident")
    sp_dead.add_argument("--out", "-o", metavar="PATH")

    sp_api = sub.add_parser("api", help="inventory of external calls and exposed routes")
    common(sp_api, with_format=False)
    sp_api.add_argument("--format", "-f", default="text", choices=("text", "json", "md"))
    sp_api.add_argument("--out", "-o", metavar="PATH")

    sp_trace = sub.add_parser("trace", help="print the call tree under one function")
    sp_trace.add_argument("symbol", help="function name, qualname, or module:qualname")
    common(sp_trace, with_format=False)
    sp_trace.add_argument("--depth", type=int, default=4, help="tree depth (default: 4)")
    sp_trace.add_argument("--format", "-f", default="text", choices=("text", "md", "mermaid", "json"))
    sp_trace.add_argument("--out", "-o", metavar="PATH")
    sp_trace.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                          help="ANSI color (default: auto)")
    sp_trace.add_argument("--charset", choices=("auto", "unicode", "ascii"), default="auto",
                          help="glyph set (default: auto — ASCII when writing to a file)")
    sp_trace.add_argument("--style", choices=STYLES, default="dense",
                          help="dense rail (default) or the plain indented tree; the card "
                          "styles group by entrypoint, which a single trace has only one of")

    sp_seq = sub.add_parser(
        "seq", help="what happens in order, as a plain-text sequence table")
    sp_seq.add_argument("symbol", nargs="?",
                        help="function to sequence (default: every entrypoint)")
    common(sp_seq, with_format=False)
    sp_seq.add_argument("--depth", type=int, default=4, help="how deep to follow (default: 4)")
    sp_seq.add_argument("--steps", type=int, default=40, metavar="N",
                        help="maximum steps per sequence (default: 40)")
    sp_seq.add_argument("--limit", type=int, default=8, metavar="N",
                        help="maximum entrypoints to sequence (default: 8)")
    sp_seq.add_argument("--format", "-f", default="text", choices=("text", "json"))
    sp_seq.add_argument("--out", "-o", metavar="PATH")
    sp_seq.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    sp_seq.add_argument("--charset", choices=("auto", "unicode", "ascii"), default="auto")

    sp_legend = sub.add_parser("legend", help="print the symbol and colour reference chart")
    sp_legend.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    sp_legend.add_argument("--charset", choices=("auto", "unicode", "ascii"), default="auto")
    sp_legend.add_argument("--out", "-o", metavar="PATH")

    sub.add_parser("mcp", help="run as an MCP server over stdio")

    sp_init = sub.add_parser(
        "init", help="scan the project and propose a codepath.toml from what it finds")
    sp_init.add_argument("paths", nargs="*", default=["."])
    sp_init.add_argument("--out", "-o", metavar="PATH", default="codepath.toml")
    sp_init.add_argument("--dry-run", action="store_true", help="print instead of writing")
    sp_init.add_argument("--force", action="store_true", help="overwrite an existing file")
    sp_init.add_argument("--profile", choices=sorted(PROFILES), default="standard")

    sp_skill = sub.add_parser("init-skill", help="install a Claude Code skill for this tool")
    sp_skill.add_argument("directory", nargs="?", default=".", help="project root (default: .)")

    return p


def _options(args: argparse.Namespace) -> ScanOptions:
    return ScanOptions(
        paths=list(args.paths) or ["."],
        include=list(getattr(args, "include", [])),
        exclude=list(getattr(args, "exclude", [])),
        exclude_dirs=list(getattr(args, "exclude_dir", [])),
        include_tests=bool(getattr(args, "tests", False)),
        entrypoints=list(getattr(args, "entry", [])),
        profile=getattr(args, "profile", "standard"),
        max_nodes=getattr(args, "max_nodes", None),
        max_files=getattr(args, "max_files", 0),
        jobs=getattr(args, "jobs", 0),
        strict=bool(getattr(args, "strict", False)),
        import_time_entries=not bool(getattr(args, "no_import_entries", False)),
        focus=getattr(args, "focus", None),
        depth=getattr(args, "hops", None),
        only=getattr(args, "only", None),
        keep_checkout=bool(getattr(args, "keep", False)),
        vcs_ignore=not bool(getattr(args, "no_vcs_ignore", False)),
        since=getattr(args, "since", None),
    )


def _emit(text: str, out: Optional[str], open_browser: bool = False, quiet: bool = False) -> None:
    if not out:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
        return
    path = Path(out)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    resolved = path.resolve()
    if not quiet:
        size = resolved.stat().st_size
        print(f"wrote {resolved} ({size / 1024:.0f} KB)", file=sys.stderr)
    if open_browser:
        webbrowser.open(resolved.as_uri())


def _exit_code(args: argparse.Namespace, payload) -> int:
    code = 0
    limit = getattr(args, "fail_on_dead", None)
    if limit is not None and int(payload["metrics"]["dead"]) > limit:
        print(
            f"codepath: {payload['metrics']['dead']} uncalled functions (limit {limit})",
            file=sys.stderr,
        )
        code = 1
    sev = getattr(args, "fail_on_risk", None)
    if sev:
        rank = {"high": 0, "medium": 1, "low": 2}
        worst = rank[sev]
        hits = [r for r in payload["findings"]["risks"] if rank.get(r["sev"], 3) <= worst]
        if hits:
            print(f"codepath: {len(hits)} risk flag(s) at or above {sev}", file=sys.stderr)
            code = 1
    return code


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    from .render import dot as dot_render
    from .render import html as html_render
    from .render import markdown as md_render
    from .render import mermaid as mermaid_render
    from .render import text as text_render

    payload = build_payload(scan(_options(args)))
    fmt = args.format
    out = args.out
    if fmt is None:
        fmt = "html" if (out is None or str(out).endswith((".html", ".htm"))) else _guess(out)
    if fmt == "html" and out is None:
        out = "codepath-report.html"

    if fmt == "html":
        text = html_render.render(payload, title=args.title or "")
    elif fmt == "json":
        text = json.dumps(payload, indent=2, default=str)
    elif fmt == "md":
        text = md_render.render(payload)
    elif fmt == "mermaid":
        text = mermaid_render.render(payload, direction=args.direction)
    elif fmt == "dot":
        text = dot_render.render(payload, rankdir=args.direction)
    else:
        from .render.display import layout_width, resolve_display

        color, charset = resolve_display(args.color, args.charset, out)
        text = text_render.render(
            payload, color=color, charset=charset,
            show_flow=not args.no_flow, tree_depth=args.tree_depth,
            style=args.style, show_legend=not args.no_legend,
            width=layout_width(out),
        )

    _emit(text, out, open_browser=args.open_browser, quiet=args.quiet)
    if fmt != "text" and not args.quiet and out:
        print(_headline(payload), file=sys.stderr)
    return _exit_code(args, payload)


def _guess(out: str) -> str:
    ext = Path(out).suffix.lower()
    return {
        ".html": "html", ".htm": "html", ".json": "json", ".md": "md",
        ".mmd": "mermaid", ".mermaid": "mermaid", ".dot": "dot", ".gv": "dot",
    }.get(ext, "text")


def _headline(payload) -> str:
    m = payload["metrics"]
    return (
        f"{m['functions']} functions · {m['reachable_pct']}% reachable · "
        f"{m['dead']} uncalled · {m['effects']} external calls · {m['risks']} risk flags"
    )


def cmd_brief(args: argparse.Namespace) -> int:
    from .render import markdown as md_render

    payload = build_payload(scan(_options(args)))
    text = md_render.render(
        payload, budget_tokens=args.budget, include_diagram=not args.no_diagram
    )
    _emit(text, args.out)
    return _exit_code(args, payload)


def cmd_dead(args: argparse.Namespace) -> int:
    payload = build_payload(scan(_options(args)))
    nodes = payload["nodes"]
    dead = [nodes[i] for i in payload["findings"]["dead"]]
    if args.confidence:
        allowed = {"certain": {"certain"}, "likely": {"certain", "likely"},
                   "maybe": {"certain", "likely", "maybe"}}[args.confidence]
        dead = [n for n in dead if n.get("dead") in allowed]

    if args.format == "json":
        text = json.dumps(dead, indent=2, default=str)
    elif args.format == "md":
        rows = ["| confidence | function | lines | location | why |", "|---|---|---|---|---|"]
        for n in dead:
            rows.append(
                f"| {n.get('dead')} | `{n['module']}.{n.get('qual')}` | {n['loc']} | "
                f"{n['file']}:{n['line']} | {n.get('why', '')} |"
            )
        text = "\n".join(rows)
    else:
        if not dead:
            text = "No uncalled functions found.\n"
        else:
            lines = [f"{len(dead)} uncalled function(s):", ""]
            for n in dead:
                lines.append(
                    f"  {str(n.get('dead')).ljust(8)} {n['module']}.{n.get('qual')}"
                    f"  ({n['loc']} loc)  {n['file']}:{n['line']}"
                )
                if n.get("why"):
                    lines.append(f"           {n['why']}")
            text = "\n".join(lines)
    _emit(text, args.out)
    return _exit_code(args, payload)


def cmd_api(args: argparse.Namespace) -> int:
    payload = build_payload(scan(_options(args)))
    nodes = payload["nodes"]
    calls = []
    for n in nodes:
        for e in n.get("eff", []):
            calls.append({
                "kind": e["k"], "provider": e["p"], "call": e["l"], "target": e.get("t"),
                "function": f"{n['module']}.{n.get('qual')}", "location": f"{n['file']}:{e['ln']}",
            })
    routes = []
    for n in nodes:
        for r in n.get("routes", []):
            routes.append({
                "framework": r["f"], "method": r["m"], "path": r["p"],
                "handler": f"{n['module']}.{n.get('qual')}", "location": f"{n['file']}:{r['ln']}",
            })

    if args.format == "json":
        text = json.dumps({"outbound": calls, "inbound": routes}, indent=2, default=str)
    elif args.format == "md":
        lines = ["## Outbound calls", "", "| kind | call | target | from | at |", "|---|---|---|---|---|"]
        for c in calls:
            lines.append(f"| {c['kind']} | `{c['call']}` | {c['target'] or ''} | "
                         f"`{c['function']}` | {c['location']} |")
        if routes:
            lines += ["", "## Inbound routes", "", "| method | path | handler | at |", "|---|---|---|---|"]
            for r in routes:
                lines.append(f"| {r['method']} | `{r['path']}` | `{r['handler']}` | {r['location']} |")
        text = "\n".join(lines)
    else:
        lines = []
        if routes:
            lines.append(f"inbound ({len(routes)}):")
            for r in routes:
                lines.append(f"  {r['method']:<8} {r['path']:<34} {r['handler']}  {r['location']}")
            lines.append("")
        lines.append(f"outbound ({len(calls)}):")
        by_provider = {}
        for c in calls:
            by_provider.setdefault(c["provider"], []).append(c)
        for provider in sorted(by_provider, key=lambda k: -len(by_provider[k])):
            lines.append(f"  {provider} ({len(by_provider[provider])})")
            for c in by_provider[provider]:
                target = f"  -> {c['target']}" if c["target"] else ""
                lines.append(f"    {c['kind']:<9} {c['call']:<38}{target}")
                lines.append(f"              from {c['function']}  {c['location']}")
        text = "\n".join(lines) if (calls or routes) else "No external calls or routes detected."
    _emit(text, args.out)
    return _exit_code(args, payload)


def cmd_trace(args: argparse.Namespace) -> int:
    from .render import markdown as md_render
    from .render import mermaid as mermaid_render
    from .render import text as text_render

    payload = build_payload(scan(_options(args)))
    idx = find_node(payload, args.symbol)
    if idx is None:
        print(f"codepath: no function matching {args.symbol!r}", file=sys.stderr)
        names = [
            f"{n['module']}.{n.get('qual')}"
            for n in payload["nodes"]
            if args.symbol.lower()[:4] in str(n["name"]).lower()
        ][:10]
        if names:
            print("did you mean: " + ", ".join(names), file=sys.stderr)
        return 2

    if args.format == "md":
        text = md_render.render_trace(payload, idx, max_depth=args.depth)
    elif args.format == "mermaid":
        text = mermaid_render.render(payload, roots=[idx], max_depth=args.depth,
                                     group_by_module=False)
    elif args.format == "json":
        from .report import call_tree

        rows = call_tree(payload, idx, max_depth=args.depth)
        text = json.dumps(
            [{"depth": r["depth"], "node": r["node"], "repeat": r["repeat"]} for r in rows],
            indent=2, default=str,
        )
    else:
        from .render.display import layout_width, resolve_display

        color, charset = resolve_display(args.color, args.charset, args.out)
        text = text_render.render_tree(
            payload, idx, max_depth=args.depth, color=color, charset=charset,
            style=args.style, width=layout_width(args.out),
        )
    _emit(text, args.out)
    return 0


def cmd_seq(args: argparse.Namespace) -> int:
    from .render.display import layout_width, resolve_display
    from .render.text import render_sequence
    from .report import call_sequence

    # `seq` takes an optional symbol followed by optional paths, which argparse
    # cannot tell apart. If the "symbol" is a path that exists, it was a path.
    if args.symbol and Path(args.symbol).exists():
        args.paths = [args.symbol] + [p for p in args.paths if p != "."]
        args.symbol = None

    payload = build_payload(scan(_options(args)))
    nodes = payload["nodes"]

    if args.symbol:
        idx = find_node(payload, args.symbol)
        if idx is None:
            print(f"codepath: no function matching {args.symbol!r}", file=sys.stderr)
            return 2
        roots = [idx]
    else:
        roots = [
            i for i in payload["entrypoints"]
            if nodes[i].get("entry") != "import-time"
        ][: args.limit]
        if not roots:
            print("codepath: no entrypoints found; name a function to sequence",
                  file=sys.stderr)
            return 2

    if args.format == "json":
        payloads = []
        for root in roots:
            steps = call_sequence(payload, root, max_depth=args.depth, max_steps=args.steps)
            payloads.append({
                "root": f"{nodes[root]['module']}.{nodes[root].get('qual')}",
                "location": f"{nodes[root]['file']}:{nodes[root]['line']}",
                "steps": [
                    {
                        "depth": s["depth"],
                        "from": f"{nodes[int(s['from'])]['module']}."
                                f"{nodes[int(s['from'])].get('qual')}",
                        "kind": s["kind"],
                        "to": (
                            f"{nodes[int(s['target'])]['module']}."
                            f"{nodes[int(s['target'])].get('qual')}"
                            if s["kind"] == "call" else s["target"]["l"]
                        ),
                        "effect": None if s["kind"] == "call" else s["target"]["k"],
                        "target": None if s["kind"] == "call" else s["target"].get("t"),
                        "line": s["line"],
                    }
                    for s in steps
                ],
            })
        text = json.dumps(payloads, indent=2, default=str)
    else:
        color, charset = resolve_display(args.color, args.charset, args.out)
        text = render_sequence(
            payload, roots, max_depth=args.depth, max_steps=args.steps,
            color=color, charset=charset, width=layout_width(args.out),
        )
    _emit(text, args.out)
    return _exit_code(args, payload)


def cmd_legend(args: argparse.Namespace) -> int:
    from .render.display import layout_width, resolve_display
    from .render.text import render_legend

    color, charset = resolve_display(args.color, args.charset, args.out)
    _emit(render_legend(color=color, charset=charset, width=layout_width(args.out)), args.out)
    return 0


def cmd_mcp(_args: argparse.Namespace) -> int:
    from .mcp_server import serve

    return serve()


def cmd_init(args: argparse.Namespace) -> int:
    from .config import propose

    target = Path(args.out)
    if target.exists() and not (args.force or args.dry_run):
        print(f"codepath: {target} already exists (use --force to replace it)",
              file=sys.stderr)
        return 1

    payload = build_payload(scan(_options(args)))
    root = Path(payload["meta"]["root"])
    text = propose(payload, root)

    if args.dry_run:
        sys.stdout.write(text)
        return 0
    target.write_text(text, encoding="utf-8")
    metrics = payload["metrics"]
    print(f"wrote {target.resolve()}")
    print(
        f"  {metrics['files']} files · {metrics['functions']} functions · "
        f"{metrics['entrypoints']} entrypoints · baseline fail_on_dead = {metrics['dead']}",
        file=sys.stderr,
    )
    return 0


SKILL_TARGET = Path(".claude") / "skills" / "codepath" / "SKILL.md"


def cmd_init_skill(args: argparse.Namespace) -> int:
    source = Path(__file__).parent / "skill" / "SKILL.md"
    dest = Path(args.directory) / SKILL_TARGET
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"installed {dest}")
    print("Claude Code will pick it up in this project on the next session.")
    return 0


DISPATCH = {
    "scan": cmd_scan,
    "brief": cmd_brief,
    "dead": cmd_dead,
    "api": cmd_api,
    "trace": cmd_trace,
    "seq": cmd_seq,
    "legend": cmd_legend,
    "init": cmd_init,
    "mcp": cmd_mcp,
    "init-skill": cmd_init_skill,
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["scan"]
    elif argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv = ["scan"] + argv
    elif argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv = ["scan"] + argv

    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "version":
        print(__version__)
        return 0

    # a config file fills in what the command line did not say; `init` writes
    # one, so it deliberately runs without reading one
    if args.command != "init":
        try:
            from .config import explicit_options, load, merge

            settings = load()
            if settings:
                merge(settings, args, explicit_options(argv))
        except Exception as exc:  # a broken config must not break the scan
            print(f"codepath: ignoring config ({exc})", file=sys.stderr)

    try:
        return DISPATCH[args.command](args)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        try:
            os.close(sys.stdout.fileno())
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
