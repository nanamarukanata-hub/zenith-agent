# ZEYIN Agent

## 小説制作

[使い方・サンプル・各ホストへの導入](NOVEL.md) ｜ [5つの視点と25段階の分析、検証計画](NOVEL-DESIGN.md)

`zeyin novel init scene.json` で架空のクロスオーバーを作成し、`zeyin novel plan scene.json` で参照時点と知識を照合する。実際の原稿は公開リポジトリの外に置く。

## ローカル検索と Muse VM

[導入設計・復旧・Promptfoo評価](MUSE-VM.md) ｜ `zeyin recall` で作品ID・話数・資料種別を絞り、ZEYIN 7へ出力。E5とsqlite-vecは任意です。

An independently installable Python toolkit maintained in PROJECT OMEGA for offline
validation, dependency ordering and reproducible exports of Agent Skills-style bundles.
It does not require the Hermes runtime, an LLM account or API credentials.

## RustXNG 検索

[導入・日本語再ランキング・連携設計](SEARCH.md) ｜ RustXNG 起動後に `zeyin /search "検索語" --execute` で検索。生成AIキーは不要です。調査モードは `zeyin /deepresearch "質問" --backend rustxng --share-sources --execute` で利用できます。

## ZEYIN 7 ハーネス

[Wonder 専用指示書](omega_agent_tools/harness/ZEYIN-Wonder.md) ・ [Claude / GPT / Muse と検証手順](omega_agent_tools/harness/README.md)

リポジトリのルートで次を実行。初回は作成された依頼ファイルを編集してから pack を実行します。

```bash
python -m pip install "./omega/framework[harness]"
zeyin harness init --out my-task.json
zeyin harness pack my-task.json --model wonder --budget 1800 --out prompt.txt
```

pack はモデルを呼び出しません。辞書を取得せずに使う場合は --bytes --budget 6000 を指定できます。指示書を直接使う場合、同内容を重ねる必要はありません。

## Install

From a checkout of this repository: `python -m pip install ./omega/framework`.
Python 3.10+ is required. This is a source install; no PyPI release is claimed.

## 外部APIだけで使う（0.11.0）

Claude、Codex、Antigravity のインストールやログインは不要です。
OpenAI 互換の Chat Completions に対応した接続先と、そのサービスのモデル ID を指定します。
下の PowerShell 例ではキーを履歴に直接書かず、現在のセッションの環境変数に設定します。

```powershell
$env:ZEYIN_BASE_URL = "https://api.example.com/v1"
$env:ZEYIN_MODEL = "your-model-id"
$env:ZEYIN_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "API key" -AsSecureString)).Password
zeyin run "接続を確認して短く返答" --allow-billable
zeyin /novel "雨の博多駅を舞台に冒頭を書いて" --allow-billable --execute
zeyin /design "幅80列の端末向けにレイアウトを提案して" --allow-billable --execute
zeyin /code "テストの構成を調べて" --share-workspace --allow-billable --execute
```

Replace the example URL and model. Use a dedicated key for the chosen host.
Clear it with `Remove-Item Env:ZEYIN_API_KEY` before changing hosts.
For a local server in a fresh Bash session, use its actual port and model ID.

```bash
export ZEYIN_BASE_URL=http://127.0.0.1:1234/v1
export ZEYIN_MODEL=your-local-model
zeyin api "こんにちは" --execute
zeyin /ultrareview "この設計をレビュー" --execute
zeyin workflow "READMEの誤字を修正" --cwd . --share-workspace --allow-edits --session-dir ../zeyin-session-01 --execute
```

- The base may end in `/chat/completions`. Remote requests require HTTPS, a bearer key and `--allow-billable`. Loopback HTTP permits a missing key. Check costs even for local gateways that forward requests. No probes, redirects, retries or automatic failover. The key is an environment variable, visible to child processes.
- `--provider` overrides `ZEYIN_PROVIDER`, which overrides automatic `custom` selection from `ZEYIN_BASE_URL`. For built-ins, use their own key variable (e.g. `GROQ_API_KEY` for `groq`). `--model` overrides `ZEYIN_MODEL`. With no API selection, native routing remains available. Explicit native agents and native commands still require their own installations.
- Without `--execute` commands preview the plan. Text-only runs omit tool definitions. API council, `/swarm` and `/ultrareview` combine perspectives in one model response, without independent reviewers. Use `--share-workspace` only in a trusted directory. Tool use requires function calling support. API workflow uses one bounded tool session with self-review. Editing requires the three permissions/paths shown above and a new journal outside the workspace.
- `agent`, `/code`, `research`, `interview` and `btw` share the provider selection. Existing sharing rules still apply. Web search uses Tavily by default or RustXNG with `--backend rustxng`. Native OAuth, sessions and vendor-only features remain native.

## ZEYIN command center

```bash
zeyin --version
zeyin dashboard                 # local setup, no provider calls
zeyin dashboard --json          # automation
zeyin console                   # interactive command palette
zeyin tui                       # fullscreen keyboard navigator
zeyin tui --snapshot --width 100 --height 26  # static preview
zeyin compat commands --summary # curated vendor command inventory
zeyin compat command claude ultrareview      # describe available route
zeyin /antigravity:swarm         # local-equivalent route preview; no execution
zeyin /ultrarebiw "Review the repository"   # preview
zeyin /DeepResearch "Research the topic"    # preview; existing flags apply
```

The console supports `:status`, `:commands <query>`, `:help` and `:quit`.
Use `--plain`, or set `NO_COLOR`, to disable ANSI. Native agent and API status
means local availability or configuration only — authentication, connectivity
and billing are unverified. Existing commands keep their machine-readable
JSON contract; provider calls still need explicit execution/consent.

