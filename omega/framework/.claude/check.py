"""Project hooks. Only run fixed commands. Never interpolate event data."""
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
event = json.load(sys.stdin)
mode = sys.argv[1]
if mode == "status":
    labels = [(event.get("model") or {}).get("display_name"),
              (event.get("effort") or {}).get("level"),
              (event.get("context_window") or {}).get("used_percentage")]
    print(root.name, *(ascii(str(x)) for x in labels), "%")
elif mode == "wait":
    print("\aZENITH: input required", file=sys.stderr)
    print(json.dumps({"systemMessage": "ZENITH: input required"}))
elif mode == "start":
    config = root / ".mcp.json"
    if config.is_file() and not config.is_symlink():
        servers = json.loads(config.read_text(encoding="utf8")).get("mcpServers", {})
        print("Project MCP entries (configuration only):", len(servers))
    if (root / "notes").is_dir() and not (root / "notes").is_symlink():
        sys.exit(subprocess.call([sys.executable, "-m", "omega_agent_tools.contra",
                                  "notes", "--headers"], cwd=root))
elif mode == "stop":
    try:
        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                                cwd=root, stderr=subprocess.PIPE, stdout=subprocess.PIPE, timeout=90)
        if result.returncode == 0 and b"Ran 0 tests" not in result.stderr:
            sys.exit(0)
        print(result.stderr[-2000:].decode(errors="replace"), file=sys.stderr)
    except subprocess.TimeoutExpired:
        print("Verification timed out", file=sys.stderr)
    if event.get("stop_hook_active"):
        print(json.dumps({"systemMessage": "Verification still failed. Report incomplete."}))
        sys.exit(0)
    sys.exit(2)
