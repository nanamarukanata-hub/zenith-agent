---
name: deep-research
description: Conduct deep, multi-agent research on complex topics by spawning parallel subagents that independently search, analyze, and synthesize information. Use for broad surveys, multi-angle investigations, or exhaustive comparisons. Do not use for simple factual lookups.
license: Apache-2.0
metadata:
  author: Google Gemini
  origin: gemini-original
  version: "1.0.0"
---

# deep-research — ZEYIN Agent optimized upstream edition

Modified from google-gemini/demolab at 482f4ef68d6faf4daca4443aca7a63d073f8f21d, path `skills/deep-research/SKILL.md`.
Original author, metadata and license are retained; this is not a vendor release.

## Task route (load first)

Scope timeframe, deliverable, evidence requirements and uncertainty. Partition broad work into disjoint source tracks; parallelize only when approved by the host/user and supported, otherwise execute bounded sequential tracks. Prefer primary sources; validate dates, units, definitions and counterevidence. Assign stable source IDs, distinguish retrieved excerpts from full-page verification; never invent citations or quotes. Stop at diminishing returns or configured budget, target consequential gaps once, and record unresolved contradictions. Synthesize in requested language with claim-linked citations and calibrated confidence; no fake subagents or verification. Read original workflow for expanded source-track orchestration.

## Progressive disclosure

The complete original is preserved in `UPSTREAM-SKILL.md` (Git blob `840a26b78cb9c270529560fe009b686b91e48b4c`).
Read the relevant original sections and existing references/scripts before running its
specialized workflows. The compact route does not replace tool-specific instructions,
precedence rules, license conditions, or required checks. If the task is complex or
the abbreviated route is insufficient, load the corresponding original sections.
Never invent unavailable tools or run unreviewed scripts. Report unavailable checks.