Version 0.10 adds a fullscreen, responsive, keyboard-first navigator and 380
curated command entries across Claude Code, Codex, OpenCode, Antigravity,
Hermes and OpenClaw. A local-equivalent route implements the objective, not
identical vendor flags, state, UX or tools. Native-only, restricted and removed
commands remain explicitly marked. The command inventory is not exhaustive.
Known Windows npm launchers are resolved to their validated underlying bin
without executing a shell wrapper. The integrated CI matrix targets 21 Windows, macOS and Linux configurations
(CPython 3.10–3.15; x64 and arm64), without credentials or live model calls.
See [CI.md](CI.md) for the full matrix and verification scope.
Actual CI outcomes must be checked in GitHub Actions.

See [TERMINAL-DESIGN.md](TERMINAL-DESIGN.md), [CHANGELOG.md](CHANGELOG.md), and
[VERIFICATION.md](VERIFICATION.md). Historical release sections below describe
the features and limitations at the time they were introduced.

## Use

```bash
omega-skills audit omega/skills
omega-skills lock omega/skills > reviewed-lock.json
omega-skills verify omega/skills --lock reviewed-lock.json
omega-skills export omega/skills --output omega-bundle-v1
```

Each immediate skill directory contains a UTF-8 `SKILL.md` with YAML front matter.
For optional local dependencies, set `metadata.omega-depends` to a comma-separated
string of skill names. This is an OMEGA extension, not a requirement of other runtimes.

Exports retain accepted resources and produce a SHA-256 lock file. Select a fresh
versioned directory for each export; rollback consists of selecting a previous,
verified bundle. Existing files and agent installation directories are not changed.
Review each exported bundle before importing it into any supported host manually.
Host-specific import, translation, MCP transport and runtime compatibility tests are
not implemented yet.

## Security boundaries

Scripts are never run by this toolkit. They are flagged for manual review.
Hidden entries, symlinks within discovered bundles, some likely embedded credentials,
oversized files and unsupported file extensions are rejected. This is not a malware
scanner, complete secret detector, signature verification or sandbox. Use a static
checkout in a trusted directory; concurrent hostile filesystem changes are out of scope.
Text can still contain unsafe instructions. Review every bundle before installation.

## Test

```bash
cd omega/framework
python -m unittest discover -s tests -v
```

## Contribute

Open an issue describing a reproducible problem or an adapter use case; include
a minimal sanitized fixture and expected behavior. PRs should include tests.
Do not include credentials, private agent memories or third-party code without
permission. Rollback: revert the introducing commit or remove the toolkit directory;
no changes to existing OMEGA or Hermes workflows are required.

License: MIT; existing Hermes upstream copyright and scope remain unchanged.

# PENTARCH agent CLI (0.2.0)

The same package now provides the `omega` command, a dispatcher for locally installed
and independently authenticated agent CLIs. No model weights, proprietary binaries,
subscription limits, or upstream runtime source are modified.

| Host | Command | Inspect mode |
| --- | --- | --- |
| Claude Code | `claude -p` | plan, restricted built-in tools, MCP disabled where host policy permits |
| Codex | `codex exec` | read-only sandbox |
| OpenCode | `opencode run` | built-in plan agent, standalone session |
| Antigravity | `agy -p` | plan mode, requests native sandbox where supported |
| Hermes Agent | `hermes chat --oneshot` | advisory prompt only; explicitly acknowledge native permissions |

## Commands

```bash
# Read-only discovery and routing plan; no agent launch
omega doctor
omega agents
omega run --agent claude --role design "Design a robust JUCE plugin"
omega workflow "Implement and review a JUCE plugin"

# Execute only after reviewing trusted workspace, account costs and host settings
omega run --agent claude --role design --execute --claude-budget 2 "Design a JUCE plugin"
omega council --agents claude codex opencode --execute --allow-cross-provider "Review this repository"
omega workflow --execute --allow-edits --allow-cross-provider --share-results "Fix the failing unit tests"

# Use all five agents for independent advisory responses (no shared outputs)
omega council --agents claude codex opencode antigravity hermes --execute --allow-cross-provider --allow-hermes-native "Evaluate the architecture"
```

Separate the variable-length `--agents` list from the positional task with another
option (as in the examples), use `--`, or use `--task-file path`. Each provider may require its own login, model configuration and
billing. `doctor` checks only PATH availability; it does not validate authentication,
versions, subscriptions or server health. Run in a trusted checkout. Windows native
executables and WSL are supported by design, but .cmd/.bat shims are deliberately
rejected on Windows to avoid implicit shell parsing; this release is tested on Linux.

Workflow defaults: Claude Code designs, Codex implements, OpenCode reviews.
Change the roles with `--designer`, `--builder`, and `--reviewer`. The latter two
must differ. Council gathers independent reviews sequentially and does not automatically
choose a winner. Different CLIs can still use the same underlying model.
Workflow hands off only a bounded excerpt of the preceding response as untrusted
reference text, preserving the original task. It stops on provider failure; no
automatic retry, fallback, push, publishing, or deployment is implemented.

Each agent invocation has a 600-second default timeout (`--timeout` changes it).
Claude Code and Hermes also have a 12-turn limit. Optional `--claude-budget` delegates
an estimated per-stage USD cap to Claude Code; it is not a billing guarantee and no
universal monetary cap is implemented. A stage can issue multiple API requests.
No agent is launched without `--execute`. Multiple agent CLIs require explicit consent
because they may route to different providers. Workflow output forwarding and editing
also require separate explicit flags.

