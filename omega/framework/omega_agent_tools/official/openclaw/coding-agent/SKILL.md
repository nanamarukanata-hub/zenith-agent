---
name: coding-agent
description: "Delegate coding work to Codex, Claude Code, or OpenCode as background workers; not simple edits or read-only code lookup."
metadata:
  {
    "openclaw":
      {
        "emoji": "🧩",
        "requires":
          {
            "anyBins": ["claude", "codex", "opencode"],
            "config": ["skills.entries.coding-agent.enabled"],
          },
        "install":
          [
            {
              "id": "node-claude",
              "kind": "node",
              "package": "@anthropic-ai/claude-code",
              "bins": ["claude"],
              "label": "Install Claude Code CLI (npm)",
            },
            {
              "id": "node-codex",
              "kind": "node",
              "package": "@openai/codex",
              "bins": ["codex"],
              "label": "Install Codex CLI (npm)",
            },
          ],
      },
  }
---

# coding-agent — ZEYIN Agent optimized upstream edition

Modified from openclaw/openclaw at 780a73a176d218c1420311693e9e8f4def8c571a, path `skills/coding-agent/SKILL.md`.
Original author, metadata and license are retained; this is not a vendor release.

## Task route (load first)

Select a native coding worker based on task and actual installed tools; do not delegate routine edits or read-only questions unnecessarily. Capture scope, repo state, test criteria and authorized branch. Keep work isolated from uncommitted user changes, review actual worker output and test independently; never let worker publish, push or change unrelated files without explicit authorization. Report unavailable runtime instead of mimicking its output.

## Progressive disclosure

The complete original is preserved in `UPSTREAM-SKILL.md` (Git blob `245f2f7e590629ce3a7949c6683b2126e12f5040`).
Read the relevant original sections and existing references/scripts before running its
specialized workflows. The compact route does not replace tool-specific instructions,
precedence rules, license conditions, or required checks. If the task is complex or
the abbreviated route is insufficient, load the corresponding original sections.
Never invent unavailable tools or run unreviewed scripts. Report unavailable checks.
