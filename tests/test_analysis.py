"""Behaviour tests pinned to the sample app in tests/fixtures.

The fixture is written to contain one of each thing we claim to find, so these
tests double as the specification for what the analyzer promises.
"""

from __future__ import annotations

import pytest
from conftest import FIXTURE

from codepath import scan_project

# ---------------------------------------------------------------- structure


def test_finds_every_module(payload):
    modules = {m["id"] for m in payload["modules"]}
    assert modules == {"sample_app", "sample_app.api", "sample_app.store", "sample_app.util"}


def test_no_parse_errors(payload):
    assert payload["findings"]["errors"] == []


def test_signatures_and_docstrings(by_name):
    store = by_name["sample_app.store.OrderStore.insert"]
    assert store["sig"].startswith("insert(self, email: str, items: list)")
    assert by_name["sample_app.util.ping"]["doc"].startswith("Mutually recursive")


def test_async_is_recorded(by_name):
    assert by_name["sample_app.api.summarize_order"]["async"] is True


# --------------------------------------------------------------- entrypoints


def test_fastapi_routes_become_entrypoints(by_name):
    for name in ("health", "create_order", "summarize_order"):
        node = by_name[f"sample_app.api.{name}"]
        assert node.get("entry"), f"{name} should be an entrypoint"
        assert node["routes"][0]["f"] == "fastapi"


def test_route_paths_are_captured(by_name):
    routes = {r["p"]: r["m"] for n in by_name.values() for r in n.get("routes", [])}
    assert routes["/health"] == "GET"
    assert routes["/orders"] == "POST"
    assert routes["/orders/{order_id}/summary"] == "GET"


# ----------------------------------------------------------------- dead code


def test_abandoned_cluster_is_flagged(payload, by_name):
    dead = {payload["nodes"][i]["name"] for i in payload["findings"]["dead"]}
    assert {"build_invoice", "_invoice_lines", "_invoice_total"} <= dead


def test_reachable_code_is_not_flagged(payload):
    dead = {payload["nodes"][i]["name"] for i in payload["findings"]["dead"]}
    for alive in ("health", "create_order", "summarize_order", "normalize_email", "insert"):
        assert alive not in dead


def test_private_uncalled_method_is_certain(by_name):
    node = by_name["sample_app.store.OrderStore._legacy_export"]
    assert node["dead"] == "certain"


def test_dead_functions_explain_themselves(payload):
    for i in payload["findings"]["dead"]:
        assert payload["nodes"][i].get("why"), "every dead finding needs a reason"


def test_dead_cluster_is_grouped(payload):
    clusters = [
        {payload["nodes"][i]["name"] for i in island}
        for island in payload["findings"]["islands"]
    ]
    assert {"build_invoice", "_invoice_lines", "_invoice_total"} in clusters
    assert {"ping", "pong"} in clusters


def test_dunder_and_framework_methods_are_not_dead(by_name):
    assert not by_name["sample_app.store.OrderStore.__init__"].get("dead")


def test_stub_detection(by_name):
    assert by_name["sample_app.store.OrderStore._legacy_export"]["stub"] is True
    assert not by_name["sample_app.util.normalize_email"].get("stub")


# ------------------------------------------------------------------- effects


def test_external_providers(payload):
    providers = set(payload["metrics"]["providers"])
    assert {"openai", "requests", "sqlite", "subprocess"} <= providers


def test_llm_call_is_attributed_to_the_right_function(by_name):
    effects = by_name["sample_app.api.summarize_order"]["eff"]
    assert any(e["k"] == "llm" and e["p"] == "openai" for e in effects)


def test_url_literal_is_captured(by_name):
    effects = by_name["sample_app.api._notify_warehouse"]["eff"]
    http = [e for e in effects if e["k"] == "http"]
    assert http and http[0]["t"] == "https://warehouse.internal.example.com/v1/orders"


def test_pathlib_construction_is_not_an_effect():
    """`Path(x)` is not I/O and should not show up as an external call."""
    report = scan_project([str(FIXTURE)], profile="standard")
    labels = {e["l"] for n in report["nodes"] for e in n.get("eff", [])}
    assert "pathlib.Path" not in labels