## Trust and data handling

- The CLI uses argument arrays, never a shell or model-generated executable commands.
- Host settings, hooks, plugins, model permissions and provider-side behavior still apply.
  The inspect modes are not an independent OS sandbox. Hermes has no enforced read-only
  adapter here. Some hosts may write session/plan files or start helper processes.
  Review native configuration and use an isolated VM/container for untrusted code.
- Child processes inherit the local environment. Do not run with unrelated secrets in
  environment variables; do not include secrets in prompts (argv may be visible locally).
  Providers may keep their own session history. The tool does not impersonate a user,
  harvest credentials, pool accounts or bypass rate limits.
- Output is JSON to stdout, including agent responses and stderr. Redirect only to
  a private path if needed. Optional `--output-dir` writes a new local report directory
  (private POSIX permissions); native Windows ACLs depend on local policy. Raw outputs
  are not scrubbed for secrets and should not be committed or uploaded.
- Temporary child output is spooled to disk; only the first MiB of each stream is read.
  Truncated stdout is a failure, not forwarded. Timeouts kill the local process group
  on POSIX, but detached processes or remote gateway tasks (and Windows descendants)
  may continue. Review provider sessions before retrying.
- No live provider account calls were made in development; fake-process tests cover
  command argv, routing, consent, error envelopes, timeouts, reports and handoffs.

## Official references (checked 2026-12-19)

- Claude Code: https://code.claude.com/docs/en/cli-reference and https://code.claude.com/docs/en/headless
- Codex: https://developers.openai.com/codex/noninteractive
- OpenCode: https://opencode.ai/docs/cli/commands and https://opencode.ai/docs/agents/
- Antigravity: https://antigravity.google/docs/cli/reference/
- Hermes Agent: https://hermesagent.com/docs/reference/cli-commands

## Rollback

Use the v0.1 commit if you only want Skills tooling, or uninstall the package:
`python -m pip uninstall omega-agent-tools`. OMEGA does not install or alter the five
provider CLIs themselves. Existing Hermes workflows are unaffected.

# OMEGA PENTARCH 0.3 — unified operations

Version 0.3 keeps the v0.2 native CLI adapters and adds a shared command surface.
Use `omega --help` or `omega console` to explore commands. This release is a
federation of the original CLIs; it is not a replacement implementation of their
proprietary internals. Native login, session, plugin, agent, model and other
specialized controls remain available through the original binaries.

## Provider alternatives

| Adapter | Default | Billing boundary |
| --- | --- | --- |
| OpenRouter | openrouter/free | Only free router or explicit :free models unless billable opt-in |
| Gemini | caller selects model | Account-dependent quota; explicit billable opt-in |
| Groq | caller selects model | Account-dependent quota; explicit billable opt-in |
| Cerebras | caller selects model | Account-dependent quota; explicit billable opt-in |
| Ollama | caller selects local model | Loopback only; no cloud-tagged model |
| LM Studio | caller selects local model | Loopback only |

Keys use environment variables OPENROUTER_API_KEY, GEMINI_API_KEY, GROQ_API_KEY,
CEREBRAS_API_KEY and optional LM_STUDIO_API_KEY. Never put keys in CLI arguments
or source files. No keys are printed. No unlimited/free-access guarantee is made;
free plans may have changing model availability, rate limits and eligibility.
Local servers are user-controlled and can proxy elsewhere; review their settings.

```bash
omega apis
omega api --provider openrouter "Explain the design"                       # preview
omega api --provider openrouter --execute "Explain the design"
omega api --provider groq --model YOUR_MODEL --allow-billable --execute "Explain the design"
omega api --provider ollama --model YOUR_LOCAL_MODEL --execute "Explain the design"
omega run --agent claude --fallback-api openrouter --allow-api-fallback --execute "Review this idea"
omega api-config --provider openrouter > opencode-provider-fragment.json
```

Fallback triggers only when the chosen native CLI is unavailable before starting.
It is advisory text, not a coding tool loop; edit-mode fallback is rejected.
No automatic retry after failed requests, no quota circumvention. To use a different API
as the actual coding model, review and merge the generated OpenCode V2 custom provider
fragment into your own OpenCode config, then use `omega run --agent opencode --model
omega-openrouter/selected` with the usual execute and permission options.
Tool support depends on that model and host; the free router is not a verified
substitute for a tool-capable coding model. These fragments are not automatically applied.
Gemini/Groq/Cerebras require cost acknowledgement even on a free account because
OMEGA cannot establish billing status. Direct API calls use fixed endpoints
and no HTTP redirect following; timeout is a socket-operation timeout, not a strict
total wall-clock deadline. No streaming, tool calls or automatic local-file attachment
in the direct API adapter.

## Shared memory, evidence, and Obsidian

```bash
omega memory put --title "JUCE notes" --file notes.txt
omega memory search "sample rate"
omega memory link 1 2 --relation implements
omega memory graph
omega memory get 1
omega memory export ./private-omega-vault --confirm-private-export
omega run --agent claude --memory-query "JUCE" --share-memory --execute "Review design"
```

SQLite stores notes, explicit typed links, and evaluation records. Default path is
`~/.omega/memory.sqlite3`; override with `--db` in memory/bench/evolve commands,
or `--memory-db` in run. The search is literal case-insensitive substring matching
(including Japanese strings), not embedding RAG. Search returns bounded excerpts.
Notes are not automatically collected or forwarded; run requires `--share-memory`
to attach excerpts. Obsidian export is a one-way Markdown snapshot, with stable
wiki-links; it is not two-way sync. The local database is not encrypted; filesystem
permissions are best effort, and export contains private content.

