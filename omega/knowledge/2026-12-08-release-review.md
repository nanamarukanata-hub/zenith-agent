# OMEGA release review — 2026-12-08 JST

Official GitHub releases/latest checked 2026-12-07 UTC; three tags changed since the recorded December 2 UTC baseline. Upstream versions, not installations.

- [Codex rust-v0.174.0](https://github.com/openai/codex/releases/tag/rust-v0.174.0): signed remote plugin archive verification, symlink/junction sandbox enforcement, read-only resume and exec approval fixes. Test Windows junctions and noninteractive approval denial with synthetic files.
- [Claude Code v2.1.339](https://github.com/anthropics/claude-code/releases/tag/v2.1.339): account/organization switch warning, worktree retention, mixed CRLF/LF preservation, recurring task fixes, Japanese permission prompt input, Windows cloud-drive config protection. Built-in auto-mode safety check retirement warning requires gateway-specific review; do not disable account warnings or assume replacement checks exist. Windows worktree MCP registration behavior changed.
- [GBrain v0.60.809.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.809.0): latest stable notes describe fact extraction and history improvements, PGLite lock recovery, binary update integrity, and conservative trust caps. Routine writes now advertise destructiveHint=false; this annotation is not authorization. Enforce independent write policy. OpenClaw context folding is not verified for Hermes. Intermediate release audit remains incomplete.
- [Hermes v0.23.6](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.6) and [Obsidian v1.15.1](https://github.com/obsidianmd/obsidian-releases/releases/tag/v1.15.1) unchanged in latest API. [Obsidian changelog](https://obsidian.md/changelog/) lists 1.16.0 Catalyst on Dec 2; keep public channel separate.
- [ChatGPT release notes](https://help.openai.com/en/articles/6825453-chatgpt-release-notes): Dec 3 direct plugin editing for authorized editors; review sharing and version drift. [Model notes](https://help.openai.com/en/articles/9624314-model-release-notes): Dec 23 target retirement of selected GPT-5.6 models; audit pinned model IDs. No new mandatory MCP/Agent Skills migration established.

## License and adoption
Root license blobs unchanged between recorded and new tags: Codex Apache-2.0 (4606e72e042564097e8780d66c1d4dcb611869bd), GBrain MIT (35029511144443297cad2d26e4bac17d0e352f93), Claude Code LICENSE.md commercial terms/all rights reserved (645a5d67c6d1e16437bec850dad5bd3b6c81f77c). Dependency and intermediate-release audits incomplete; no upstream code copied.

Priority: sandbox and approval regression, GBrain independent write authorization and recovery, Claude worktree and scheduler tests. DTM value: protect audio projects, preserve KSP/C++ files, improve versioned knowledge retrieval. No measured DSP or sound quality improvement.

PR #8 remains SQLite FTS5 based, not real GBrain integration. PR #10 previous HEAD cbab1e7adc8a9d4ea0c019154ac3a838b35f9970 returned zero workflow runs and zero combined statuses (pending). Do not merge on that evidence. Documentation only; runtime tests not run. Rollback by reverting documentation commits. No private Vault access, app installation or global plugin changes.
