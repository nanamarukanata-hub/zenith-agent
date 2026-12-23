# 2026-12-14 release review (JST)

Official GitHub releases/latest checked 2026-12-14 UTC. Public metadata only; no installation.

- [Hermes v1.0.3](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.3): Windows Store-style updater now drains the gateway. Older versions may fail with 0x80073D02. Release notes report 372 merged PRs and a waived failed Linux desktop E2E check. Hold deployment pending migration, gateway and Windows tests; curated notes deferred to v1.1.0.
- [GBrain v0.60.843.0](https://github.com/garrytan/gbrain/releases/tag/v0.60.843.0): bounded Postgres duplicate check after commit; near-match notices may be incomplete on timeout. v0.60.842.0 protects winning facts against concurrent extraction/expiry and improves stale supervisor PID recovery. High value for concurrent audio knowledge maintenance. Test with synthetic facts, no private vault. Intermediate releases not exhaustively reviewed.
- [Codex rust-v0.177.4](https://github.com/openai/codex/compare/rust-v0.177.3...rust-v0.177.4): composer prediction requests no longer inherit source-turn access program; source request retains selection. Upstream regression tests added; not independently run. Verify prediction and permission behavior before deployment.
- Claude Code v2.1.346 and Obsidian v1.15.1 unchanged; Obsidian 1.16.1 remains Catalyst.
- [OpenAI model notes](https://help.openai.com/en/articles/9624314-model-release-notes): December 11 API introduction of GPT-6.3 Astra; benchmark DSP/KSP/JUCE independently and pin model/configuration.
- [Voice retirement](https://help.openai.com/en/articles/20001638-retiring-advanced-and-standard-voice-in-chatgpt): December 11 retirement of legacy voice modes; no direct DSP improvement.

LICENSE blob SHA unchanged for all three changed repositories (Codex Apache-2.0; Hermes and GBrain MIT; existing Hermes OAuth caveats remain). Dependency licenses not audited. PR #10 prior head check-runs count zero; no CI pass evidence. PR #8 bridge is separate, SQLite-based, not actual GBrain. No runtime tests, code changes, private notes or credentials. Rollback: revert documentation commits.
