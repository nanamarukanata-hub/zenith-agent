# ZEYIN Agent

**A CLI suit that any coding or writing AI can board.** The suit, not the model,
holds the standards, the memory, the tools and the checks.

A seat is an AI command-line tool such as Claude Code, Codex or opencode. ZEYIN
previews every job before it runs, gives each seat an independent clone to work
in, has a reviewer from a different model family check the result, and lets you
reject anything by your own standard. Stopping is verified, every step goes into
one audit ledger, and accepting a result recomputes the verdict from the saved
evidence.

## Install

Linux (x86_64), Python 3.10 or newer, Git 2.30 or newer. Verifying a stop needs
write access to cgroup v2; without it ZEYIN still runs and reports a stop as
unconfirmed.

```sh
curl -fsSLO https://raw.githubusercontent.com/nanamarukanata-hub/zeyin-agent/zeyin-agent-v0.25.0/omega/framework/install.sh
less install.sh   # read it first: it downloads one pinned release and checks it against SHA256SUMS
sh install.sh     # installs into ~/.local/share/zeyin/venv; no sudo, no PATH or shell-file changes
```

Or by hand:

1. Download the wheel (`.whl`) and `SHA256SUMS` from the
   [latest release](https://github.com/nanamarukanata-hub/zeyin-agent/releases).
2. Check them with `sha256sum -c SHA256SUMS`. Install only if it says OK.
3. Install the wheel into a dedicated virtual environment and run `zeyin selfcheck`.

From a checkout of this repository: `python -m pip install ./omega/framework`.

## First run

Start `zeyin` in a terminal. Type `/menu` for shortcuts. Try `/write Draft a short opening scene` and inspect the preview before execution. See [interactive commands](omega/framework/QUICKSTART.md).

```sh
zeyin seat probe claude --execute --write   # try a seat once in a throwaway folder; issues a card
zeyin team "Fix the sign in add()" --repo ./calc --test "python -m unittest" --disposable
                                            # prints the plan and a digest; nothing runs yet
zeyin team "Fix the sign in add()" --repo ./calc --test "python -m unittest" --disposable \
  --execute --expect-plan <digest> --allow-edits
zeyin run show <run>
zeyin accept <run>                          # owner only
zeyin stop --now <run>                      # works even when the ledger or the screen is broken
```

`zeyin watch` runs the offline health checks (audit chain, unknown results, scheduler, tools, distribution, seat expiry, disk) and keeps the result; `zeyin env service --boot --execute` runs it hourly, and `zeyin status` shows how old the last result is.

Other AIs can board through MCP: `zeyin mcp config --host claude` (or `codex`, `opencode`, `json`) prints how to register it. Every MCP tool maps to one fixed `zeyin` command and runs as the `bridge` origin, which cannot accept, approve, publish or change rules.

Until you list your protected services in `~/.zeyin-agent/protected.yaml`, jobs
run only on disposable repositories. Machine-only settings (protected services,
seat paths, memory sources, private words) live in `~/.zeyin-agent` and are never
published. See [installation](omega/framework/docs/INSTALL.md).

## What it guarantees

| | |
| --- | --- |
| Failures are visible | 24 failure classes, each with a reason, evidence and the next action; 12 exit codes; a failed command points to its runbook (`zeyin runbook`) |
| You can stop it | `zeyin stop` confirms through cgroup v2 that no child is left, or says it could not |
| Results are verified | tests or text checks (G1), then a reviewer from another model family (G2); `zeyin verify` recomputes without calling a model |
| Your standard decides | reject anything; a rejection becomes a rule only after it is replayed against past accepted work |
| Runs are reproducible | seats are pinned YAML with a card per version, binary, model and persona; `zeyin env capture` writes down every tool on a machine (npm, uv, binaries by hash), `zeyin env apply` builds them again, `zeyin backup restore` brings the suit's home back into a new folder, `zeyin env rebuild` takes a machine from that folder back to a passing selfcheck, stopping at the first failing step, and `zeyin env service --boot` brings the scheduler back after every reboot |
| Permissions and audit | owner, pilot, bridge, scheduler and unknown origins; three approval tiers; one hash-chained ledger; changes to the machine itself are refused from unknown origins and recorded |

The 0.17 commands (`tui`, `dashboard`, `harness`, `/search` and the rest) are
kept under `zeyin legacy`. ZEYIN Novel is under `zeyin novel`
([guide](omega/framework/NOVEL.md)).

## Status

0.25 is a preview. The second-day acceptance run and a third model family are
still open. The new engine and its tests run on Linux only.

## Documentation

- [Installation](omega/framework/docs/INSTALL.md)
- [Decisions](omega/framework/docs/DECISIONS.md)
- [Changelog](omega/framework/CHANGELOG.md)
- [For AI pilots](omega/framework/AGENTS.md)
- [ZEYIN Novel](omega/framework/NOVEL.md)
- 0.17 and earlier: [CLI reference](omega/framework/README.md),
  [team guide](omega/framework/TEAM.md),
  [terminal design](omega/framework/TERMINAL-DESIGN.md),
  [verification record](omega/framework/VERIFICATION.md)

## License

See [LICENSE](LICENSE) and the [framework license](omega/framework/LICENSE).
Existing copyright notices and upstream licenses are retained in the source tree.
