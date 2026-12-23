# OMEGA release review — 2026-12-01 JST

Verified GitHub REST releases/latest on 2026-12-01 UTC. Two tags changed since the prior radar.

## Claude Code v2.1.333
Published 2026-11-30 22:30 UTC. [Official release](https://github.com/anthropics/claude-code/releases/tag/v2.1.333).
Priority high: root REVIEW.md support, plugin validation inventory, compare-and-set file/store writes, fixes for MCP response stalls, same-name MCP server confusion, runaway hooks, rewind deletion and concurrent marketplace updates. New mod APIs can read saved project sessions, manipulate files and submit prompts; review permissions and telemetry destinations before enabling any mod. For JUCE/VST3 builds, the Linux file-watcher CPU/memory fix is promising; for KSP, test Windows file access and rewind with synthetic files. No runtime benchmarks performed.

## GBrain v0.60.789.0
Published 2026-11-30 07:52 UTC. [Official release](https://github.com/garrytan/gbrain/releases/tag/v0.60.789.0).
Priority critical: export and profile export now replace signed storage URLs with stable references or redact credentials (GST-4224). This does not guarantee arbitrary secret removal or revoke previously exposed links. Test synthetic signed URLs in Markdown, frontmatter and raw sidecars before any real export. Earlier changes included in this release add restart grace and migration backoff for resident writers, portable ChatGPT/Grok profile import/export and action lookup by request ID. Default session risk summaries, direct single-user local MCP fact correction and expanded group-folder readership change behavior: verify ACLs and disable unnecessary context injection before deployment. Never export private profiles or Vault data to the public repository. Rust engine shadow minimum changes do not justify skipping parity tests.

## Other sources
Codex rust-v0.172.0, Hermes v0.23.5 and Obsidian v1.15.1 unchanged in latest-release API. OpenAI [model notes](https://help.openai.com/en/articles/9624314-model-release-notes) target December 23 retirement of GPT-5.6 Sol in Chat and Sol/Terra in Work/Codex; audit model pins before migration. [Usage limits](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits) describe December shared allowance; account rollout not verified. No new MCP/Agent Skills specification change independently established.

## Verification and rollback
Public metadata only. No external code copied; tag-specific license/dependency audit and runtime compatibility remain pending. Prior PR head returned zero PR workflow runs and zero combined statuses, not a CI pass. Bridge PR #8 still documents SQLite FTS5, not actual GBrain integration. No private Vault access, software installation or global app changes. Revert documentation commits to roll back.