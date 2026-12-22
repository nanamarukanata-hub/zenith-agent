# ZEYIN Agent

ZEYIN Agent 0.25.0 (preview)

- Use `/seats` to list available pilots and `/use writer=NAME` to assign a seat for interactive shortcuts. Changes discard pending previews. `/use reset` restores defaults.
- On Linux without PSI, light jobs check memory with an extra reserve and check load average. Missing pressure measurements are reported on stderr.
- Start `zeyin` in a terminal. Use `/code`, `/write`, `/research` or `/play` followed by a request. Review the plan with `/plan`. Use `/edit` for editing jobs or `/do` for read-only jobs. Each preview can be used once. `/cancel` drops it.
- Use `/last`, `/history`, `/gates` and `/check` to follow a job. `zeyin history RUN` and MCP tool `zeyin_history` show candidate ancestry, generation, recorded verdicts and the current project head.
- Verification now checks the saved plan against its digest in the candidate and matches verdicts to the run and content. Candidates created before 0.25 lack this digest. Rerun outstanding jobs before adoption. Existing adoptions are unchanged.
- Includes the 0.24 MCP bridge and offline watch command. Linux execution requires configured seats. This preview does not certify live providers or disaster recovery.

To roll back, reinstall the previous wheel from release zeyin-agent-v0.23.0. Keep a separate backup of ZEYIN_HOME before upgrading.
