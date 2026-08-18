---
name: codepath
description: Map what a Python codebase actually does — call flow, external API calls, and functions nothing calls. Use when you need to understand an unfamiliar or agent-generated project, review a large change, find dead code, audit which external services the code talks to, or answer "what happens when X runs". Triggers on "what does this code do", "map this codebase", "find dead code", "unused functions", "what APIs does this call", "trace this function", "call graph", "code flow".
---

# codepath

Static call-flow analysis for Python. Answers questions about a codebase in one
command instead of a dozen greps, which matters most when the code was generated
faster than anyone could read it.

## Install

```bash
pip install code-path        # or: uvx --from code-path codepath
```

## Pick the command by the question

| Question | Command |
|---|---|
| What is this project, broadly? | `codepath brief --budget 2500` |
| Show me a report I can click through | `codepath scan --open` |
| What does nothing call? | `codepath dead` |
| What does it talk to over the network? | `codepath api` |
| What happens when `main` runs? | `codepath trace main --depth 5` |
| Give me a diagram for the PR | `codepath scan -f mermaid -o flow.mmd` |

## Reading the output

`brief` is the one to start with — it is Markdown sized for a context window and
covers metrics, entrypoints, a mermaid diagram, external services, and the
uncalled functions.

**Uncalled functions carry a confidence, and it matters:**

- `certain` — private or internal, no caller, no framework hook. Safe to treat as dead.
- `likely` — no caller in this project. Check for dynamic dispatch before deleting.
- `maybe` — package-level public API. An importer outside the repo may well use it.

Functions that a framework invokes (routes, CLI commands, Celery tasks, dunder
methods, abstract methods, overrides, `__all__` exports) are **excluded** from the
dead list rather than reported with low confidence, so what remains is worth
reading.

**Dead clusters** are the highest-signal finding: a group of uncalled functions
that only call each other is usually a whole feature that was built and then
orphaned. `codepath dead` prints them after the table.

## Keeping the output small

Large repositories need bounding, and there are several ways to do it:

```bash
codepath --profile quick              # ~600 nodes, no name-based guessing
codepath --focus process_payment      # only that function's neighbourhood
codepath --focus process_payment --hops 2
codepath --only dead                  # just the uncalled code and its callers
codepath --only effects               # just the code that touches the outside
codepath --max-nodes 300              # hard cap, keeps the most informative nodes
codepath --include 'src/**' --exclude-dir vendor
codepath brief --budget 1500          # cap the Markdown, not the analysis
```

## Confidence and its limits

This is static analysis of a dynamic language, so:

- Edges carry a confidence. `--strict` drops the unique-name fallback entirely —
  fewer edges, no guesses. Use it when a wrong edge would be worse than a missing one.
- Calls through `getattr`, registries, plugin systems, and string dispatch are not
  seen. If a project uses those heavily, expect false positives in the dead list.
- Pass `--entry NAME` when you know an entrypoint the detector missed.

Say which of these applies when you report findings. Do not tell someone a
function is dead without saying how confident the tool was and why.

## In CI

```bash
codepath dead --fail-on-dead 0 --confidence certain
codepath scan --fail-on-risk high -f text
```

## As an MCP server

```bash
claude mcp add codepath -- codepath mcp
```

Exposes `codepath_overview`, `codepath_dead_code`, `codepath_trace`,
`codepath_api_calls`, `codepath_find`, and `codepath_report`.

## From Python

```python
from codepath import scan_project

report = scan_project(["src"], profile="quick")
print(report["metrics"]["dead"], "uncalled functions")
for i in report["findings"]["dead"]:
    node = report["nodes"][i]
    print(node["dead"], node["module"] + "." + node["qual"], node["file"], node["line"])
```
