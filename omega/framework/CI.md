# ZEYIN Agent cross-platform verification

A single ZEYIN-specific workflow runs builds, package dependency checks, all
unit/integration fixtures and isolated installed CLI smoke checks. It does not
replace upstream Hermes workflows or execute remote model requests.

## Matrix

| Runner | Architecture | CPython |
| --- | --- | --- |
| ubuntu-24.04 | x64 | 3.10–3.15 |
| windows-2025 | x64 | 3.10–3.15 |
| macos-15 | arm64 | 3.10–3.15 |
| ubuntu-24.04-arm | arm64 | 3.13 |
| windows-11-arm | arm64 | 3.13 |
| macos-15-intel | x64 | 3.13 |

21 planned test jobs, followed by a single aggregate gate. Additional
architecture rows cover the runner at a representative version, not every
possible CPU and Python combination. Python 3.15 is included to detect
dependency incompatibilities with the current stable interpreter. Native
Windows terminal interaction, physical hardware and live provider behavior
remain outside this offline runner matrix.

Only ZEYIN source/skill/workflow changes trigger automatic runs. Obsolete
runs are cancelled and concurrency limited to four matrix jobs. Each
matrix row builds and installs its own wheel with the MCP extra, checks
dependencies, runs tests and verifies the actual installed CLI separately
from the source tree. Smoke checks include terminal sizing, 6 adapters,
380+ commands, SHA-pinned bundled adaptations, and local skill
audit/lock/export/verify. A single Linux-built wheel is retained for
review for seven days; it is not a PyPI release. The aggregate gate is
successful only when all 21 test jobs pass.

## Run locally

From the framework directory in a fresh Python environment:

```sh
python -m pip wheel --no-deps . -w dist
python ci/check.py install
python -m pip check
python -m unittest discover -s tests -v
python ci/check.py smoke
```

## Security and rollout

The workflow has read-only repository permissions, full SHA-pinned
first-party Actions, no checkout credentials persisted, and no provider
API keys injected. It triggers on ordinary pull requests, not
pull_request_target. Only public package artifacts are retained. No branch
protection, upstream dependencies, release publishing settings or external
secrets are changed. From the GitHub Actions page, a maintainer can manually
start the full matrix after enabling repository Actions. Existing upstream
workflows may also become eligible when repository-level Actions is enabled;
do not widen token permissions or bypass a platform restriction.

Rollback: revert this CI integration commit; no private data is deleted.

Sources: GitHub-hosted runner reference
https://docs.github.com/en/actions/reference/runners/github-hosted-runners ;
Python 3.15 stable release https://www.python.org/downloads/release/python-3150/
