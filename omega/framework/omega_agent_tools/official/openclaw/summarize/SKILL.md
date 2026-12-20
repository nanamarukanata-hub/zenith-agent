---
name: summarize
description: "Summarize or transcribe URLs, YouTube/videos, podcasts, articles, transcripts, PDFs, and local files."
homepage: https://summarize.sh
metadata:
  {
    "openclaw":
      {
        "emoji": "🧾",
        "requires": { "bins": ["summarize"] },
        "install":
          [
            {
              "id": "brew",
              "kind": "brew",
              "formula": "steipete/tap/summarize",
              "bins": ["summarize"],
              "label": "Install summarize (brew)",
            },
          ],
      },
  }
---

# summarize — ZEYIN Agent optimized upstream edition

Modified from openclaw/openclaw at 780a73a176d218c1420311693e9e8f4def8c571a, path `skills/summarize/SKILL.md`.
Original author, metadata and license are retained; this is not a vendor release.

## Task route (load first)

Choose summary versus transcript based on actual user goal and accessible source. Verify acquisition, timestamps, language and scope, mark missing passages and avoid invented quotes. Preserve citations and source distinction, use selected excerpts and bounded context, and avoid transmitting private files to external services without approval.

## Progressive disclosure

The complete original is preserved in `UPSTREAM-SKILL.md` (Git blob `952d08c11df6464ba518eb7e3f7b14d05454c28a`).
Read the relevant original sections and existing references/scripts before running its
specialized workflows. The compact route does not replace tool-specific instructions,
precedence rules, license conditions, or required checks. If the task is complex or
the abbreviated route is insufficient, load the corresponding original sections.
Never invent unavailable tools or run unreviewed scripts. Report unavailable checks.
