"""Renderers, the CLI, and the MCP server."""

from __future__ import annotations

import json
import re

import pytest
from conftest import FIXTURE

from codepath.cli import main
from codepath.render import dot as dot_render
from codepath.render import html as html_render
from codepath.render import markdown as md_render
from codepath.render import mermaid as mermaid_render
from codepath.render import text as text_render
from codepath.report import find_node

# ----------------------------------------------------------------- renderers


def test_html_is_self_contained(payload):
    out = html_render.render(payload)
    assert out.startswith("<!doctype html>")
    assert "window.__CODEPATH__" in out
    assert not re.search(r"""(?:src|href)\s*=\s*["']\s*(?:https?:)?//""", out), (
        "the report must not reference an external resource"
    )
    # and the code we ship must never try to talk to the network at runtime
    assets = html_render.ASSETS
    code = (assets / "report.js").read_text() + (assets / "report.css").read_text()
    for api in ("fetch(", "XMLHttpRequest", "WebSocket", "@import", "importScripts"):
        assert api not in code, f"report assets must not use {api}"


def test_html_escapes_script_close(payload):
    """A docstring containing </script> must not break out of the data block."""
    payload = json.loads(json.dumps(payload))
    payload["nodes"][0]["doc"] = "</script><script>alert(1)</script>"
    out = html_render.render(payload)
    assert "</script><script>alert(1)" not in out
    assert "\\u003c/script\\u003e" in out


def test_html_contains_the_findings(payload):
    out = html_render.render(payload)
    assert "build_invoice" in out
    assert "codepath" in out


def test_text_render(payload):
    out = text_render.render(payload, color=False)
    assert "KEY METRICS" in out
    assert "UNCALLED FUNCTIONS" in out
    assert "build_invoice" in out
    assert "\033[" not in out, "color must be off when asked"


def test_text_render_has_call_flow_by_default(payload):
    out = text_render.render(payload, color=False, charset="ascii")
    assert "CALL FLOW" in out
    # create_order calls OrderStore.insert; the flow section should show the chain
    assert "create_order" in out
    assert "OrderStore.insert" in out


def test_text_render_no_flow_omits_section(payload):
    out = text_render.render(payload, color=False, show_flow=False)
    assert "CALL FLOW" not in out


def test_text_render_ascii_charset_is_pure_7bit(payload):
    out = text_render.render(payload, color=False, charset="ascii")
    assert all(ord(ch) < 128 for ch in out), "ascii charset must not emit any non-ASCII glyph"
    # and it should still have used the ascii branch convention somewhere
    assert "|->" in out or "`->" in out


def test_text_render_unicode_charset_uses_box_drawing(payload):
    out = text_render.render(payload, color=False, charset="unicode")
    assert "└─" in out or "├─" in out
    assert "█" in out or "░" in out  # the bar glyphs


def test_markdown_render(payload):
    out = md_render.render(payload)
    assert out.startswith("# Code map:")
    assert "| **uncalled functions** |" in out
    assert "```mermaid" in out


def test_markdown_respects_a_budget(payload):
    small = md_render.render(payload, budget_tokens=300)
    big = md_render.render(payload, budget_tokens=None)
    assert len(small) < len(big)
    assert len(small) < 300 * 4 + 200


def test_mermaid_is_parseable_shape(payload):
    out = mermaid_render.render(payload)
    assert out.startswith("flowchart LR")
    assert "-->" in out
    assert out.count("subgraph") == out.count("end")


def test_mermaid_ids_are_safe(payload):
    out = mermaid_render.render(payload)
    for line in out.splitlines():
        assert "sample_app.api" not in line.split('"')[0], "raw dots in a node id break mermaid"


def test_dot_render(payload):
    out = dot_render.render(payload)
    assert out.startswith("digraph codepath {")
    assert out.rstrip().endswith("}")


def test_trace_walkthrough(payload):
    idx = find_node(payload, "create_order")
    out = md_render.render_trace(payload, idx, max_depth=3)
    assert "create_order" in out
    assert "## Steps" in out


