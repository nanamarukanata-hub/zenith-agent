"""Version-sensitive vendor command inventory and explicit compatibility plans.

Names only; no vendor command implementation or account access is copied.
Coverage is a curated documented snapshot, not a complete runtime registry.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

SOURCES={
    "claude":"https://code.claude.com/docs/en/commands",
    "codex":"https://github.com/openai/codex/blob/main/codex-rs/tui/src/slash_command.rs",
    "opencode":"https://opencode.ai/docs/cli/tui/",
    "antigravity":"https://antigravity.google/docs/cli/reference/",
    "hermes":"https://hermesagent.com/docs/reference/slash-commands",
    "openclaw":"https://github.com/openclaw/openclaw/blob/main/docs/tools/slash-commands.md",
}
# Documented names observed on the cited surfaces. Dynamic Skills, plugins,
# unlisted feature flags, account-only and removed commands are not assumed.
VENDOR={
 "claude":"add-dir agents background batch btw cd changelog chrome claude-api claude-approvals claude-in-chrome clear code-review color compact config context copy cost dataviz debug deep-research design diff doctor effort exit feedback fork help hooks init mcp memory model permissions plugin rate-limit-options recap reload-plugins reload-skills remote-control remote-env rename restart resume review rewind run run-skill-generator sandbox schedule scroll-speed security-review setup-bedrock setup-vertex ship simplify skill-doctor skills status tasks theme usage verify design-sync desktop eval-builder export fast fewer-permission-prompts focus goal heapdump ide import insights install-github-app install-slack-app keybindings list-agents login logout loop mobile motion notifications output-style passes plugin-authoring powerup privacy-settings project radio slides stats statusline steward stickers stop subtask tags team-onboarding teleport terminal-setup tui ultrareview update-config",
 "codex":"approve agents cloud cloud-environment compact fast feedback fork goal ide-context init local mcp memories model permissions plan project raw reasoning review side status subagents worktree presets daybreak ide keymap vim setup-default-sandbox experimental skills import hooks rename new archive delete resume app compact config recap voice persistent dot btw copy export tui diff mention daemon rc remote warnings cd pwd cwd usage debug-config title statusline theme pets pet apps plugins logout quit exit rollout ps stop clean clear",
 "opencode":"agents btw editor exit help highlights models new redo sessions undo",
 "antigravity":"add-dir agents agy-customizations antigravity-guide artifact boost browser btw changelog clear compact config context copy credentials credits diff effort exit feedback fork goal grill-me help hooks keybindings learn logout mcp migrate-agent-settings model open permissions plan plugin projects rename remote-control resume rewind schedule skills statusline tasks swarm teamwork theme thinking title usage voice",
 "hermes":"agents autoprune backup bg billing blueprint browser bundles busy clear compress config connectors copy cron curator debug diff fast footer handoff help history image init insights journey kanban learn login mcp memory model new palette paste pet plan platforms prompt reasoning retry rewind rollback save skin skills statusbar suggestions tasks timestamps title tools toolsets undo update usage version voice wake whoami worktree yolo approvals resume status goal",
 "openclaw":"new reset name fork compact stop session export-session export-trajectory think verbose trace fast reasoning elevated exec login model models queue followup steer help commands tools status goal dashboard diagnostics openclaw context whoami usage skill learn loop allowlist approve btw subagents acp agents config mcp plugins debug restart update send tts activation bash pair voice codex card bot-ping bot-version bot-help bot-upgrade bot-logs",
}
# Operator-level equivalent; exact state and semantics stay with the vendor.
EQUIVALENT={
 "claude":{"btw":"/btw","goal":"/goal","ultrareview":"/ultrareview","dataviz":"/design","simplify":"/simplify","export":"/export-session","verify":"/test","hooks":"/hooks","tui":"/tui","code-review":"/review","review":"/review","deep-research":"/deepresearch","design":"/design","diff":"/diff","rewind":"/undo","compact":"/fork","context":"/session-context","skills":"/skills","help":"/help","usage":"/usage","plan":"/plan","security-review":"/security-review"},
 "codex":{"goal":"/goal","fork":"/fork","review":"/review","plan":"/plan","compact":"/compact","status":"/doctor","side":"/btw","mcp":"/mcp"},
 "opencode":{"btw":"/btw","undo":"/undo","redo":"/redo","sessions":"/sessions","models":"/models","help":"/help","agents":"/agents"},
 "antigravity":{"boost":"/swarm","btw":"/btw","artifact":"/artifact","goal":"/goal","grill-me":"/grill-me","hooks":"/hooks","plan":"/plan","fork":"/fork","rewind":"/undo","schedule":"/schedule","skills":"/skills","swarm":"/swarm","teamwork":"/swarm","help":"/help","diff":"/diff","usage":"/usage"},
 "hermes":{"plan":"/plan","memory":"/memory","skills":"/skills","cron":"/schedule","rollback":"/undo","diff":"/diff","usage":"/usage","save":"/export-session","palette":"/tui","help":"/help","goal":"/goal"},
 "openclaw":{"status":"/doctor","goal":"/goal","fork":"/fork","compact":"/fork","export-session":"/export-session","usage":"/usage","btw":"/btw","help":"/help","context":"/session-context"},
}
# Never silently replicate a permission bypass, credential/billing mutation,
# transmission, or vendor-private state. Native interaction remains operator-run.
RESTRICTED={"approve","approvals","yolo","permissions","credentials","credits","billing","login","logout","raw","remote-control","handoff","feedback","ship","sandbox","setup-bedrock","setup-vertex","claude-approvals","elevated","exec","bash","allowlist","send","steer","pair","setup-default-sandbox","install-github-app","install-slack-app","steward","heapdump","privacy-settings","debug-config"}
REMOVED={"antigravity":{"codesearch","cs","search"},"claude":{"ultraplan","pr-comments","design-login"}}

def plan(agent,command):
    from .orchestrator import AGENTS
    if agent not in AGENTS:raise ValueError("Unknown vendor")
    name=command.strip().lstrip("/").casefold()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}",name):raise ValueError("Select one documented command name, never a command line")
    known=name in VENDOR[agent].split() or name in REMOVED.get(agent,set())
    entry={"agent":agent,"command":"/"+name,"documented":known,"source":SOURCES[agent],"executed":False}
    if name in REMOVED.get(agent,set()):
        return {**entry,"status":"removed","route":None,"note":"Documented as removed; not emulated."}
    if name in RESTRICTED:
        return {**entry,"status":"native-restricted","route":None,
                "note":"Requires native operator action and vendor permissions; ZEYIN does not automate this action."}
    launch=["zeyin","native","--execute"]+(["--allow-openclaw-native"] if agent=="openclaw" else [])+[agent]
    if name in EQUIVALENT[agent]:
        equivalent=EQUIVALENT[agent][name]
        return {**entry,"status":"local-equivalent","route":["zeyin",equivalent],"native_launch":launch,
                "native_command":"/"+name,"note":"Similar objective only; argument syntax, state, billing, UI and effects differ. Inspect local --help before use."}
    return {**entry,"status":"native-only" if known else "unknown-version-dependent",
            "native_launch":launch,"native_command":"/"+name,
            "note":"After launching the installed official client, check its command menu. No vendor slash command is injected or executed by this plan."}

def inventory(agent=None,query=None):
    agents=[agent] if agent else list(VENDOR)
    if any(a not in VENDOR for a in agents):raise ValueError("Unknown vendor")
    rows=[]
    for a in agents:
        for name in sorted(set(VENDOR[a].split())|set(REMOVED.get(a,()))):
            if not query or query.casefold() in name.casefold():
                rows.append(plan(a,name))
    counts={}
    for r in rows:counts[r["status"]]=counts.get(r["status"],0)+1
    return {"count":len(rows),"statuses":counts,"entries":rows,"sources":{a:SOURCES[a] for a in agents},
            "note":"Curated documented names; dynamic, hidden and product-version-specific commands are not exhaustive. Exact native functionality is not claimed."}

# Actual help flags to check without a model turn. Vendor names not present in
# locally installed versions remain unknown rather than guessed.
HELP={
 "claude":(("--help",),("--print","--permission-mode","--output-format")),
 "codex":(("exec","--help"),("--sandbox","--json","--ephemeral","--skip-git-repo-check")),
 "opencode":(("run","--help"),("--agent","--standalone","--model")),
 "antigravity":(("--help",),("--mode","--sandbox","--output-format")),
 "hermes":(("chat","--help"),("--oneshot","--max-turns")),
 "openclaw":(("agent","exec","--help"),("--isolated","--config-override","--json")),
}

def _run(exe,args,cwd,timeout):
    # A help/version probe runs installed code; no shell, no model prompt, no
    # logging of raw output. An installed extension may still have side effects.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        r=subprocess.run([*exe,*args],cwd=cwd,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                         timeout=timeout,shell=False,check=False)
        stdout.seek(0);data=stdout.read(1024*1024+1)
        if len(data)>1024*1024:raise ValueError("Native help output exceeds verification limit")
        return r.returncode,data.decode("utf-8",errors="replace")

def probe(agent,execute=False,timeout=10):
    from .orchestrator import executable_for,launcher_argv,OmegaError
    if agent not in VENDOR or not 1<=timeout<=30:raise ValueError("Invalid vendor or timeout")
    command,flags=HELP[agent]
    result={"agent":agent,"executed":execute,"checks":["--version"," ".join(command)],"source":SOURCES[agent],"network_checked":False}
    try:exe=executable_for(agent)
    except OmegaError:return {**result,"status":"missing-executable"}
    if not execute:return {**result,"status":"preview"}
    exe=launcher_argv(agent,exe)
    try:
        with tempfile.TemporaryDirectory(prefix="zeyin-help-") as d:
            version_rc,version=_run(exe,("--version",),Path(d),timeout)
            help_rc,help_text=_run(exe,command,Path(d),timeout)
        match=re.search(r"\b\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?\b",version)
        visible={f:bool(re.search(r"(?<![\w-])"+re.escape(f)+r"(?![\w-])",help_text)) for f in flags}
        return {**result,"status":"help-verified" if version_rc==help_rc==0 else "probe-failed",
                "version":match.group(0) if match else None,"version_returncode":version_rc,"help_returncode":help_rc,
                "help_sha256":hashlib.sha256(help_text.encode()).hexdigest(),"advertised_flags":visible,
                "note":"Actual local help output, not authentication or execution proof."}
    except (subprocess.TimeoutExpired,OSError,ValueError):
        return {**result,"status":"probe-failed","note":"Native help failed or exceeded the local limit; raw output withheld."}