## Independent council, native features and console

```bash
omega council --agents claude codex opencode antigravity hermes --jobs 3 --execute --allow-cross-provider --allow-hermes-native "Assess this design"
omega capabilities
omega native --execute claude -- --help
omega native --execute codex
omega console
```

Parallel launches are advisory council only, opt-in via `--jobs` (1–5).
Native plan modes do not independently guarantee zero side effects; parallel
agents share the workspace and native configuration. Use a trusted isolated
workspace; use sequential mode when provider settings are uncertain. Results
remain in requested order. Ctrl-C may wait for already-started thread tasks to
finish or time out. Native delegation opens the original CLI including its
interactive features, without trying to recreate every subcommand; common
blanket permission-bypass flags are refused, but this is not a sandbox. 
The console is a keyboard-driven text REPL with an accessible dashboard, not a graphical/full-screen TUI.

## Skills curation

```bash
omega skills catalogs
omega skills audit ./reviewed-checkout/skills ./omega/skills
omega skills improve ./reviewed-checkout/skills ./omega/skills --output ./review-proposals
omega skills lock ./omega/skills
```

Catalogs point to the official five-agent skill resources. The offline auditor
walks local reviewed checkouts and computes accepted bundle hashes, finds exact
duplicates, identifies conflicting same-name variants, checks metadata and
flags scripts/unsupported content. The improve command creates one review
proposal per discovered skill, including a digest, findings, proposed changes
and test criteria. It preserves all source files; it does not rewrite, download,
install or run third-party skills. Sources with unsupported resources are
blocked rather than partially copied. Upstream license and provenance must be
reviewed before redistribution. The newly authored omega-pentarch skill is an
original common orchestration protocol. Full catalog ingestion, skill-specific
patches and semantic duplicate testing are still future work.

## Measured routing and evolution

```bash
omega bench run --agent claude
omega bench run --agent claude --execute --record
omega bench rank
omega evolve --role general
omega run --role general --ranked --execute "Evaluate the current plan"
```

The built-in smoke suite tests three exact-answer tasks. Each completed suite
can append one score and latency record (no partial suite record); repeat at
least three complete suites per target before ranking. Human evaluation records
can be added to separate named suites. Rankings compare only matching suite and
role; ties use latency. Only native default-model records can affect `--ranked`
routing. `evolve` suggests a route, never rewrites agent settings or source.
This is evidence-driven routing, not a general intelligence benchmark or
unrestricted self-modification.

## MCP stdio federation

Install optional SDK extra `omega-agent-tools[mcp]` from the same source.
Use the native stdio command `omega mcp serve` to expose the catalog.
Explicitly add `--allow-memory-read` (optionally `--db`) to expose local search.

To forward approved external MCP tools, prepare an independently reviewed
local JSON file such as:

```json
{
  "my-reviewed-server": {
    "command": "/absolute/path/to/trusted-server",
    "args": [],
    "tools": ["specific_read_tool"],
    "env_keys": []
  }
}
```

Then run `omega mcp serve --config reviewed.json --allow-reviewed-servers`.
The gateway exposes a list of approved tools and a generic forwarding tool.
It starts only the target server on an explicitly requested call, uses the
official Python MCP SDK, verifies the tool is both allowlisted and advertised,
and bounds calls and result size. Only stdio is supported for routed servers;
this is not transparent forwarding of every MCP resource, prompt or transport.
The server executable and arguments must be independently vetted; OMEGA does
not auto-install or sandbox a third-party server. Approved tools can have side
effects. Do not expose private memory to untrusted agents. Use native provider
MCP configuration to register the OMEGA stdio command if desired; no native
configuration is silently modified.

## Provider references, checked 2026-12-19

- https://openrouter.ai/openrouter/free
- https://ai.google.dev/gemini-api/docs/openai
- https://console.groq.com/docs/openai
- https://inference-docs.cerebras.ai/resources/openai
- https://docs.ollama.com/api/openai-compatibility
- https://lmstudio.ai/docs/developer/openai-compat
- https://opencode.ai/docs/providers/
- https://github.com/modelcontextprotocol/python-sdk

Tests use simulated API responses, local fixture executables, and real local
MCP SDK client/server sessions. No live cloud inference or native account
authentication is performed. To uninstall: `pip uninstall omega-agent-tools`.
Remove/archive the separate private database only by explicit user choice;
reverting the source does not erase local notes.

To obtain host-specific MCP configuration fragments without editing native settings:

```bash
omega mcp config claude
omega mcp config codex
omega mcp config opencode
omega mcp config antigravity
omega mcp config hermes
```

The output identifies JSON, TOML or YAML-equivalent configuration format. Merge
only the printed fragment into the appropriate host configuration after review;
add `--allow-memory-read` only if sharing notes is intended. OpenCode fragments
target V2; other versions may require different schema. The generated launch uses
the Python interpreter running OMEGA, so keep that environment installed.

# ZEYIN Agent 0.4 — operational CLI and optimized official skills

Product name is **ZEYIN Agent**; the distribution and the existing `omega` command
are retained for backward compatibility. Install from a checkout:

```bash
python -m pip install ./omega/framework
zeyin --version
zeyin /help
zeyin /ultrarebiw "Review the implementation"
zeyin /deepresearch "Compare primary sources" --provider openrouter
zeyin /novel "Write Japanese fiction with consistent character voices"
zeyin /compact "Find the audio sample rate" --file notes.md --budget 2048 --include-text
```

