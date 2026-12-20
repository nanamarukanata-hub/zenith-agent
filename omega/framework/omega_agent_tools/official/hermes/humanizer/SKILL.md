---
name: humanizer
description: "Humanize text: strip AI-isms and add real voice."
version: 2.5.1
author: Siqi Chen (@blader, https://github.com/blader/humanizer), ported by Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [writing, editing, humanize, anti-ai-slop, voice, prose, text]
    category: creative
    homepage: https://github.com/blader/humanizer
    related_skills: [songwriting-and-ai-music]
---

# humanizer — ZEYIN Agent optimized upstream edition

Modified from NousResearch/hermes-agent at 050b618bfbc732d0c5c8ad3994a3bd121758d752, path `skills/creative/humanizer/SKILL.md`.
Original author, metadata and license are retained; this is not a vendor release.

## Task route (load first)

Preserve source meaning, viewpoint, voice, facts, named entities and intentional rhetorical patterns. Detect language and genre first. Japanese fiction: vary sentence endings and paragraph lengths organically; eliminate rote contrasts, repeated reactions and short-sentence/line-break inflation; maintain viewpoint knowledge, character-specific dialogue, sensory cause and effect, subtext, and scene progression. English fiction: favor idiomatic diction, concrete verbs, natural dialogue, viewpoint, sentence rhythm and selective detail; avoid generic intensifiers and translated-sounding syntax. For both, retain deliberate stylistic effects, do not invent opinions, experiences or facts in factual writing, and do not claim AI-authorship detection. For novel edits preserve canon, chapter boundary, character agency and requested density. Use a real user-owned sample when available. Edit only problematic passages, compare factual/continuity deltas, then re-read once. Read the original 34-pattern catalog when a full audit or detailed pattern diagnosis is requested.

## Progressive disclosure

The complete original is preserved in `UPSTREAM-SKILL.md` (Git blob `74510278b1606a7b59214f42c358f0c5822b286b`).
Read the relevant original sections and existing references/scripts before running its
specialized workflows. The compact route does not replace tool-specific instructions,
precedence rules, license conditions, or required checks. If the task is complex or
the abbreviated route is insufficient, load the corresponding original sections.
Never invent unavailable tools or run unreviewed scripts. Report unavailable checks.
