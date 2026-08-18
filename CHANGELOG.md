# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0]

First release.

### Added

**Analysis**
- Static call-graph analysis for Python: modules, classes, functions, and the
  calls between them, resolved through imports, instance attributes and local
  variable types.
- Uncalled-function detection with a confidence level (`certain` / `likely` /
  `maybe`) and a stated reason for every finding. Framework-invoked code —
  routes, CLI commands, dunders, abstract methods, overrides, `__all__`
  exports, and name-dispatched method families such as `visit_*` — is excluded
  rather than reported at low confidence.
- Dead clusters: groups of uncalled functions that only call each other,
  usually a whole abandoned feature.
- External-call inventory across HTTP clients, model providers, databases and
  vector stores, cloud SDKs, queues, subprocesses and the filesystem, with the
  literal URL where one appears in the source.
- Inbound surface detection for FastAPI, Flask, Starlette, Click, Typer,
  Celery and AWS Lambda handlers.
- Risk flags for `shell=True`, `verify=False`, `eval`, `exec`, `pickle.loads`,
  `yaml.load` without a safe loader, and similar.
- Structure findings: call cycles, complexity hotspots, over-long functions,
  stub bodies, probable duplicate helpers, and modules nothing imports.
- Sequence analysis merging project calls and external effects in source order,
  answering "what does this do, and in what order".

**Ingestion**
- Scan a local path, a git repository URL (`codepath https://github.com/org/repo`),
  or a zip/tar archive. Remote sources are shallow-cloned to a temporary
  directory and removed afterwards unless `--keep` is passed.
- The repository's own ignore rules are honoured via `git ls-files`, so
  generated and vendored code the project already excludes does not appear as
  dead-code noise. `--no-vcs-ignore` opts out.
- `--since REF` narrows the *report* to files changed against a git ref while
  still analysing the whole project, so the call graph — and therefore the
  dead-code verdict — stays correct.
- Configuration from `[tool.codepath]` in `pyproject.toml` or a
  `codepath.toml`, with command-line flags taking precedence.
- `codepath init` scans the project and proposes a filled-in config, including
  a `fail_on_dead` baseline set to the current count so a CI gate can be
  adopted without first clearing the backlog.

**Output**
- Self-contained interactive HTML report: metrics dashboard, a call graph that
  starts collapsed at the entrypoints and fans out on click, a module-level
  view, and an "Explain flow" walkthrough with a copy button.
- Terminal report with four layouts (`hybrid`, `dense`, `box`, `classic`),
  colour-coded types and behaviours, and an auto-generated symbol key.
  `codepath legend` prints the full reference chart.
- Markdown, JSON, Mermaid and DOT output. `codepath brief --budget N` produces
  a digest sized for an agent's context window.
- Text output is viewer-agnostic: writing to a file degrades to pure 7-bit
  ASCII with no ANSI codes by default, and the layout is width-deterministic so
  the same command produces the same bytes on any machine.

**Integration**
- MCP server over stdio (`codepath mcp`) exposing `codepath_overview`,
  `codepath_dead_code`, `codepath_trace`, `codepath_api_calls`,
  `codepath_find` and `codepath_report`.
- A bundled Claude Code skill, installable with `codepath init-skill`.
- A `LanguageProvider` seam so a second language is an additive implementation
  rather than a rewrite; Python is the only provider today.

### Security
- Analysis is parse-only. codepath reads file text and runs `ast.parse` over
  it; it never imports, executes or evaluates the code it scans. Archive
  members are validated against path traversal and links before extraction,
  and git's `ext::` transport — which executes a command — is refused.

[Unreleased]: https://github.com/700799/code-path/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/700799/code-path/releases/tag/v0.1.0