Commands default to planning where applicable. Use `--execute` and the relevant
explicit sharing/permission switches for actual model calls, code, edits or search.
`/ultrarebiw` is an alias of `/ultrareview`, a council of native CLI review agents.
`/deepresearch` uses bounded Tavily or RustXNG search, source excerpts, answer and separate
verification pass with supported model APIs. It does not claim to run the hosted
Google/Anthropic products or independently open every cited full page.

## Official source adaptations (not freshly invented replacement skills)

In v0.4 three repositories were read at exact pinned commits: Anthropic's `anthropics/skills`,
Google Gemini's `google-gemini/demolab`, and `NousResearch/hermes-agent`. The catalog in
`omega_agent_tools/upstream_skills.py` contains 14 exact upstream Git blob hashes.
Six complete standalone modified skill bundles were initially distributed in v0.4.
In v0.5 they moved to `omega_agent_tools/official/{claude,gemini,hermes}/` and are installed in the wheel. Each retains the original name,
frontmatter, author metadata, original body byte-for-byte as `UPSTREAM-SKILL.md`,
license, and provenance plus a task-specific compact `SKILL.md` entrypoint.
The compact path is an actual modified entrypoint, not a new unrelated skill.
The full original is available for specialist steps. No downstream host is
automatically modified.

| Source | Bundled optimized original |
| --- | --- |
| Claude | frontend-design |
| Gemini | gemini-frontend-design, deep-research |
| Hermes | claude-design, humanizer, songwriting-and-ai-music |

The original eight additional reviewed adaptation routes were local-only: doc-coauthoring,
canvas-design, nano-banana-parallax, creative-ideation, simple-english, design-md,
grounded-citations, research-paper-writing. The actual pinned SKILL.md blobs were
retrieved and transformed in local QA, but their full resource trees were not
validated for redistribution. In particular, doc-coauthoring did not have a
verified per-skill redistribution license; keep local use within applicable terms.
Use a reviewed full local source checkout, retaining all included resources and licenses:

```bash
zeyin skills optimized  # pinned repo, commit and exact blob IDs
zeyin skills fetch --provider gemini --revision 482f4ef68d6faf4daca4443aca7a63d073f8f21d --output ./gemini-source --execute
zeyin skills optimize --repository google-gemini/demolab --source ./gemini-source --output ./gemini-optimized --name gemini-frontend-design
zeyin skills optimize --repository google-gemini/demolab --source ./gemini-source --output ./gemini-optimized --name gemini-frontend-design --apply
```

For a full local checkout use `--source` directly if archive limits prevent fetching.
The optimizer refuses changed upstream SKILL.md blobs, symlinks, existing output,
and writes separate copies without altering or executing upstream files. Other
resources are copied but not trust-verified by the skill blob hash. Review and
manually import into the intended host; use a local `SKILL.md` as a ZEYIN context
file only with explicit consent to share it. Match the original reference paths.
For complex tasks the original must be read. Do not mix every design protocol
on every request: choose one lead based on artifact type, then load precise
complementary sections only when needed.

## Independent tools and remaining scope

```bash
zeyin /code "Inspect and update the README" --provider openrouter --cwd ./project
zeyin /code "Inspect and update the README" --provider openrouter --cwd ./project --execute --share-workspace --allow-edits --session-dir ./private-journal
zeyin /diff ./private-journal
zeyin /undo ./private-journal             # preview
zeyin /undo ./private-journal --apply
zeyin /sync ./obsidian-omega              # managed notes preview
zeyin /test --suite unittest --execute --allow-project-code
```

API-based independent loop supports list/read/text edits, bounded function calls,
external journal, checked diff/rollback, and explicit workspace sharing. Depends
on tool-call support by the selected model. No unrestricted shell, browser or
automatic dependency installation. Resume passes an excerpt, not an exact
provider-side session. Obsidian sync manages ZEYIN note files only, preserves
conflicts, and does not delete arbitrary vault files. Native agents keep their
own authentication, native tools and command formats; no hidden vendor feature
or subscription is unlocked or cloned.

Context budget uses UTF-8 bytes, not a model tokenizer. Deduplicate and rank local
excerpts with multilingual relevance, including Japanese bigrams. Report source,
selected and removed bytes. Independent model loop reports provider-returned
token counts when available and marks incomplete counts. On-demand profiles and
official entrypoints reduce initial payload, but reading original instructions,
quality passes or multi-agent research can increase total consumption. There is
no guaranteed API cost reduction or live-provider performance comparison.

Remaining: exact parity with vendor-specific proprietary backends, all vendor
slash commands, all official skill catalogs, scoring real model outputs across
providers, resource-heavy skills' end-to-end validation, live provider credentials,
and native installation/real cloud functionality. Keep evidence-gated promotion
opt-in; a smoke-test score is not proof of general model superiority.


# ZEYIN Agent 0.5 — official skill runtime and dedicated local functions

## Pinned official coverage

Version 0.5 adds 37 exact upstream SKILL.md transformations, for **51 total**:
Claude 19 (all standalone SKILL.md entries under `skills/*/SKILL.md` at
`c82f95bc9d46711013adb11f692bcd915f559ce0`), Google Gemini DemoLab 3
(all three at `482f4ef68d6faf4daca4443aca7a63d073f8f21d`), Hermes 18
(selected at `050b618bfbc732d0c5c8ad3994a3bd121758d752`), Codex 11
(selected at `49f948faa9258a0c61caceaf225e179651397431`).
These are actual pinned-source transformations, not newly invented SKILL.md
catalog entries. Source-available or resource-dependent skills are **local-only**
and require the user's reviewed original directory and applicable permissions.
No default skill-creator automatically activates. The 37 newly fetched source
blobs were compared to Git identity and transformed locally; 550,066 original
UTF-8 bytes became 65,448 entrypoint bytes (88.10% reduction before reading
specialized reference sections). This is not an API-token or output-quality benchmark.

