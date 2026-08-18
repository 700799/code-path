# codepath

**See what your code actually does.** `codepath` reads a Python project and
produces a call-flow map, an inventory of every external service it talks to, and
a list of the functions nothing calls — as an interactive HTML report, as
Markdown sized for an agent's context window, or as JSON.

It exists for a specific situation: an agent wrote a lot of code, it appears to
work, and nobody has read all of it. The questions that matter then are *what
runs*, *what does it reach out to*, and *what is just sitting there* — and those
are exactly the questions a directory listing cannot answer.

![The codepath report](https://raw.githubusercontent.com/700799/code-path/main/docs/report-dark.png)

## Install

```bash
pip install code-path
```

or run it without installing:

```bash
uvx --from code-path codepath
```

Pure standard library — no dependencies, Python 3.9+.

## Start here

```bash
codepath --open                  # scan . and open the report in a browser
codepath src -f text             # dashboard + call flow, on screen or -o file.txt
codepath brief --budget 2500     # Markdown digest for pasting into an agent
```

Point it at a path, a repository URL, or an archive — all three work the same way:

```bash
codepath https://github.com/org/repo -f text   # clone, scan, report, clean up
codepath org/repo@v2.1 --open                  # GitHub shorthand, at a tag
codepath ./dist/project.tar.gz -f text         # a release archive
```

A remote source is shallow-cloned to a temporary directory and removed
afterwards (`--keep` retains it). **Nothing fetched is ever imported or
executed** — codepath reads file text and runs `ast.parse` over it, which is
the whole analysis. That is what makes it reasonable to point at a repository
nobody has read yet. See [SECURITY.md](SECURITY.md).

## The report

The HTML report is one self-contained file — no build step, no CDN, works from
`file://` and inside a sandboxed viewer.

**A dashboard across the top.** One hero number (what fraction of your functions
anything actually reaches) and eight tiles: functions, uncalled, dead clusters,
external calls, routes exposed, risk flags, call cycles, max complexity. Every
tile is a filter — click it to jump to the matching list.

**A graph that starts small and grows.** This is the part that makes large
codebases workable. The canvas opens with just the entrypoints; every node shows
a `+n` badge counting what is hidden beneath it, and clicking fans out one level.
Nothing renders until you ask for it, so the payload can describe tens of
thousands of functions while the DOM holds a few hundred. Switch to **module
level** for a whole-system view, then drill back down.

**A detail panel that explains.** Select any function to get its signature,
docstring, complexity, callers, callees, and the external calls it makes.
Press **Explain flow** and you get a Markdown walkthrough of everything
downstream — the steps, the services each one touches, file and line for each —
with a Copy button. That output is written to be pasted straight into an agent
or a pull request.

## The terminal report

`-f text` isn't a stripped-down version of the HTML report — it's a full
display built for a terminal, and it degrades safely wherever it ends up.

**The call flow, as a dense ASCII rail.** A CALL FLOW section fans out from
every entrypoint — the text equivalent of the `+n` badges in the HTML canvas —
one line per function, with underscore leaders pulling the eye to `file:line`
and every column landing in the same place so it scans vertically. A box header
groups each entrypoint into a card:

```
  CALL FLOW                              ◆ entry  ▸ route  ! risk  DB HTTP LLM

  ┌─ ◆ create_order ───────────────────── api.py:26        ▸ POST /orders
  │  ├─→ normalize_email _______ util.py:4
  │  ├─→ OrderStore.insert _____ store.py:11   DB
  │  └─→ _notify_warehouse _____ api.py:43     HTTP     ! tls-disabled
  ╵
  ┌─ ◆ summarize_order ────────────────── api.py:34        ▸ GET /orders/{id}
  │  └─→ OrderStore.fetch ______ store.py:16   DB
  │      └─→ OrderStore._row_to_dict _ store.py:20
  ╵
```

Four layouts via `--style`: **`hybrid`** (above, the default — box headers over
a dense rail), **`dense`** (rail only, no cards), **`box`** (a fully closed
Unicode wireframe panel per entrypoint) and **`classic`** (a plain indented
tree). All four degrade to pure ASCII.

Behaviour codes (`HTTP`, `LLM`, `DB`, `PROC`, …) say what each function reaches
out to, `▸` marks what the outside world can call, and `!` flags a risk on the
line that owns it. Types and behaviours are colour-coded on a terminal, but
colour is only ever a second channel — every symbol and code reads identically
in black and white, so nothing is lost in a pipe, a file, or a ticket.

The key is printed automatically in the section header, listing only the
symbols this particular report actually used. `codepath legend` prints the full
reference chart:

```bash
codepath legend            # every symbol, every behaviour code, the colour map
```

A node already shown under an earlier entrypoint collapses to a repeat marker
instead of re-expanding, so overlapping call paths never blow up the output —
even on a 300,000-line codebase the whole report stays under 200 lines.
`--tree-depth N` controls how far it fans out (default 3), `--no-flow` drops
the section, `--no-legend` drops the key, and `--style classic` returns to a
plain indented tree.

**Genuinely portable by default.** Write it to a file (`-o report.txt`) and it
auto-degrades to plain 7-bit ASCII with no color — safe to paste into an
email, a ticket, or a PR description without anyone needing a particular
terminal, font, or program. An interactive, Unicode-capable terminal gets the
nicer look (box-drawing, color) automatically. Override either direction with
`--charset unicode|ascii` and `--color always|never` when the auto-detection
guesses wrong:

```bash
codepath scan -f text                                  # dashboard + call flow on screen
codepath scan -f text -o report.txt                     # same thing, guaranteed portable
codepath scan -f text -o notes.txt --charset unicode     # keep the pretty look in a file
codepath scan -f text --style box                        # full wireframe panels
codepath trace create_order --depth 5 -o trace.txt       # one function's flow, to a file
```

## Sequence tables

The call graph answers *what can this reach*. `codepath seq` answers a
different question — *what does it do, and in what order* — as a plain-text
sequence diagram:

```
  SEQUENCE  create_order   ▸ POST /orders
            api.py:26

            touches  sample_app.util · sample_app.store · sqlite · requests

     #  FROM                   TO                                      AT
    ──  ───────────────────    ──────────────────────────────────────  ───────────
     1  create_order         → normalize_email                         api.py:27
     2  create_order         → OrderStore.insert                       api.py:28
     3    OrderStore.insert  ⇒ DB sqlite3.connect.execute              store.py:13
     4  create_order         → _notify_warehouse                       api.py:29
     5    _notify_warehouse  ⇒ HTTP requests.post  https://warehouse…  api.py:44
```

Project calls (`→`) and external effects (`⇒`) are merged into one stream
ordered by source line, and indentation shows what happened inside a callee.
The `touches` line is the high-level view: which modules and services take
part, in the order they first appear.

```bash
codepath seq                          # every entrypoint
codepath seq create_order             # one function
codepath seq handler --depth 6 --steps 80
codepath seq -f json                  # the same steps as data
```

Order comes from the source, so a branch not taken still appears and a loop
appears once — the output says so rather than implying otherwise.

## Commands

| Command | What you get |
|---|---|
| `codepath scan` | the full report — `-f html\|json\|md\|text\|mermaid\|dot` |
| `codepath brief` | Markdown digest, budgeted with `--budget TOKENS` |
| `codepath dead` | the uncalled functions, with confidence and reason |
| `codepath api` | every outbound call and every inbound route |
| `codepath trace SYMBOL` | the call tree under one function |
| `codepath seq [SYMBOL]` | what happens in order, as a sequence table |
| `codepath legend` | what every symbol, code, and colour means |
| `codepath init` | propose a `codepath.toml` from a real scan |
| `codepath mcp` | run as an MCP server over stdio |
| `codepath init-skill` | install the Claude Code skill into this repo |

## Keeping it small

Real projects are large, so every stage can be told to do less:

```bash
codepath --profile quick               # ~600 nodes, no name-based guessing
codepath --focus process_payment       # only that function's neighbourhood
codepath --focus process_payment --hops 2
codepath --only dead                   # just the uncalled code and its callers
codepath --only effects                # just the code that touches the outside
codepath --max-nodes 300               # hard cap, keeps the most informative nodes
codepath --include 'src/**' --exclude-dir vendor --tests
codepath --jobs 8                      # parse in parallel
```

Profiles are presets over those knobs: `quick` (fast, conservative),
`standard` (default), `deep` (everything, including tests). When the graph is
capped, the report says so and reports how many nodes were dropped — it never
silently truncates.

**The repository's own conventions are honoured.** Files your `.gitignore`
excludes are not scanned, so generated protobuf modules and vendored code do
not turn up as dead-code findings nobody should act on. That comes from asking
git (`git ls-files --cached --others --exclude-standard`) rather than
reimplementing gitignore semantics, so `.git/info/exclude` and global excludes
work too. `--no-vcs-ignore` scans everything.

**Reviewing a branch?** `--since main` narrows the report to files that
changed:

```bash
codepath --since main -f text        # findings in this branch's changes only
```

The *whole project* is still analysed. Parsing only the changed files would
leave every call into unchanged code unresolved and report the codebase as
almost entirely dead — so `--since` filters what is reported, never what is
examined, and the metrics carry both counts.

## Configuration

Settings live in `[tool.codepath]` in `pyproject.toml`, or in a
`codepath.toml`. Command-line flags always win, so CI and local runs can share
a baseline without fighting over it.

`codepath init` writes that file *from a real scan* rather than as a blank
template — the entrypoints it actually detected, and a `fail_on_dead` baseline
set to the project's current count, so a CI gate can be adopted today and
tightened later instead of demanding the backlog be cleared first:

```bash
codepath init --dry-run     # see what it proposes
codepath init               # write codepath.toml
```

## What it finds

**Uncalled functions, with a confidence level you can act on.** This is the
headline, and the reason it is trustworthy is that it says *why*:

- `certain` — private (leading underscore) and never called. Safe to treat as dead.
- `likely` — no caller in this project. Check for dynamic dispatch first.
- `maybe` — public API of a public class or package. An importer outside the repo may use it.

Anything a framework invokes is **excluded** rather than reported at low
confidence: routes, CLI commands, Celery tasks, dunder methods, abstract methods,
`__all__` exports, base-class overrides, and method families dispatched by name
(a class with several `visit_*` or `handle_*` methods is calling them through
`getattr`, and codepath knows that). What is left is worth reading.

**Dead clusters.** A group of uncalled functions that only call each other is
usually a whole feature that was built and then orphaned — the single most useful
thing to find in agent-generated code.

**External calls**, resolved through imports and variable types, so
`client = OpenAI()` followed by `client.chat.completions.create(...)` is
recognised as an LLM call. Covers HTTP clients, model providers, databases and
vector stores, cloud SDKs, queues, subprocesses, and filesystem writes — with the
literal URL where one is in the source.

**Inbound surface.** FastAPI/Flask/Starlette routes, Click/Typer commands, Celery
tasks, Lambda handlers — the ways the outside world gets in.

**Risk flags.** `shell=True`, `verify=False`, `eval`, `exec`, `pickle.loads`,
`yaml.load` without a safe loader, and similar, each with a file and line.

**Structure.** Call cycles, complexity hotspots, over-long functions, stub bodies,
probable duplicate helpers, and modules nothing imports.

## For agents

Install the skill so Claude Code knows when and how to reach for this:

```bash
codepath init-skill
```

Or wire it up as an MCP server:

```bash
claude mcp add codepath -- codepath mcp
```

That exposes `codepath_overview`, `codepath_dead_code`, `codepath_trace`,
`codepath_api_calls`, `codepath_find`, and `codepath_report`. The MCP server
speaks JSON-RPC over stdio directly, so it needs no extra packages.

## From Python

```python
from codepath import scan_project

report = scan_project(["src"], profile="quick")
print(report["metrics"]["dead"], "uncalled functions")

for i in report["findings"]["dead"]:
    fn = report["nodes"][i]
    print(fn["dead"], f'{fn["module"]}.{fn["qual"]}', f'{fn["file"]}:{fn["line"]}', fn["why"])
```

The payload is plain JSON — nodes, index-addressed edges, modules, metrics, and
findings. It is the same structure the HTML report consumes.

## In CI

```bash
codepath dead --confidence certain --fail-on-dead 0
codepath scan --fail-on-risk high -f text
codepath dead --since origin/main --fail-on-dead 0   # only what this branch added
```

`codepath init` sets the baseline for you, so the gate can go in before the
backlog is cleared.

## What it cannot see

This is static analysis of a dynamic language, and the honest limits are:

- Calls through `getattr`, plugin registries, and string dispatch are invisible.
  The method-family heuristic covers the common convention; the rest will show up
  as false positives in the dead list.
- Some edges are inferred from a unique matching name across the project. Those
  carry a confidence below 1.0, render as dashed lines, and disappear entirely
  under `--strict`.
- Reachability starts from detected entrypoints *and* from every
  framework-invoked function. Pass `--entry NAME` when you know one it missed.
- Only Python is analyzed today. The analyzer is built behind a
  `LanguageProvider` interface (`src/codepath/providers/`) so a second
  language is an additive implementation, not a rewrite — but no second one
  ships yet.

Where the tool is unsure it says so, in the confidence column and in the reason
text. Please do not delete a function on a `likely` alone.

## License

MIT