def test_tree_render(payload):
    idx = find_node(payload, "create_order")
    out = text_render.render_tree(payload, idx)
    assert "create_order" in out
    assert "└─" in out or "├─" in out


def test_tree_render_ascii_charset(payload):
    idx = find_node(payload, "create_order")
    out = text_render.render_tree(payload, idx, charset="ascii")
    assert all(ord(ch) < 128 for ch in out)
    assert "|->" in out or "`->" in out


def test_tree_render_classic_style_keeps_the_plain_tree(payload):
    idx = find_node(payload, "create_order")
    out = text_render.render_tree(payload, idx, charset="ascii", style="classic")
    assert "|--" in out or "`--" in out
    assert "|->" not in out


def test_call_forest_dedups_across_roots(payload):
    from codepath.report import call_forest

    create_order = find_node(payload, "create_order")
    insert = find_node(payload, "OrderStore.insert")
    # a synthetic second root that is itself a descendant of create_order's tree
    forest = call_forest(payload, [create_order, insert], max_depth=3)
    assert len(forest) == 2
    _, second_rows = forest[1]
    # OrderStore.insert was already fully expanded under create_order's tree,
    # so its own tree should collapse to a single repeat=True row
    assert len(second_rows) == 1
    assert second_rows[0]["repeat"] is True


def test_call_forest_respects_total_budget(payload):
    from codepath.report import call_forest

    entries = [n["i"] for n in payload["nodes"] if n.get("entry")]
    forest = call_forest(payload, entries, max_total=3)
    total = sum(len(rows) for _, rows in forest)
    assert total <= 3


# ----------------------------------------------------------------------- CLI


@pytest.mark.parametrize("fmt", ["text", "json", "md", "mermaid", "dot"])
def test_cli_formats(fmt, capsys):
    assert main(["scan", str(FIXTURE), "-f", fmt]) == 0
    out = capsys.readouterr().out
    assert out.strip()


def test_cli_writes_html(tmp_path, capsys):
    target = tmp_path / "r.html"
    assert main(["scan", str(FIXTURE), "-o", str(target), "-q"]) == 0
    assert target.exists() and target.stat().st_size > 20_000


def test_cli_defaults_to_scan(tmp_path, capsys):
    assert main([str(FIXTURE), "-f", "text"]) == 0
    assert "KEY METRICS" in capsys.readouterr().out


def test_cli_text_file_defaults_to_pure_ascii(tmp_path, capsys):
    target = tmp_path / "r.txt"
    assert main(["scan", str(FIXTURE), "-f", "text", "-o", str(target), "-q"]) == 0
    content = target.read_text()
    assert all(ord(ch) < 128 for ch in content), "a saved report must be portable by default"
    assert "\033[" not in content, "a saved report must not carry ANSI color by default"


def test_cli_text_file_charset_override(tmp_path, capsys):
    target = tmp_path / "r.txt"
    assert main(["scan", str(FIXTURE), "-f", "text", "-o", str(target), "-q",
                 "--charset", "unicode"]) == 0
    content = target.read_text()
    assert any(ord(ch) > 127 for ch in content), "--charset unicode should override the file default"


