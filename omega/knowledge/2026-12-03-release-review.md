# 2026-12-03 JST release review

Verified public GitHub latest-release records (2026-12-02 UTC). Upstream tags, not installed versions.

- [Codex rust-v0.173.0](https://github.com/openai/codex/releases/tag/rust-v0.173.0) — 2026-12-02 02:16 UTC
- [Claude Code v2.1.334](https://github.com/anthropics/claude-code/releases/tag/v2.1.334) — 2026-12-01 22:12 UTC
- [Hermes Agent v0.23.6](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.6) — 2026-12-02 05:35 UTC
- [GBrain v0.60.794.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.794.0) — 2026-12-02 02:30 UTC
- [Obsidian v1.15.1](https://github.com/obsidianmd/obsidian-releases/releases/tag/v1.15.1) — 2026-11-12 15:43 UTC

## Evaluation and adoption gates

- Codex: MCP connection sharing now defaults on; synchronous supported hooks can block tool execution on failure. Test identity isolation, old initialize-first servers, failed hooks, policy refresh and daemon update controls before adoption.
- Claude Code: fixes worktree branch selection and loss of unpushed commits; folder-level REVIEW.md, gateway config validation and runner timeouts. Test worktree recovery, mTLS and hook idempotency (SessionStart can be delivered twice).
- Hermes: v0.23.6 rolls up 586 PRs; Feishu/Lark, QQ, DingTalk and Weixin move to plugins; ByteRover and RetainDB removed. Test gateway, memory provider migration, cron and Discord before any upgrade. Installer desktop unchanged; curated notes deferred to v0.24.0.
- GBrain: v0.60.794.0 follows v0.60.793.0; patched S3 XML dependency (GHSA-7cfw-w2rf-f3jc), owner-only skill follow and hash-bound team sharing proposals, opt-in inline fact extraction, expanded temporal queries, Codex MCP subtable preservation. Keep extraction and publishing disabled pending synthetic-data privacy, cost, revocation, local precedence and rollback tests. Hash validation does not establish trust in executable content.
- Obsidian: unchanged GitHub tag; distribution channel still needs independent confirmation.

## Other official sources
- [OpenAI release notes](https://help.openai.com/en/articles/6825453-chatgpt-release-notes): December 2 rollout entry; exact Deep Research feature details not established.
- [Connected apps](https://help.openai.com/en/articles/11487775-connected-apps-in-chatgpt): eligible Work tasks can react to authorized GitHub PR activity; permissions and approvals still apply.
- [MCP Skills working session](https://meet.modelcontextprotocol.io/2026/12/skills-over-mcp-working-session-bi-weekly--TSHLzDB43NLr): December 1 discussion, not evidence of a new mandatory specification. Agent Skills independent specification delta not verified.

## OMEGA impact
Prioritize fail-closed MCP hooks, isolated worktrees for JUCE/VST3 and KSP, and private skill synchronization tests. No measured DSP or mix-quality improvement. PR #8 remains a SQLite FTS5 local index, not GBrain integration. No private Vault read or write. No external code imported; tag-specific license/dependency audit and runtime tests pending. Documentation-only proposal in existing draft PR #10; revert these documentation commits to roll back. No app, model, plugin or runtime upgrade.
