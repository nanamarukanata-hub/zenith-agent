"""Zenith terminal interface. Pure rendering; never starts providers itself."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
import textwrap
import unicodedata

# Observatory palette: restrained signal colours on the user's terminal background.
COLORS = {"brand": "36", "good": "32", "warn": "33", "muted": "90", "strong": "1"}
GROUPS = (
    ("Create", ("/code", "/design", "/novel", "/english", "/write", "/audio")),
    ("Investigate", ("/DeepResearch", "/plan", "/ultrareview", "/compat", "/test")),
    ("Operate", ("/agents", "/models", "/skills", "/sessions", "/memory", "/hooks")),
)

def use_color(stream, plain=False):
    return not plain and stream.isatty() and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"

def decorate(value, color, enabled=False):
    return f"\x1b[{COLORS[color]}m{value}\x1b[0m" if enabled else value

def clean(value):
    """Remove terminal controls from untrusted labels (including bidi overrides)."""
    return "".join(c if not unicodedata.category(c).startswith("C") else "?" for c in str(value))

def cells(value):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in value)

def clip(value, width):
    used=0
    out=[]
    for char in clean(value):
        n=cells(char)
        if used+n>width:break
        out.append(char);used+=n
    return "".join(out)

def status_data():
    from . import __version__, providers
    from .orchestrator import doctor
    return {"version":__version__,"mode":"explicit-execution","agents":doctor(),
            "apis":providers.catalog(),"network_checked":False}

def dashboard(data, width=80, color=False):
    width=max(24,min(width,120))
    paint=lambda text, style: decorate(text,style,color)
    rows=[paint("ZENITH AGENT", "brand")+"  "+clip("v"+data["version"],max(4,width-15)),
          paint("-"*width,"muted"),"Preview by default",
          "",paint("Native agents / PATH","strong")]
    for name,agent in data["agents"].items():
        tag="FOUND" if agent["found"] else "MISSING"
        rows.append(f"  {name:<12} {paint(tag,'good' if agent['found'] else 'warn')}")
    rows.extend(["",paint("API setup / local config","strong")])
    for name,api in data["apis"].items():
        configured=api.get("credential_configured")
        if api["policy"]=="local":
            label="LOCAL (unchecked)"
        elif configured and api.get("account_id_configured",True) and api.get("base_configured", True):
            label="KEY SET"
        else:label="SETUP NEEDED"
        line=f"  {name:<12} {label}"
        if len(line)>width:
            rows.extend(("  "+name,"    "+label))
        else:rows.append(line)
    rows.extend(["",paint("Commands","strong")])
    for title,commands in GROUPS:
        rows.append("  "+title)
        line="    "
        for command in commands:
            if cells(line)+len(command)+2>width:
                rows.append(line.rstrip());line="    "
            line+=command+"  "
        if line.strip():rows.append(line.rstrip())
    rows.append(paint("-"*width,"muted"))
    rows.extend(textwrap.wrap("Auth / connectivity not tested.",width))
    return "\n".join(rows)

def help_text():
    return (
        ":status    Refresh local agent and API setup\n"
        ":commands  Search slash commands, e.g. :commands review\n"
        ":quit      Exit console\n"
        "Use quoted task text and normal CLI flags.\n"
        "Examples:\n"
        '  /design "Design a terminal UI"\n'
        '  /DeepResearch "Compare audio interfaces"\n'
        '  /ultrarebiw "Review the architecture"\n'
        "Add --execute only when ready; provider consent flags still apply."
    )

def console(plain=False):
    from . import orchestrator as orch
    from .zenith import SLASH,ALIASES
    def render():
        print(dashboard(status_data(),shutil.get_terminal_size((80,24)).columns,use_color(sys.stdout,plain)))
    render()
    print(":help for controls; :quit to exit.")
    while True:
        try:
            line=input(decorate("zenith> ","brand",use_color(sys.stdout,plain))).strip()
        except (EOFError,KeyboardInterrupt):
            print();return 0
        if line in {":quit",":exit","exit","quit","/exit","/quit"}:return 0
        if line in {":help","help"}:
            print(help_text());continue
        if line==":status":
            render();continue
        if line==":commands" or line.startswith(":commands "):
            query=line[len(":commands"):].strip().casefold()
            for name in sorted(SLASH.keys()|ALIASES.keys()):
                if query in name.casefold():
                    target=ALIASES.get(name,name)
                    print(f"/{name}  {' '.join(SLASH[target])}")
            continue
        if not line:continue
        try:
            argv=shlex.split(line)
            if argv and (argv[0]=="console" or argv[:2]==["--json","console"]):
                raise ValueError("Nested console not supported")
            code=orch.main(argv)
            if code:print(f"Command exited with status {code}.",file=sys.stderr)
        except SystemExit as exc:
            if exc.code:print(f"Command exited with status {exc.code}.",file=sys.stderr)
        except (ValueError,OSError) as exc:
            print(f"zenith: {clean(exc)}",file=sys.stderr)
        except KeyboardInterrupt:
            print("\nCommand interrupted.",file=sys.stderr)

def main(argv):
    parser=argparse.ArgumentParser(prog="zenith dashboard",description="Local provider setup and command palette")
    parser.add_argument("--plain",action="store_true",help="Disable ANSI styling")
    parser.add_argument("--json",action="store_true",help="Machine-readable status")
    parser.add_argument("--width",type=int,default=None,help="Terminal layout width")
    args=parser.parse_args(argv)
    data=status_data()
    if args.json:
        print(json.dumps(data,ensure_ascii=False,indent=2))
    else:
        print(dashboard(data,args.width or shutil.get_terminal_size((80,24)).columns,use_color(sys.stdout,args.plain)))
    return 0
