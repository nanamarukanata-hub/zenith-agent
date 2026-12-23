# OMEGA release review — 2026-11-29 JST

## Verified public upstream changes
- [Hermes v0.23.5](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.5), published 2026-11-28 03:20 UTC. Upstream reports 1,262 non-merge commits, 1,146 files and 338 merged PRs since v0.23.4. Background gateway compaction, plugin preflight, OAuth redirect pinning and profile lifecycle fixes warrant isolated tests. Installer desktop release is unchanged; full curated notes are deferred to v0.24.0. Do not bulk merge.
- [GBrain v0.60.781.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.781.0), published 2026-11-27 19:55 UTC, now returned by releases/latest. Previously monitored prerelease fixes are now in the stable release: transcript author/content-hash provenance (migrations 342/343), hidden shared Skill file publication protection, case-insensitive path collision rejection, and CLI/server build-skew handling. OpenClaw owner verification is host-specific, not proof of Hermes isolation.
- Codex v0.172.0, Claude Code v2.1.332 and Obsidian v1.15.1 unchanged in releases/latest.
- [OpenAI usage guidance](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits) still describes December shared allowance. [MCP Skills](https://modelcontextprotocol.io/extensions/skills/overview) and [Agent Skills evaluation](https://agentskills.io/skill-creation/evaluating-skills) reviewed; no new mandatory migration established.

## Adoption gates
Use synthetic notes only: test transcript rewrite followed by tag/compaction, hidden convention publication, Windows case collisions, gateway idle compaction and profile isolation. Verify database backup/restore before migrations. Pin previous versions for rollback; do not assume schema downgrade is safe. DTM value is safer retrieval of KSP/JUCE manuals and project knowledge, not demonstrated DSP or mix quality gains. No upstream code copied; tag-specific license and dependency audit remains pending.

PR #8 bridge remains a SQLite FTS5 local index, not actual GBrain integration. PR #10 pre-update HEAD had no PR-triggered workflow runs returned; CI is unverified. No code, Skills, workflow, private Vault or runtime changes. No unit tests executed; documentation-only review.
