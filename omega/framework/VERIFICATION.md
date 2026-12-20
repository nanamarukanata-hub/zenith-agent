# ZENITH Agent 0.14.0 — 2026-12-20

Linux x64 / Python 3.12 passed 169 tests and installed wheel smoke. Promptfoo
0.128.0 passed 6/6 synthetic retrieval cases in each of lexical and hybrid modes.
Verified E5 int8, sqlite-vec 0.1.9 and installed CLI through ZENITH 7 export.
No deployment to the user's VM. For recovery see MUSE-VM.md. Reinstall commit
acdaa6fed07b841a24a5b7bdddcf2b1489a457de to roll back the CLI; it lacks recall.

# ZENITH Agent 0.13.0 — 2026-12-20

Linux x64 / Python 3.12: 163 tests and installed-wheel smoke passed.
RustXNG v1.0.1 x86_64 GNU release verified against the GitHub asset digest
bab1db0b2c769a1102efee41f71bded9518539f3155aa0c215b26556d571f8e9.
A local json_engine fixture served three synthetic passages through the real binary.
On a Japanese vocal sibilance question the relevant passage rose from third to
first with the model and revision in SEARCH.md. All three reached ZENITH 7
(451 o200k_base input tokens). This is a single integration case, not a relevance
benchmark. External providers timed out in this environment; no live Web precision,
generated answer quality or general speedup is claimed. See SEARCH.md for rollback.

# ZENITH Agent 0.12.0 — 2026-12-20

155 tests and installed wheel smoke passed on Linux x64 Python 3.12.
The harness exercise includes 4 profiles × 6 workflows, pinned inputs, budget
overflow, offline CLI execution, checkpoint round trip and evidence checks.
No external provider or Muse session was used.

Compared with ZENITH 7 v1.0 using tiktoken 0.14.0 o200k_base, the synthetic
single/repeat/long cases went from 452/583/1015 to 408/489/992 input tokens.
The long case omitted 21 optional rows vs 22 before. See harness/bench.py.
A separate speed check appended 200 distinct sources to task.json
(ID S2 through S201, text 第{i}話の記録。駅の時計を確認する。 for i=0..199).
With a 12000-token budget and the tokenizer preloaded, median build time over
five warm iterations after one warmup was 88.26 ms before and 2.53 ms after.
All 201 rows fit. This measures local compilation only, not model latency or billing.
Rollback by reinstalling the previous revision 9a48b2efbb0a4260d6322bf37f2ef01beb278ff8.
Keep private generated packets and task files outside the repository.

# ZENITH Agent 0.11.0 — 2026-12-20

Linux x64 / Python 3.12. 144 unittest cases passed, including loopback HTTP
checks of preview, vendor-free routing, permission gates, custom headers,
redirect refusal, 1 POST per text command and a 2 POST write-and-finish session.
Installed wheel smoke passed for CLI, TUI, 380 commands, 13 pinned adaptations
and 10 skills. No live provider quota or model-quality measurement. Check the
GitHub Actions run for platform-specific outcomes. To revert, unset ZENITH_BASE_URL,
ZENITH_PROVIDER, ZENITH_MODEL and ZENITH_API_KEY and reinstall the previous revision.

# Integrated cross-platform CI — 2026-12-19

The revised workflow declares 21 matrix test jobs across six runner/architecture
targets and Python 3.10–3.15, plus one aggregate gate. It builds and installs the
actual wheel for each row. Local Linux x64 / Python 3.12: 138 tests passed; the
new installed-wheel smoke verified 6 adapters, 380 commands, 13 pinned bundled
adaptations and 10 Zenith skills (audit, lock, export, verify). This is not
evidence of a remotely executed matrix. The last observed fork Actions state
was suspended; actual GitHub Actions results remain authoritative.
See [CI.md](CI.md) for scope and rollback.

---

# Zenith Agent 0.10.0 — verification (2026-12-19)

## Local evidence

