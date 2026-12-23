# 2026-12-12 release review (JST)

Official GitHub releases/latest checked 2026-12-11 UTC. Four changed tags; metadata only, not installed versions.

- [Codex rust-v0.177.3](https://github.com/openai/codex/releases/tag/rust-v0.177.3): bundled default changes to GPT-6.3 Astra; Bedrock and Vertex support, with unsupported reasoning/fast options hidden. Pin evaluation models and retest provider capabilities before adoption.
- [Claude Code v2.1.346](https://github.com/anthropics/claude-code/releases/tag/v2.1.346): fixes shared worktree deletion, CRLF search, nested AGENTS.md loading and forked skill failure reporting. New opt-in system prompt telemetry must remain disabled for private projects. Plugin uninstall may leave saved secrets; verify cleanup separately.
- [Hermes v1.0.2](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.2): desktop/CLI distribution alignment and scoped memory-provider import with undo points. Major version jump; upstream explicitly waived several desktop/update acceptance checks. Hold upgrade pending isolated Windows, gateway, cron, memory and rollback tests. [New LICENSE](https://github.com/NousResearch/hermes-agent/blob/v1.0.2/LICENSE) retains MIT text but adds third-party OAuth notice: forks need their own Google OAuth client and approval for Connect with Gemini; do not reuse upstream credentials.
- [GBrain v0.60.833.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.833.0): optional credential headers helper for Codex/Claude Code, read-only remote ping by default, remote MCP thin client without local database, safer connection replacement. Test Windows credential ACLs, token refresh, approval preservation and remote read/write separation with synthetic data. Remote mode does not establish SQLite-free server persistence.
- [Obsidian v1.15.1](https://github.com/obsidianmd/obsidian-releases/releases/tag/v1.15.1) unchanged; [1.16.1](https://obsidian.md/changelog/2026-12-09-desktop-v1.16.1/) is Catalyst early access.

License files at old/new tags compared: Codex Apache-2.0, GBrain MIT, Claude Code proprietary commercial terms (LICENSE.md) unchanged by blob SHA; Hermes changed as above. Transitive licenses and intermediate releases not fully audited. No external code imported.

DTM priorities: preserve KSP/Windows source files and JUCE worktrees, pin model for DSP regression benchmarks, protect unpublished project prompts and credentials. No measured audio quality or performance improvement. Existing bridge PR #8 is a local SQLite index, not GBrain. PR #10 previous head has zero check runs returned by GitHub; do not merge without CI evidence.

Validation: five release records and four license pairs retrieved; documentation only. Runtime tests not run. No private Vault access, installation, global plugin or app change. Rollback: revert documentation commits.
