# ZEYIN Agent package map

The public Python distribution is built from [omega/framework](omega/framework). Follow the [quick start](omega/framework/QUICKSTART.md) and [installation guide](omega/framework/docs/INSTALL.md). Local settings, authentication, manuscripts, databases and deployment receipts stay outside this tree.

| Area | Maintained source | How to inspect it |
| --- | --- | --- |
| Execution and adoption | [engine](omega/framework/omega_agent_tools/engine) | `run show`, `history`, `gate`, `verify` |
| Boarding and role profiles | [cockpit](omega/framework/omega_agent_tools/cockpit), [seat templates](omega/framework/omega_agent_tools/data/seats) | `seat list`, `seat card` |
| Instructions and contracts | [harness](omega/framework/omega_agent_tools/data/harness), [schemas](omega/framework/omega_agent_tools/data/contracts) | `selfcheck` |
| Equipment and distribution | [catalog](omega/framework/omega_agent_tools/data/catalog), [supply](omega/framework/omega_agent_tools/supply) | `catalog check`, `dist status` |
| Domain memory | [brain](omega/framework/omega_agent_tools/brain) | `brain --help` |
| Owner decisions and audit | [governance](omega/framework/omega_agent_tools/data/governance), [controls](omega/framework/omega_agent_tools/govern) | `standards list`, `review`, `audit verify` |
| Terminal and MCP | [ui](omega/framework/omega_agent_tools/ui) | `status --json`, `--tui`, `mcp config` |

Edit maintained sources and regenerate delivery artifacts. A receipt confirms delivery only. A content match requires a read-back check.
