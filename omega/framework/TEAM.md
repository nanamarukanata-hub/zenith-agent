# ZEYIN Agent 0.17 | Teams

Start in the main checkout. Use only trusted repositories. Git worktrees isolate tracked edits but share Git metadata and host privileges. Native tools can access files, make billable requests and run code. Test discovery runs project Python. A worktree is not a security sandbox. Keep personal memory outside the repository.

| Local operation | Command |
| --- | --- |
| Inspect roles, executable discovery, memory limit | `zeyin /team` |
| Create a branch and worktree from committed HEAD | `zeyin /worktree --execute` |
| Plan, implement, test, review | `zeyin /autodev "Fix the failing case" --execute` |
| Check timeline and voice, draft, edit | `zeyin /studio "Draft scene 1" --execute` |
| Inspect sources and counterexamples, synthesize and verify | `zeyin /team-research "Compare the supplied sources" --execute` |
| Read a private run record | `zeyin /team-status RUN_ID` |
| Search a local Skills tree | `zeyin workspace skills ../skills "review"` |
| Check a single file | `zeyin workspace evidence FILE` |
| Review scoped records without printing text | `zeyin workspace review NOTES --scope WORK WORLD 12` |

## Seven operating responsibilities

1. Select a workflow and cost ceiling. Use --calls 6, --timeout 600, --retries 1 and --jobs 2 by default. Limits count invocations and seconds, not currency. Planning concurrency falls to one on low memory or unknown capacity.
2. Supply the minimum verified context. Review dates, world and episode first. No automatic Vault upload. A missing claim means unknown.
3. Discover local Skills by title and description. Inspect the selected source before use.
4. Check provider availability. Executable discovery does not prove authentication. Choose --agent codex and --reviewer claude to separate providers. Both default to separate Codex calls.
5. Parallelize read-only preparation only. One writer per run. Different runs have separate branches. Use a fresh reviewer with the task and actual artifacts.
6. No built-in push, merge or destructive rollback. A failed run stays isolated for inspection. Native CLI permissions still apply. No writes to long-term memory from team calls by this coordinator.
7. Verify SHA-256 of changed files and require a PASS verdict. Development runs unittest discovery in omega/framework when available, otherwise tests/ at repository root. Writing and research check a nonempty text deliverable. A human must check citations, accuracy and the final diff.

A run writes status.json under Git's common directory in zeyin-runs/RUN_ID.
Use the reported path for manual review, including untracked files. Repeated unchanged results, changed artifacts during review, detected branch drift or budget exhaustion stop the loop. No automatic resumption. Starting a new run always branches from the current commit.

## Migration

Use `zeyin` and ZEYIN_* settings. The legacy CLI and Python imports remain available. Existing canon fences remain readable. Keep prior installation and data backups until verification. To roll back, select the previous wheel and restore the previous launchers. No source notes or user profiles are distributed.
