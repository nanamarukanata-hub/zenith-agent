# Zenith Agent changelog

## 0.15.1 — 2026-12-20

- Add isolated local Mem0/Ruri worker and optional official Skills SDK discovery.

## 0.15.0 — 2026-12-20

- Add zenith learn for scoped journals, opt-in discovery, Mem0 JSON import,
  non-destructive review and evidence-backed proposals. See [LEARNING.md](LEARNING.md).

## 0.14.0 — 2026-12-20

- Add project and episode scoped recall, incremental indexing, optional local E5 and sqlite-vec, Promptfoo fixtures and a Muse VM runbook.

## 0.13.0 — 2026-12-20

- Local RustXNG API adapter, standalone search, research routing and ZENITH 7 export.
- Concurrent rank fusion, Japanese passage windows and optional offline cross-encoder.
- See SEARCH.md for setup, data flow, validation limits and rollback.

## 0.12.0 — 2026-12-20

- Ship ZENITH 7 as zenith harness / z7 with four model profiles and six task plugins.
- Count optional evidence rows incrementally, verify the final budget, and keep
  full omission and duplicate indexes in local diagnostics. Token counting is optional.
- Add packaged task initialization and smoke tests. No automatic provider calls.

## 0.11.0 — 2026-12-20

- Direct Chat Completions routing, configurable base, model and dedicated bearer key.
  Text-only requests skip workspace schemas. Tool sessions reuse their schemas and
  avoid duplicate history serialization for byte accounting. Single-model council
  and workflow disclose their scope. Explicit native commands retain their routing.
- Accept CRLF in managed Markdown, preserve fixture bytes on Windows and synchronize
  pseudo-terminal tests on frames instead of wall-clock sleeps.

## 0.10.0 — 2026-12-19

- Fullscreen keyboard-driven TUI with searchable commands, readiness, responsive
  single/two-pane rendering, static snapshots, terminal cleanup and explicit
  command confirmation. Existing console/JSON remain available.
- Curated vendor command registry and local/native/restricted/removed distinctions;
  safe local version/help probes; goal pause/resume/cancel, explicit state changes.
- Resolve supported Windows npm shims without shell execution and validate the
  Windows UTF-16 command-line limit.
- Distinguish model execution failures from missing usage; do not claim successful
  quality comparisons when cases fail or usage is incomplete.
- Add isolated GitHub Actions matrix for Windows, macOS and Linux.
- 138 offline tests passed locally; live Codex test attempted but failed before
  an answer. See VERIFICATION.md for scope and limitations.

## 0.9.0 — 2026-12-19

- New terminal dashboard and keyboard command palette; accessible text status,
  narrow-terminal wrapping, optional ANSI, machine-readable dashboard.
- Existing native adapters, slash commands, OMEGA scripts and consent flags retained.
- Fast paths for version and doctor; lazy package exports.
- Cache hash-pinned catalog metadata and resource locks with file-change
  invalidation and caller-isolated records.
- Preserve complete upstream skill source in progressive sections, including
  preambles; improve long UTF-8 context chunking and fair JSON-aware tool result
  budget allocation.
- Profile includes terminal-specific design requirements. No extra UI dependency.
- Regression coverage and local benchmark evidence in VERIFICATION.md.

Not a new native model, proprietary UI clone, or assertion of vendor feature
parity. Live provider identity, charges, tool quality and token counts still
need real authorized accounts or local models.