Eight complete standalone, permissively licensed adaptations now ship in the wheel:
Claude frontend-design and brand-guidelines; Gemini gemini-frontend-design and
deep-research; Hermes claude-design, humanizer, songwriting-and-ai-music and dream-loop.
The remaining 43 recipes require a local pinned original. Each shipped original
is byte-identical to the upstream blob, and the optimized entrypoint is regenerated
and validated before use; original licenses and provenance retained.

```bash
zeyin skills active                       # packaged vs local-only
zeyin /skill humanizer --entrypoint        # entrypoint and original section index
zeyin /skill humanizer --section 1         # bounded exact original section
zeyin /novel "執筆：人物の口調と視点を維持"       # auto-selects upstream Humanizer
zeyin /english "Rewrite the scene with natural dialogue"
zeyin /design "Original responsive web page"  # chooses one suitable lead
zeyin /design "Original 3D scene"          # Dream Loop
zeyin /code "Write a scene" --profile fiction-ja --skill humanizer
zeyin /code "Use a specific section" --skill humanizer --skill-section 1
zeyin /write "Use a locally adapted skill" --skill doc-coauthoring --skill-dir ./optimized/doc-coauthoring
```

For native execution use `--execute`; for independent API execution also
`--share-workspace`. Local skill adapters require `--share-skill` before sending
their private contents. `--skill none` disables selection. Independent agent
exposes selected-skill section index/read tools; no arbitrary upstream script
execution. Native agents receive the compact entrypoint and any explicitly
requested sections, not the entire skill corpus.

## Research and review

```bash
zeyin /deepresearch "Compare evidence and opposing claims"
zeyin /deepresearch "Compare official sources" --execute --share-sources
zeyin research "Compare methods" --web-search --track "primary source" --track "counter evidence" --verify --extract
```

Deep Research now plans three bounded disjoint search tracks, deduplicates URLs,
assigns stable evidence identifiers, and checks citation identifiers. User-defined
tracks (up to five) may be used through `research` instead. Execute can issue an
additional model planning call, up to five searches, synthesis and verification;
On Tavily, `--extract` explicitly adds one bounded Tavily extraction request for up to five
already-retrieved URLs. Extracted chunks are not complete page proof.
`--review-provider`, `--review-model`, and `--allow-cross-provider` permit an
explicit additional review provider; sharing evidence with a second service
requires consent. API billing and model quality are not assumed. Dry-run remains
the default, and credentials are not used by the tests.

## Local dedicated operations

```bash
zeyin /undo ./private-journal --apply
zeyin /redo ./private-journal --apply
zeyin /fork ./private-journal ./branch-checkpoint
zeyin /resume "Continue based on checkpoint" --resume-dir ./branch-checkpoint
zeyin /session-context ./private-journal
zeyin /sessions ./journal-parent
zeyin /btw ./private-journal "Why did the last step fail?"   # preview, read-only
zeyin /btw ./private-journal "Why did the last step fail?" --execute --share-session
zeyin /export-session ./private-journal ./export.json --confirm-private-export
zeyin /grill-me "Clarify the implementation requirements" --execute
zeyin /goal create ./goal.json "Implement requested feature" --criterion "Tests pass" --stop "All criteria verified"
zeyin /goal check ./goal.json 1 --status pass --evidence "Local test output" --apply
zeyin /goal finish ./goal.json --apply
zeyin /code "Implement task" --max-output-tokens 4096 --token-stop 18000 --context-bytes 32000
```

Undo/redo validate the entire session's expected file hashes, preserve forward
data in a private snapshot, and refuse externally modified state. One undo/redo
cycle per session; multi-file writes are not atomic and concurrent filesystem
changes are outside the model. Fork is a bounded conversation checkpoint, not a
clone of the files or vendor-side session. Side questions leave the original
journal unchanged. Goal acceptance is an operator-supplied evidence ledger, not
an autonomous success claim. Token-stop is checked against observed provider
usage before additional tool calls; a single request may exceed the threshold,
and missing usage stops further tool execution if a stop was configured.
Context traces report actual serialized message bytes, preserving tool-call IDs.

## Coverage and known limits