def test_cli_color_never(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--color", "never"]) == 0
    assert "\033[" not in capsys.readouterr().out


def test_cli_color_always(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--color", "always"]) == 0
    assert "\033[" in capsys.readouterr().out


def test_cli_no_flow(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--no-flow"]) == 0
    assert "CALL FLOW" not in capsys.readouterr().out


def test_cli_trace_file_defaults_to_pure_ascii(tmp_path):
    target = tmp_path / "t.txt"
    assert main(["trace", "create_order", str(FIXTURE), "-o", str(target)]) == 0
    content = target.read_text()
    assert all(ord(ch) < 128 for ch in content)


def test_cli_dead(capsys):
    assert main(["dead", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert "build_invoice" in out


def test_cli_dead_confidence_filter(capsys):
    main(["dead", str(FIXTURE), "--confidence", "certain"])
    out = capsys.readouterr().out
    assert "_legacy_export" in out
    assert "run_migrations" not in out


def test_cli_api(capsys):
    assert main(["api", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert "openai" in out and "warehouse.internal" in out


def test_cli_brief_budget(capsys):
    assert main(["brief", str(FIXTURE), "--budget", "400"]) == 0
    assert len(capsys.readouterr().out) < 400 * 4 + 400


def test_cli_trace(capsys):
    assert main(["trace", "create_order", str(FIXTURE)]) == 0
    assert "create_order" in capsys.readouterr().out


def test_cli_trace_unknown_symbol_exits_2(capsys):
    assert main(["trace", "definitely_not_here", str(FIXTURE)]) == 2


def test_cli_fail_on_dead(capsys):
    assert main(["dead", str(FIXTURE), "--fail-on-dead", "0"]) == 1
    assert main(["dead", str(FIXTURE), "--fail-on-dead", "999"]) == 0


def test_cli_fail_on_risk(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--fail-on-risk", "high"]) == 1


def test_cli_init_skill(tmp_path, capsys):
    assert main(["init-skill", str(tmp_path)]) == 0
    installed = tmp_path / ".claude" / "skills" / "codepath" / "SKILL.md"
    assert installed.exists()
    assert "codepath" in installed.read_text()


# ---------------------------------------------------------------- MCP server


def test_mcp_initialize():
    from codepath.mcp_server import handle

    reply = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert reply["result"]["serverInfo"]["name"] == "codepath"
    assert "tools" in reply["result"]["capabilities"]


def test_mcp_notification_gets_no_reply():
    from codepath.mcp_server import handle

    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_mcp_tools_are_well_formed():
    from codepath.mcp_server import handle

    tools = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert {t["name"] for t in tools} >= {
        "codepath_overview", "codepath_dead_code", "codepath_trace",
        "codepath_api_calls", "codepath_find", "codepath_report",
    }
    for t in tools:
        assert t["description"] and t["inputSchema"]["type"] == "object"


def test_mcp_call_dead_code():
    from codepath.mcp_server import handle

    reply = handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "codepath_dead_code", "arguments": {"path": str(FIXTURE)}},
    })
    text = reply["result"]["content"][0]["text"]
    assert "build_invoice" in text


def test_mcp_unknown_tool_is_an_error():
    from codepath.mcp_server import handle

    reply = handle({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "nope", "arguments": {}},
    })
    assert "error" in reply


def test_mcp_bad_path_does_not_raise():
    from codepath.mcp_server import handle

    reply = handle({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "codepath_find", "arguments": {"path": "/nope", "symbol": "x"}},
    })
    assert reply["result"]["content"][0]["text"]


# ---------------------------------------------------------------- dense rail

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _flow_section(out):
    """Just the CALL FLOW block, up to whatever section header follows it."""
    lines = [ANSI.sub("", line) for line in out.splitlines()]
    start = next(i for i, line in enumerate(lines) if "CALL FLOW" in line)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if re.match(r"^  [A-Z][A-Z ]+", lines[i]):
            end = i
            break
    return "\n".join(lines[start:end])


def test_dense_rail_uses_diamonds_and_arrows(payload):
    out = text_render.render(payload, color=False, charset="unicode")
    flow = _flow_section(out)
    assert "◆" in flow
    assert "├─→" in flow or "└─→" in flow
    assert "_____" in flow, "the underscore leader should run to the file:line column"


def test_dense_rail_shows_behaviour_codes_and_risk(payload):
    flow = _flow_section(text_render.render(payload, color=False, charset="ascii"))
    assert "HTTP" in flow and "DB" in flow and "LLM" in flow
    assert "! tls-disabled" in flow, "a risk should be called out on the owning line"
    assert "> POST /orders" in flow, "a route should be called out on its handler"


def test_dense_rail_drops_the_redundant_module_prefix(payload):
    flow = _flow_section(text_render.render(payload, color=False, charset="ascii"))
    assert "create_order" in flow
    assert "sample_app.api.create_order" not in flow, "file:line already locates it"


@pytest.mark.parametrize("color", [False, True])
def test_dense_rail_columns_align_with_colour_on_or_off(payload, color):
    """Padding must be measured on plain text; ANSI escapes are zero-width.

    This is the regression guard for the one bug that is invisible until
    someone turns colour on.
    """
    out = text_render.render(payload, color=color, charset="unicode", width=100)
    columns = set()
    for line in _flow_section(out).splitlines():
        plain = ANSI.sub("", line)
        match = re.search(r"\S+\.py:\d+", plain)
        if match:
            columns.add(match.start())
    assert len(columns) == 1, f"file:line drifted across columns {sorted(columns)}"


def test_dense_rail_truncates_long_names_from_the_left(payload):
    """The tail of a qualname identifies it; the head is the expendable part."""
    narrow = text_render.render(payload, color=False, charset="unicode", width=64)
    for line in _flow_section(narrow).splitlines():
        assert len(line) <= 100, "a narrow layout must not overflow"
    assert "…" in narrow or "_row_to_dict" in narrow


def test_dense_rail_keeps_columns_aligned_with_deep_paths(tmp_path):
    """A nested module makes file:line far longer than a flat one. Sizing that
    column to the data (and trimming what is still too long) is what keeps the
    whole section in true."""
    from codepath import scan_project

    deep = tmp_path / "app" / "services" / "billing" / "internal"
    deep.mkdir(parents=True)
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "services" / "__init__.py").write_text("")
    (tmp_path / "app" / "services" / "billing" / "__init__.py").write_text("")
    (deep / "__init__.py").write_text("")
    (deep / "reconciliation_engine.py").write_text(
        "def helper():\n    return 1\n\n\ndef main():\n    return helper()\n\n\n"
        "if __name__ == '__main__':\n    main()\n"
    )
    report = scan_project([str(tmp_path)])
    out = text_render.render(report, color=False, charset="unicode", width=100)

    columns = set()
    for line in _flow_section(out).splitlines():
        match = re.search(r"[\w./…]+\.py:\d+", line)
        if match:
            columns.add(match.start())
    assert len(columns) <= 1, f"deep paths drifted the column: {sorted(columns)}"


def test_dense_style_replaces_the_entrypoint_list(payload):
    """The flow roots at the entrypoints and says how each is reached, so a
    separate list would be the same information twice."""
    dense = text_render.render(payload, color=False)
    assert "ENTRYPOINTS" not in dense
    assert "ENTRYPOINTS" in text_render.render(payload, color=False, show_flow=False)
    assert "ENTRYPOINTS" in text_render.render(payload, color=False, style="classic")


def test_classic_style_is_still_available(payload):
    out = text_render.render(payload, color=False, charset="ascii", style="classic")
    assert "|--" in out or "`--" in out
    assert "◆" not in out


# -------------------------------------------------- hybrid and box wireframes


@pytest.mark.parametrize("style", ["hybrid", "box"])
def test_card_styles_group_each_entrypoint(payload, style):
    flow = _flow_section(
        text_render.render(payload, color=False, charset="unicode", style=style)
    )
    # one card opener per entrypoint shown
    assert flow.count("┌") == 3
    assert "◆ create_order" in flow
    assert "├─→" in flow or "└─→" in flow, "the rail body survives inside the card"


def test_box_style_is_a_closed_frame(payload):
    flow = _flow_section(
        text_render.render(payload, color=False, charset="unicode", width=100, style="box")
    )
    framed = [line for line in flow.splitlines() if line.startswith("  │") or line.startswith("  ┌")]
    assert framed, "expected framed rows"
    assert len({len(line) for line in framed}) == 1, "every framed row must be the same width"
    assert flow.count("┌") == flow.count("┘"), "every frame opened must be closed"


def test_box_style_frame_holds_with_colour_on(payload):
    """Padding to the right border must be measured on visible width."""
    flow = _flow_section(
        text_render.render(payload, color=True, charset="unicode", width=100, style="box")
    )
    widths = {
        len(ANSI.sub("", line))
        for line in flow.splitlines()
        if ANSI.sub("", line).startswith(("  │", "  ┌", "  └", "  ├"))
    }
    assert len(widths) == 1, f"coloured frame rows drifted: {sorted(widths)}"


@pytest.mark.parametrize("style", ["hybrid", "box"])
def test_card_styles_are_pure_ascii_in_ascii_charset(payload, style):
    out = text_render.render(payload, color=False, charset="ascii", style=style)
    assert all(ord(ch) < 128 for ch in out)


def test_cli_accepts_every_style(capsys):
    for style in ("hybrid", "dense", "box", "classic"):
        assert main(["scan", str(FIXTURE), "-f", "text", "--style", style]) == 0
        assert capsys.readouterr().out.strip()


# ------------------------------------------------------------------ sequence


def test_sequence_follows_source_order(payload):
    """summarize_order fetches (api.py:35) and only then calls the model
    (api.py:36) — a sequence must report that order, not graph order."""
    from codepath.report import call_sequence

    idx = find_node(payload, "summarize_order")
    steps = call_sequence(payload, idx)
    lines = [s["line"] for s in steps if s["depth"] == 0]
    assert lines == sorted(lines), "top-level steps must be in source order"
    kinds = [s["kind"] for s in steps]
    assert "effect" in kinds and "call" in kinds, "both calls and effects are steps"
    last = steps[-1]
    assert last["kind"] == "effect" and last["target"]["k"] == "llm"
    assert last["line"] == 36


def test_sequence_descends_into_callees(payload):
    from codepath.report import call_sequence

    idx = find_node(payload, "create_order")
    steps = call_sequence(payload, idx)
    depths = {s["depth"] for s in steps}
    assert depths == {0, 1}, "nested work should appear one level in"
    # the DB write inside OrderStore.insert belongs to that callee, not the root
    db = [s for s in steps if s["kind"] == "effect" and s["target"]["k"] == "db"]
    assert db and db[0]["depth"] == 1


def test_sequence_respects_step_and_depth_caps(payload):
    from codepath.report import call_sequence

    idx = find_node(payload, "create_order")
    assert len(call_sequence(payload, idx, max_steps=2)) == 2
    assert all(s["depth"] == 0 for s in call_sequence(payload, idx, max_depth=0))


def test_sequence_survives_a_recursive_cycle(payload):
    """ping and pong call each other; a sequence must terminate."""
    from codepath.report import call_sequence

    idx = find_node(payload, "ping")
    steps = call_sequence(payload, idx, max_depth=6)
    assert steps, "a cycle should still produce steps"
    assert len(steps) < 60


def test_sequence_render_is_a_table(payload):
    idx = find_node(payload, "create_order")
    out = text_render.render_sequence(payload, [idx], color=False, charset="ascii")
    assert "SEQUENCE  create_order" in out
    assert "FROM" in out and "TO" in out and "AT" in out
    assert "touches" in out, "the high-level participant list should be present"
    assert "normalize_email" in out and "requests.post" in out
    assert all(ord(ch) < 128 for ch in out)


def test_sequence_render_keeps_the_call_name_when_a_url_is_long(payload):
    """The effect code and call identify the step; a URL is what gets cut."""
    idx = find_node(payload, "create_order")
    out = text_render.render_sequence(
        payload, [idx], color=False, charset="ascii", width=80
    )
    assert "HTTP requests.post" in out


def test_sequence_render_handles_a_leaf(payload):
    idx = find_node(payload, "health")
    out = text_render.render_sequence(payload, [idx], color=False, charset="ascii")
    assert "calls nothing" in out


def test_cli_seq_all_entrypoints(capsys):
    assert main(["seq", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert out.count("SEQUENCE") >= 2


def test_cli_seq_one_symbol(capsys):
    assert main(["seq", "create_order", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert out.count("SEQUENCE") == 1
    assert "create_order" in out


def test_cli_seq_json(capsys):
    assert main(["seq", "create_order", str(FIXTURE), "-f", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["root"] == "sample_app.api.create_order"
    steps = data[0]["steps"]
    assert [s["line"] for s in steps if s["depth"] == 0] == [27, 28, 29]
    assert any(s["effect"] == "http" for s in steps)


def test_cli_seq_unknown_symbol_exits_2(capsys):
    assert main(["seq", "definitely_not_here", str(FIXTURE)]) == 2


def test_ascii_charset_survives_non_ascii_source(tmp_path):
    """The ascii promise covers the whole output, not just our own glyphs.

    Analysed code carries text we did not choose — docstrings, URLs, labels —
    and any of it may be non-ASCII.
    """
    from codepath import scan_project

    (tmp_path / "app.py").write_text(
        'import requests\n\n\n'
        'def fetch_données():\n'
        '    """Récupère les données — naïvely, with a café ☕ and «quotes»."""\n'
        '    return requests.get("https://exämple.test/données")\n\n\n'
        'def main():\n'
        '    return fetch_données()\n\n\n'
        'if __name__ == "__main__":\n'
        '    main()\n',
        encoding="utf-8",
    )
    report = scan_project([str(tmp_path)])
    for renderer in (
        lambda: text_render.render(report, color=False, charset="ascii"),
        lambda: text_render.render_sequence(
            report, [find_node(report, "main")], color=False, charset="ascii"
        ),
    ):
        out = renderer()
        offenders = {ch for ch in out if ord(ch) >= 128}
        assert not offenders, f"non-ASCII leaked through: {offenders}"


def test_unicode_charset_keeps_non_ascii_source_intact(tmp_path):
    from codepath import scan_project

    (tmp_path / "app.py").write_text(
        'def café():\n    return 1\n\n\ndef main():\n    return café()\n\n\n'
        'if __name__ == "__main__":\n    main()\n',
        encoding="utf-8",
    )
    report = scan_project([str(tmp_path)])
    out = text_render.render(report, color=False, charset="unicode")
    assert "café" in out, "unicode mode must not mangle real identifiers"


def test_cli_seq_file_is_pure_ascii(tmp_path):
    target = tmp_path / "seq.txt"
    assert main(["seq", str(FIXTURE), "-o", str(target)]) == 0
    assert all(ord(ch) < 128 for ch in target.read_text())


# -------------------------------------------------------------------- legend


def test_inline_legend_lists_only_symbols_present(payload):
    flow = _flow_section(text_render.render(payload, color=False, charset="ascii"))
    header = flow.splitlines()[0]
    assert "entry" in header and "route" in header and "risk" in header
    assert "HTTP" in header and "DB" in header and "LLM" in header
    assert "CLOUD" not in header, "the fixture makes no cloud calls, so it must not appear"


def test_no_legend_suppresses_it(payload):
    header = _flow_section(
        text_render.render(payload, color=False, charset="ascii", show_legend=False)
    ).splitlines()[0]
    assert "HTTP" not in header


def test_legend_chart_covers_every_behaviour_code():
    from codepath.render.display import EFFECT_CODES

    out = text_render.render_legend(color=False, charset="ascii")
    for code in set(EFFECT_CODES.values()):
        assert code in out, f"{code} missing from the reference chart"
    assert "STRUCTURE" in out and "STATUS" in out and "BEHAVIOUR" in out


def test_legend_chart_is_pure_ascii_in_ascii_charset():
    out = text_render.render_legend(color=False, charset="ascii")
    assert all(ord(ch) < 128 for ch in out)


def test_cli_legend_command(capsys):
    assert main(["legend"]) == 0
    out = capsys.readouterr().out
    assert "codepath symbol reference" in out
    assert "HTTP" in out


def test_cli_style_classic(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--style", "classic"]) == 0
    assert "◆" not in capsys.readouterr().out


def test_cli_no_legend(capsys):
    assert main(["scan", str(FIXTURE), "-f", "text", "--no-legend"]) == 0
    header = _flow_section(capsys.readouterr().out).splitlines()[0]
    assert "HTTP" not in header


# ------------------------------------------------------------------- display


class _FakeStream:
    """A stand-in for sys.stdout that can claim to be a tty with any encoding —
    lets the destination-detection logic be tested without a real terminal."""

    def __init__(self, isatty: bool, encoding: str):
        self._isatty = isatty
        self.encoding = encoding

    def isatty(self):
        return self._isatty


def test_charset_auto_prefers_unicode_on_a_utf8_tty():
    from codepath.render.display import detect_charset

    stream = _FakeStream(isatty=True, encoding="utf-8")
    assert detect_charset(None, out_path=None, stream=stream) == "unicode"


def test_charset_auto_falls_back_on_a_non_utf8_tty():
    from codepath.render.display import detect_charset

    stream = _FakeStream(isatty=True, encoding="ascii")
    assert detect_charset(None, out_path=None, stream=stream) == "ascii"


def test_charset_auto_falls_back_when_not_a_tty():
    from codepath.render.display import detect_charset

    stream = _FakeStream(isatty=False, encoding="utf-8")
    assert detect_charset(None, out_path=None, stream=stream) == "ascii"


def test_charset_auto_is_ascii_for_a_file_regardless_of_terminal():
    from codepath.render.display import detect_charset

    stream = _FakeStream(isatty=True, encoding="utf-8")
    assert detect_charset(None, out_path="report.txt", stream=stream) == "ascii"


def test_charset_explicit_always_wins():
    from codepath.render.display import detect_charset

    stream = _FakeStream(isatty=True, encoding="utf-8")
    assert detect_charset("ascii", out_path=None, stream=stream) == "ascii"
    assert detect_charset("unicode", out_path="report.txt", stream=stream) == "unicode"


def test_color_auto_is_off_for_a_file():
    from codepath.render.display import detect_color

    stream = _FakeStream(isatty=True, encoding="utf-8")
    assert detect_color(None, out_path="report.txt", stream=stream) is False


def test_color_explicit_always_wins():
    from codepath.render.display import detect_color

    stream = _FakeStream(isatty=False, encoding="utf-8")
    assert detect_color(True, out_path=None, stream=stream) is True
    assert detect_color(False, out_path=None, stream=stream) is False


def test_layout_width_is_fixed_for_a_file(monkeypatch):
    """A saved report must not depend on the terminal it was generated in,
    or the same command produces different bytes on different machines."""
    from codepath.render.display import FILE_WIDTH, layout_width

    monkeypatch.setenv("COLUMNS", "40")
    assert layout_width("report.txt") == FILE_WIDTH
    monkeypatch.setenv("COLUMNS", "200")
    assert layout_width("report.txt") == FILE_WIDTH


def test_cli_text_file_is_width_deterministic(tmp_path, monkeypatch):
    narrow, wide = tmp_path / "a.txt", tmp_path / "b.txt"
    monkeypatch.setenv("COLUMNS", "40")
    assert main(["scan", str(FIXTURE), "-f", "text", "-o", str(narrow), "-q"]) == 0
    monkeypatch.setenv("COLUMNS", "200")
    assert main(["scan", str(FIXTURE), "-f", "text", "-o", str(wide), "-q"]) == 0
    # the embedded scan duration is genuinely variable; the layout must not be
    scrub = lambda text: re.sub(r"scanned in \d+ms", "scanned in Xms", text)  # noqa: E731
    assert scrub(narrow.read_text()) == scrub(wide.read_text())


def test_resolve_display_maps_cli_choices(monkeypatch):
    from codepath.render.display import resolve_display

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    stream = _FakeStream(isatty=False, encoding="utf-8")
    color, charset = resolve_display("always", "unicode", out_path="report.txt", stream=stream)
    assert (color, charset) == (True, "unicode")
    color, charset = resolve_display("auto", "auto", out_path="report.txt", stream=stream)
    assert (color, charset) == (False, "ascii")
