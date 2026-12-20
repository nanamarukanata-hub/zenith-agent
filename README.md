# ZEYIN Agent

**A cross-platform multi-agent CLI and Skills framework for PROJECT OMEGA.**

ZEYIN Agent helps you work with locally installed AI agents, inspect and
adapt Skills, organize tasks, and independently verify results from a single
terminal interface. Execution is explicit; preview and offline inspection are
available without model credentials.

## Quick start

Requires Python 3.10 or newer. Install from source:

```sh
git clone https://github.com/nanamarukanata-hub/zenith-agent.git
cd zenith-agent
python -m pip install "./omega/framework[mcp]"
zeyin --version
zeyin tui
```

## Teams and local evidence

Preview first with `zeyin /team`, `zeyin /studio` or `zeyin /team-research`.
Use `zeyin /autodev "Fix the regression" --execute` only with a trusted repository
and configured CLI providers. See the [team guide](omega/framework/TEAM.md).

## Command center

| Command | Purpose |
| --- | --- |
| `zeyin tui` | Full-screen keyboard-driven command navigator |
| `zeyin dashboard` | Local agent and API configuration status |
| `zeyin console` | Interactive command palette |
| `zeyin compat commands --summary` | Curated command interoperability inventory |
| `zeyin /ultrareview "Review the repository"` | Preview an independent review |
| `zeyin /deepresearch "Research the topic"` | Preview a research workflow |

The v0.10.0 toolkit contains six native-agent adapters and an inventory of
380 curated command entries. Similar local operations are not guaranteed
to match every native feature or command option.

## Documentation

- [Installation and CLI reference](omega/framework/README.md)
- [Terminal design](omega/framework/TERMINAL-DESIGN.md)
- [Cross-platform CI](omega/framework/CI.md) — Windows, Linux and macOS; x64 and ARM64
- [Live CI results](https://github.com/nanamarukanata-hub/zenith-agent/actions/workflows/zenith-ci.yml)
- [Verification record](omega/framework/VERIFICATION.md)
- [Changelog](omega/framework/CHANGELOG.md)

## License

See [LICENSE](LICENSE) and the [framework license](omega/framework/LICENSE).
Existing copyright notices and upstream licenses are retained in the source tree.