The independent implementations are intentionally distinct from hosted vendor
interfaces. Current public references: Claude Code hooks
(https://code.claude.com/docs/en/hooks), OpenCode snapshots
(https://opencode.ai/docs/snapshots), Codex official skill catalog
(https://github.com/openai/skills), Antigravity command registry
(https://antigravity.google/docs/cli/reference/), Hermes official skills
(https://github.com/NousResearch/hermes-agent/tree/main/skills),
Tavily extract (https://docs.tavily.com/documentation/api-reference/endpoint/extract).

- Native six-host dispatch remains available; independently implemented
  goal, fork/checkpoint, side questions, undo/redo, source ledger, progressive
  skill activation, and budget handling do not require those hosts.
- No claim that native-specific IDE panels, proprietary remote task state,
  account entitlements, vendor-specific browser or image generation tools,
  every historical slash command, or host authentication are reproduced.
- Claude and DemoLab pinned SKILL.md coverage is complete at the specified
  snapshots; full Hermes, Codex, OpenCode and Antigravity catalogs and
  resource-heavy end-to-end execution are still incomplete.
- Source archive import and actual official resource/script environments require
  local review. No live provider billing/quality benchmark was performed.
- Keep upstream root and Hermes runtime untouched and merge only after review.

# ZEYIN Agent 0.6 — OpenClaw integration

OpenClaw is the sixth native agent (alongside Claude Code, Codex, OpenCode,
Antigravity and Hermes). ZEYIN uses the official local, single-turn
`openclaw agent exec` interface with isolated temporary state, a restricted
tool allowlist and a stable JSON output envelope. This is not an OS sandbox.
Install OpenClaw yourself and configure supported model credentials as needed.
ZEYIN does not provision a Gateway or bypass provider authentication.

```bash
zeyin /openclaw "Review this project"                         # preview
zeyin /openclaw "Review this project" --execute --allow-openclaw-native
zeyin /swarm "Compare six independent approaches"            # preview
zeyin /claw-inventory                                        # offline skill coverage
zeyin /claw-gateway                                          # preview
zeyin /claw-gateway --execute --allow-openclaw-native
zeyin /claw-skills --execute --allow-openclaw-native
zeyin /claw-cron --execute --allow-openclaw-native
zeyin /claw-memory --execute --allow-openclaw-native
zeyin /claw-sessions --execute --allow-openclaw-native
zeyin claw skill-info creative-project
zeyin claw skill-check
zeyin /openclaw "Plan a creative scene" --skill openclaw:creative-project
```

The managed path grants read-only tools by default; explicit edit permission
enables reviewed file editing. Native shell, browser, messaging, cron,
automation, session delegation, secret and gateway tools are denied on this
managed path. Arbitrary native pass-through is separate, requires explicit
consent and follows the native CLI's own permissions. Multi-provider sharing
requires cross-provider consent. The inspection commands never auto-start
the Gateway, install skills, create jobs or send messages. An MCP configuration
fragment is available under the OpenClaw host in the existing gateway tool.

The entire pinned OpenClaw `skills/` directory catalog (52 SKILL.md originals,
commit `780a73a176d218c1420311693e9e8f4def8c571a`) is now covered by exact
blob-verified, task-specific transformation routes. The full ZEYIN catalog
contains 103 entries across upstream sources. Five OpenClaw standalone
adaptations are bundled with their original documents and license:
creative-project, coding-agent, visualize, oracle and summarize. The other
47 require a locally reviewed upstream checkout; resource-bearing skills need
their original dependencies, environment and appropriate permissions.
Use qualified names such as `openclaw:skill-creator` or
`claude:skill-creator` to disambiguate overlapping skill names.
The OpenClaw skill-creator variant is manual-only, not automatically selected.

Measured on the 52 pinned SKILL.md originals, the compact entrypoints total
87,773 UTF-8 bytes vs. 173,763 original bytes (approximately 49.5% less).
This is not a tokenizer measurement or a guaranteed cost saving: loading
original sections and tool-specific resources adds context.

References:
- https://docs.openclaw.ai/cli/agent
- https://docs.openclaw.ai/cli/skills
- https://docs.openclaw.ai/cli/automations
- https://github.com/openclaw/openclaw/tree/780a73a176d218c1420311693e9e8f4def8c571a/skills

The native OpenClaw binary, authenticated provider calls, Gateway, scheduled
jobs, connected channels and external services have not been live-tested.
The integration is verified with subprocess fixtures, pinned source hashes,
and offline CLI tests, not a claim of full native feature parity.

# ZEYIN Agent 0.7 — expanded official-source inventory, compatibility and quality

This release keeps the previous 103 individually adapted official skills and
adds 16 source-specific, hash-checked routes (total **119**; 13 ship as bundles).
The additional routes are local-only, including all six skills in the public
Gemini skills repository, six selected Hermes skills and four legacy Codex
skills. Their original entrypoints total 252,862 UTF-8 bytes; compact routes total
26,282 bytes. These are document sizes, not observed model tokens.

A separate **828-entry** source inventory pins exact Git blob hashes and commits:
- Hermes: 43 bundled + 142 optional at ed5af249856f55241b3e25f670b7101242764bc4.
- Codex: 44 legacy OpenAI skills at 49f948faa9258a0c61caceaf225e179651397431;
  566 SKILL.md paths in the successor OpenAI Plugins repository at
  9eb71b6f05d57134d5f7ec35875f9e6bf0338eb4 (includes partner plugin skills;
  not all are OpenAI-authored or redistributable).
- OpenCode: 8 repository developer skills, 14 Figma plugin skills, and 2 actual
  built-in Markdown prompts at b7600c4ea139d1081ed2ecc5a22a5d0b9755e4f9.
  Test fixtures and built-in API reference pages are excluded.
- Google: 6 public Gemini skills bundled with Antigravity at
  f4f25e3c8b55af599231b0a00f97dfd56d031cb2, plus 3 DemoLab skills at
  482f4ef68d6faf4daca4443aca7a63d073f8f21d.
  The signed-in Antigravity marketplace and nonpublic bundled skills are not enumerated.

Inventory counts overlap with individually adapted skills; do not add the
numbers together. Inventory records are source metadata, not copied proprietary
skill contents, hand-reviewed transformations, permission grants or functional
test proof. The generic source loader verifies the exact local original Git blob
and exposes original sections, including the preamble, through ZEYIN's
existing native and API paths. It does not execute upstream scripts, verify
resource hashes or auto-select arbitrary catalog skills. Review their license,
resources and side effects; use the existing `--share-skill` consent.

```bash
zeyin /skill-inventory --summary
zeyin skills inventory --query gemini-api-dev
zeyin skills inspect-official 'catalog:google-gemini/gemini-skills:skills/gemini-api-dev/SKILL.md' --skill-dir ./gemini-skills
zeyin /code "Implement the API client" --skill 'catalog:google-gemini/gemini-skills:skills/gemini-api-dev/SKILL.md' --skill-dir ./gemini-skills
zeyin skills optimize --repository google-gemini/gemini-skills --source ./gemini-skills --output ./adapted-gemini --apply
zeyin /compat --agent antigravity
zeyin /schedule create ./queue.json '2026-12-20T09:00:00+09:00' 'Review release notes' --every-hours 24 --apply
zeyin /schedule due ./queue.json
zeyin /artifact ./reviewed-output-directory
```

The scheduling feature is a local instruction queue with UTC timestamps, optional
fixed-hour recurrence and immutable completion snapshots; **no daemon or job
is started**. Artifact inspection enumerates files and SHA-256 hashes, not
rendered visual quality. The compatibility matrix separates independently
implemented equivalents from native-only delegation and unavailable features.
Proprietary remote state, native panels, marketplace access and entitlement
are not reproduced. Native commands require the appropriate installed product,
credentials and consent, and may incur vendor usage charges.

## Reproducible quality and token measurement

```bash
zeyin quality status
zeyin quality run --target openrouter=openrouter/free
zeyin quality run --target openrouter=openrouter/free --execute --report ./quality.json --blind ./blind.json
zeyin quality native --agent claude --agent codex --agent opencode --agent antigravity --agent hermes --agent openclaw
zeyin quality score ./quality.json ./ratings.json
```

The four synthetic cases cover Japanese fiction, English fiction, exact
reasoning and an accessible responsive design specification. A report preserves
actual model IDs, provider usage, timings, failure state and output hashes.
Native telemetry reads structured Codex JSONL, Claude and OpenClaw usage
when available, not derived estimates. Only reasoning is automatically scored;
an evaluator rates five criteria per blind writing/design response from 0–4.
The separate blind file omits provider IDs; do not supply the identity-bearing
report to the evaluator. Textual design specification is not pixel validation.
No rankings are declared without completed comparable evidence.

The `quality savings --target PROVIDER=FIXED_MODEL --skill creative-project
--case fiction-ja` command compares original vs compact prompts. Add
`--execute` only after review. It requires a fixed model, checks returned model
identity and actual prompt token metrics, and refuses unsupported prompt sizes.
Two observed requests are not a universal guarantee of quality or cost reduction.

OpenRouter free models require an API key and are quota-limited. Existing
Gemini, Groq and Cerebras adapters require explicit billing-risk confirmation
because account quotas cannot be verified; Ollama and LM Studio require local
servers and installed models. A paid fallback is never automatic. GitHub Models
has been retired and current Hugging Face free users receive no included
Inference Providers credits; neither is represented as a free fallback.

### Actual environment observations, 2026-12-19

- 25 public pinned source documents fetched and blob-verified, including all
  six public Gemini skills, both OpenCode built-in prompts and representative
  Hermes/Codex/plugin files; progressive sections reconstruct the exact text.
- Catalog paths observed: 828; full content/dependency validation across all 828
  not performed.
- Codex CLI 0.172.0-alpha.2 was installed and reported ChatGPT sign-in.
  A synthetic ephemeral read-only JSONL benchmark was attempted; it failed
  before the first model answer because its app-server initialization could not
  open a read-only state filesystem. Zero successful native answers or usage.
  No credentials were extracted or copied.
- OpenRouter/Gemini/Groq/Cerebras credential environment variables absent;
  local Ollama and LM Studio loopback ports unavailable. OpenRouter benchmark
  correctly stopped at missing-credential (no API request). No real cross-model
  scores, API charges or token savings measured in this environment.
- Source and fixture checks, not live third-party operation, validate these additions.

Public source references:
- https://github.com/openai/skills
- https://github.com/openai/plugins
- https://github.com/NousResearch/hermes-agent/tree/main/skills
- https://github.com/NousResearch/hermes-agent/tree/main/optional-skills
- https://opencode.ai/docs/skills
- https://opencode.ai/docs/cli/commands/
- https://antigravity.google/docs/skills/
- https://antigravity.google/docs/cli/reference/
- https://github.com/google-gemini/gemini-skills
- https://openrouter.ai/collections/free-models/
- https://console.groq.com/docs/rate-limits
- https://docs.github.com/en/github-models
- https://huggingface.co/docs/inference-providers/main/pricing

Rollback: use the previous v0.6 source commit or wheel, and retain prior local
queue snapshots and unmodified source checkouts. No Hermes runtime files or
upstream root settings were changed.

### 0.16.0 • Local decision review

Run `zeyin contra ./notes --headers` or `zeyin /contra ./notes --strict --snapshot ./review-001`.
The latter writes three private Markdown reports to a new directory outside the input.
Never commit those reports. Exit 2 in strict mode means findings or skipped files. Inspect coverage even on success.
Use YAML front matter with a stable key, e.g.

```yaml
---
key: render-rate
claim: 48000
assumption: studio
checked: 2026-12-01
---
```

Optional work and world must match exactly (default both empty). For verified zeyin-canon
JSON records include source, key, value, from and optional exclusive until, then pass
`--work demo --world canon --episode 12`. Undated claims do not expire.
Age uses checked, default threshold 90 days (--days). GHOST compares values checked in
the last 14 days with older ones. Differences are candidates, including numeric changes.
Free text needs human or /contra-pass review. Only scan trusted local directories.
Hidden paths, links and files over 512 KiB are excluded. No background scheduling.

For Claude Code open this framework directory with its Python environment active.
Project hooks scan notes at start, signal waits and run the framework tests on Stop
(one retry). /spec and reviewer support UI prototyping and review. Model selection
stays local. No MCP connection is added. To roll back, revert this feature commit
and reinstall the previous framework build.
