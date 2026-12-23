# Release review — 2026-12-19 JST (2026-12-18 UTC)

Official GitHub releases/latest verified for all five tracked repositories. Four tags changed. Metadata only; no runtime upgrade.

- [Codex 0.179.0](https://github.com/openai/codex/releases/tag/rust-v0.179.0): fresh approval for unsandboxed retries, read-only restrictions through symlinks, recovery from transient MCP HTTP startup failures. High priority for isolated audio build workers.
- [Claude Code 2.1.353](https://github.com/anthropics/claude-code/releases/tag/v2.1.353): MCP-provided skills generally available; JSON earlier_results; fixes for rewind, concurrent edits, purge and managed sandbox regression. Verify distribution trust, version pinning and non-destructive behavior before adoption.
- [Hermes 1.0.7](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.7): 148 merged PRs and 925 changed files since 1.0.6; full curated notes deferred to 1.1.0. Hold upgrade pending compatibility and CI review.
- [GBrain 0.60.857.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.857.0): Rust facade and standalone CLI, local socket forwarding for MCP, read-only PGLite migration, full-disk write protection, unreadable-directory sync protection, opt-in temporal retrieval. Evaluate with synthetic notes, never a live private vault.
- [Obsidian 1.15.1](https://github.com/obsidianmd/obsidian-releases/releases/tag/v1.15.1): unchanged; 1.16.1 Catalyst remains separate.

License blob comparisons against recorded tags: Codex Apache-2.0, Hermes MIT and GBrain MIT unchanged. Claude Code LICENSE lookup returned 404; terms comparison unresolved. No third-party code copied. Dependency license audit pending.

Official [Agent Skills specification](https://agentskills.io/specification) and [MCP specification](https://modelcontextprotocol.io/specification/2026-07-28) reviewed; Skills over MCP is an optional extension, not universal client support. Existing local bridge is not a GBrain deployment. [OpenAI changelog](https://learn.chatgpt.com/docs/changelog) corroborates Codex 0.179.0.

Proposed acceptance checks: sandbox retry approval, symlink read-only protection, MCP recovery, skill provenance and pinning, rewind preserving unrelated edits, disk-full and unreadable-directory synthetic fixtures, JUCE/DSP build and numerical regression checks. No runtime tests executed. No audio quality improvement measured. Existing draft PR check-runs returned zero before update; do not merge on that basis. Rollback: revert documentation commits. No private vault access or software installation.
