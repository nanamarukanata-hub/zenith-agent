---
name: dream-loop
description: "Build stunning 3D scenes via a concept-art fidelity loop."
version: 1.0.0
author: Anshu Chimala (adapted by Nous Research)
license: MIT
dependencies: []
platforms: [linux, macos]
metadata:
  hermes:
    tags: [3d, games, webgl, threejs, image-generation, visual-fidelity, creative]
    category: creative
    related_skills: [p5js, claude-design, manim-video]
    upstream: https://github.com/achimala/dream-loop
---

# dream-loop — ZEYIN Agent optimized upstream edition

Modified from NousResearch/hermes-agent at 050b618bfbc732d0c5c8ad3994a3bd121758d752, path `optional-skills/creative/dream-loop/SKILL.md`.
Original author, metadata and license are retained; this is not a vendor release.

## Task route (load first)

Establish original scene target and concrete fidelity criteria. Follow concept→implementation→render→critique iteration with a bounded time/iteration budget; consult upstream scene and tool requirements before executing. Do not pretend image generation or WebGL rendering worked if unavailable. Score actual visual discrepancies and revise high-impact defects rather than endlessly regenerating.

## Progressive disclosure

The complete original is preserved in `UPSTREAM-SKILL.md` (Git blob `dc7e285d77c7685843df4c71041d6640162f1ffe`).
Read the relevant original sections and existing references/scripts before running its
specialized workflows. The compact route does not replace tool-specific instructions,
precedence rules, license conditions, or required checks. If the task is complex or
the abbreviated route is insufficient, load the corresponding original sections.
Never invent unavailable tools or run unreviewed scripts. Report unavailable checks.