# --------------------------------------------------------------------- risks


def test_risk_patterns(payload):
    codes = {r["code"] for r in payload["findings"]["risks"]}
    assert {"tls-disabled", "shell-injection", "eval-use"} <= codes


def test_risk_points_at_a_real_line(payload):
    for r in payload["findings"]["risks"]:
        node = payload["nodes"][r["n"]]
        assert node["line"] <= r["line"] <= node.get("end", r["line"])


# --------------------------------------------------------------------- graph


def test_cycle_detected(payload):
    cycles = [{payload["nodes"][i]["name"] for i in c} for c in payload["findings"]["cycles"]]
    assert {"ping", "pong"} in cycles


def test_calls_resolve_through_an_instance_attribute(payload, by_name):
    """`store = OrderStore()` then `store.insert(...)` must link."""
    src = by_name["sample_app.api.create_order"]["i"]
    dst = by_name["sample_app.store.OrderStore.insert"]["i"]
    assert any(e[0] == src and e[1] == dst for e in payload["edges"])


def test_cross_module_import_resolves(payload, by_name):
    src = by_name["sample_app.api.create_order"]["i"]
    dst = by_name["sample_app.util.normalize_email"]["i"]
    assert any(e[0] == src and e[1] == dst for e in payload["edges"])


def test_fan_counts_agree_with_edges(payload):
    fan_in = {}
    for e in payload["edges"]:
        fan_in[e[1]] = fan_in.get(e[1], 0) + 1
    for node in payload["nodes"]:
        assert node["fanin"] == fan_in.get(node["i"], 0)


# ------------------------------------------------------------------ options


def test_max_nodes_trims_and_says_so():
    report = scan_project([str(FIXTURE)], max_nodes=5)
    assert len(report["nodes"]) <= 5
    assert report["meta"]["truncated"] is True
    assert report["meta"]["dropped_nodes"] > 0


def test_focus_narrows_the_graph():
    report = scan_project([str(FIXTURE)], focus="build_invoice", depth=1)
    names = {n["name"] for n in report["nodes"]}
    assert "build_invoice" in names
    assert "health" not in names


def test_only_dead_keeps_dead_code():
    report = scan_project([str(FIXTURE)], only="dead")
    assert report["findings"]["dead"]
    assert "health" not in {n["name"] for n in report["nodes"]}


def test_strict_mode_never_guesses():
    loose = scan_project([str(FIXTURE)], strict=False)
    strict = scan_project([str(FIXTURE)], strict=True)
    assert len(strict["edges"]) <= len(loose["edges"])
    assert all(len(e) < 4 or e[3] >= 0.7 for e in strict["edges"])


def test_profiles_are_ordered():
    quick = scan_project([str(FIXTURE)], profile="quick")
    deep = scan_project([str(FIXTURE)], profile="deep")
    assert quick["meta"]["options"]["max_nodes"] < deep["meta"]["options"]["max_nodes"]


def test_extra_entrypoint_makes_code_reachable():
    report = scan_project([str(FIXTURE)], entrypoints=["build_invoice"])
    names = {n["name"] for n in report["nodes"] if n.get("dead")}
    assert "build_invoice" not in names
    assert "_invoice_lines" not in names


def test_empty_directory_does_not_crash(tmp_path):
    report = scan_project([str(tmp_path)])
    assert report["metrics"]["functions"] == 0
    assert report["nodes"] == []


def test_syntax_error_is_reported_not_raised(tmp_path):
    (tmp_path / "broken.py").write_text("def oops(\n")
    (tmp_path / "fine.py").write_text("def ok():\n    return 1\n")
    report = scan_project([str(tmp_path)])
    assert len(report["findings"]["errors"]) == 1
    assert "broken.py" in report["findings"]["errors"][0]["file"]
    assert any(n["name"] == "ok" for n in report["nodes"])


@pytest.mark.parametrize("profile", ["quick", "standard", "deep"])
def test_every_profile_produces_a_usable_payload(profile):
    report = scan_project([str(FIXTURE)], profile=profile)
    assert report["schema"] == 1
    assert report["metrics"]["functions"] > 0
    assert isinstance(report["findings"]["dead"], list)
