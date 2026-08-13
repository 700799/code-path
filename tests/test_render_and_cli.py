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
