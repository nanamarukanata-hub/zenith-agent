# ZEYIN Agent 0.31.0 · Linux preview

Finish or stop all running jobs with their original version before upgrading. Keep the ZEYIN home path fixed during execution. Stop requests only target process groups created under that home by 0.30.1 or later.

Use a dedicated virtual environment. On upgrade, save the old wheel and a consistent backup of `ZEYIN_HOME` first. Start fresh previews for outstanding work. Earlier runs lack sealed plans and reply evidence. Existing adoptions remain in the ledger. Rolling back requires the matching pre-upgrade data and wheel.

## First session

Run `zeyin selfcheck`, then `zeyin status`. No model is called. In a terminal, run `zeyin` and enter `/menu`. Use `/seats` to see availability, `/use writer=NAME` to change a role, or `/use reset` to clear assignments. Configure three roles for a coding job in `~/.zeyin-agent/config.yaml` under `seats` (planner, implementer, reviewer). The reviewer must belong to a different family from the implementer.

- Check the local seat definition with `zeyin seat probe NAME`. Adding `--execute` invokes the provider several times with synthetic tasks and may consume quota. Use `--plan` for a planner, `--write` for an implementer, `--research` for sources and synthesis, and `--assets` to check that a first-time seat can find assets from AGENTS.md and the catalogue. Combine all relevant flags in a single invocation. A new card replaces the previous one. Provisional planner cards issued before 0.30 need a new probe. The base probe uses up to four calls and each flag adds up to one. Provisional cards only work on disposable jobs.
- Use `/code`, `/write`, `/research` or `/play` followed by a request. Inspect with `/plan`. Use `/edit` for editing or `/do` for reading. Each preview can be used once. `/cancel` drops it.
- `/board` shows pending approvals, pending decisions, unresolved effects, distribution and seat expiry. `zeyin --tui` opens the same data in two views. Press 1 for runs, 2 for status, Enter for details on narrow screens, PgUp/PgDn to scroll and q to exit.
- `zeyin stop --now RUN` is independent of the screen. Check for a confirmed stop. When cgroup v2 cannot be used, stop verification may be unavailable.

## Decide on a candidate

1. Use `run show RUN` in the session, then `/history`, `/gates` and `/check`. Verification replays automated gates G0–G2. It can run the job's tests, without calling a model. Only run trusted tests. Git clones separate changes but do not sandbox arbitrary code.
2. The owner inspects the saved artifact and uses `/review` to mark each active standard. To do this in the CLI, run `zeyin review RUN`, then `zeyin review RUN --candidate CID --pass ID ... --fail ID ...`. List every displayed ID exactly once. Omit an empty group. A failed item rejects this candidate. G3 is final for this candidate.
3. After G3 passes, use `zeyin accept RUN` for G4 or `zeyin reject RUN --why "reason"` to veto. For coding, `accept RUN --branch` also requests a new local branch. It does not merge it. A later veto changes the ledger head and leaves previously created Git branches intact.
4. `zeyin audit verify` checks the ledger. `zeyin acceptance history` reports recorded acceptance runs and `zeyin acceptance certify` lists what is still missing for 1.0. Live, manual and missing checks remain distinct from passes. See [certification](docs/INSTALL.md) for the records each check reads, including the restore drill (`zeyin backup drill`) and reviewer calibration (`zeyin standards judge`).

Use `zeyin --json` for a status snapshot. `zeyin help all` lists all commands. See [installation and operations](docs/INSTALL.md) for setup, the MCP bridge and recovery.