- Linux, Python 3.12: 138 unit tests passed (previous 122; 16 additional tests).
- POSIX pseudo-terminal lifecycle, wide/narrow UI snapshots, command inventory,
  no implicit execution, explicit goal transitions, Windows npm fixture and
  UTF-16 launch length, native error classification and usage validation.
- 380 curated command entries: 72 local-equivalent objectives, 260 native-only
  plans, 42 restricted native entries, 6 removed. These are not exhaustive
  official commands or assertions of exact native functionality.
- Local Codex 0.172.0-alpha.2 version/help probe reported 4/4 expected flags.
  Synthetic live reasoning test was attempted twice. No model response;
  recorded failure category read-only-state, return code 1, no usage, zero
  successful cases. No quality score, token savings or model costs claimed.
- External provider credentials were absent in this environment; live API
  comparison is not verified. Local model availability is not assumed.
- Wheel built and installed into an isolated venv; installed CLI version, 380-entry
  inventory summary, and qualified Antigravity route preview succeeded.
- Dedicated GitHub Actions builds/tests on Linux Python 3.10/3.12, Windows
  and macOS Python 3.12. After PR #25 merged, GitHub showed the workflow
  with zero runs and reported that workflows are suspended at fork level
  due to Actions usage. This is an execution blocker, not a passing or
  failing Windows/macOS test. Maintainer re-enablement is needed; no
  repository-wide settings were changed. CI does not call models.
  Status: https://github.com/nanamarukanata-hub/hermes-agent/actions/workflows/zenith-ci.yml

## Rollback and boundaries

Uninstall/revert this release without removing private state. Zenith's
changes stay in omega/framework plus the explicitly authorized dedicated CI
workflow. Native tools remain subject to vendor permissions and independent
authentication. No upstream native UI or daemon is reimplemented exactly.

---

# Zenith Agent 0.9.0 — verification (2026-12-19)

## Baseline and scope

Recovered the prior local 0.8.0 source snapshot. GitHub main had no
`omega/framework` directory. This is the first publication of that recovered
framework; historical tools and bundled skill licenses/provenance are retained.
Existing Hermes root files and workflows are not modified.

## Offline results

- Baseline: 113 tests, passed.
- Revised: 122 tests, passed (Python 3.12, Linux).
- New regression tests: responsive dashboard, ANSI opt-out, JSON and slash
  routing, console input, cache mutation/invalidation, pinned resource locks,
  all bundled source sections, multibyte context, latest tool-batch IDs and
  fair serialized budget.
- Wheel built from source with setuptools; isolated venv smoke checks from
  /tmp: version, JSON doctor, dashboard, /ultrarebiw preview, installed catalogs.
- PATH detection is not authentication. No native providers or paid APIs called.
- No model quality or actual model token savings measured.

## Local performance (same machine/interpreter, offline)

Median wall clock in milliseconds across 12 fresh subprocesses per version.
Includes interpreter startup. Not a user-device benchmark.

| Case | 0.8.0 | 0.9.0 | reduction |
|---|---:|---:|---:|
| --version | 101.10 | 49.48 | 51.1% |
| doctor | 82.51 | 52.01 | 37.0% |
| skills inventory --summary | 92.82 | 90.63 | 2.4% |
| 150 paired catalog lookup/resource-lock checks, one process | 678.64 | 21.73 | 96.8% |

The last row is a single repeated-workload measurement (about 31.2x faster),
not a cold-start result. Cache validates catalog path/mtime/size and returns
copies; it is not a security boundary against intentionally modified metadata.

## Limits and next checks

Source inventory and hashes do not establish complete vendor feature parity,
redistribution rights for local-only entries, or execution safety. Native
provider authentication and actual tool behavior, free-tier quota, model
quality and billed token savings remain blocked by unavailable credentials
or runtime. Full-screen TUI, Windows-native runtime verification and visual
contrast in specific user terminal themes were not tested. Upstream MCP
dependencies may emit a nonfatal pydantic-settings forward reference warning.

Rollback: uninstall the package or revert this Zenith commit; Hermes source
and workflows remain unchanged. Do not delete local private session journals.
