"""Original full-screen Zenith command navigator, with terminal-safe fallback."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import os
import shlex
import shutil
import sys
from .terminal import cells, clip, clean, status_data, use_color

# Original observatory design: cyan title, slate separators, amber status,
# high-contrast reverse video for focus. Layout works without colour.
PREFERRED = ("dashboard","code","design","novel","english","deepresearch","ultrareview",
             "workflow","goal","sessions","skills","compat","quality","models","agents")
DESCRIPTION = {
    "dashboard":"Inspect local agent and API setup",
    "code":"Independent workspace agent; explicit execution and edit consent",
    "design":"Route a UI/design task to a configured agent",
    "novel":"Japanese fiction profile",
    "english":"English fiction profile",
    "deepresearch":"Collect, verify and synthesize source evidence",
    "ultrareview":"Independent multi-agent review",
    "workflow":"Plan, implement and review with separate agents",
    "goal":"Manage local evidence and acceptance criteria",
    "sessions":"List explicit local session journals",
    "skills":"Inspect pinned and installed skill sources",
    "compat":"Inspect feature compatibility and native routes",
    "quality":"Benchmark actual model answers and reported usage",
    "models":"List configured API adapters, not remote model inventory",
    "agents":"List native routing roles",
    "undo":"Preview or revert journaled file changes",
    "redo":"Preview or restore journaled file changes",
    "native":"Open installed official agent CLI with explicit consent",
    "test":"Run project tests only with explicit project-code permission",
}

@dataclass(frozen=True)
class Entry:
    name: str
    route: tuple[str,...]
    description: str
    alias_of: str | None = None

def entries():
    from .zenith import SLASH, ALIASES
    names=list(PREFERRED)+sorted(set(SLASH)-set(PREFERRED))
    result=[Entry(name,tuple(SLASH[name]),DESCRIPTION.get(name,"Zenith command: "+" ".join(SLASH[name]))) for name in names if name in SLASH and name!="tui"]
    result.extend(Entry(name,tuple(SLASH[target]),"Alias for /"+target,target)
                  for name,target in sorted(ALIASES.items()) if target!="tui")
    return result

@dataclass
class State:
    query: str = ""
    index: int = 0

    def matches(self, rows):
        q=self.query.strip().lstrip("/").casefold()
        # Search all aliases and routes; prioritize exact then prefix matches.
        hits=[x for x in rows if not q or q in (x.name+" "+x.description+" "+" ".join(x.route)).casefold()]
        if q:
            hits.sort(key=lambda e:(e.name.casefold()!=q,not e.name.casefold().startswith(q)))
        return hits

    def apply(self,key,rows,visible=10):
        matches=self.matches(rows)
        if key=="up":self.index=max(0,self.index-1)
        elif key=="down":self.index=min(max(0,len(matches)-1),self.index+1)
        elif key=="pageup":self.index=max(0,self.index-max(1,visible))
        elif key=="pagedown":self.index=min(max(0,len(matches)-1),self.index+max(1,visible))
        elif key=="home":self.index=0
        elif key=="end":self.index=max(0,len(matches)-1)
        elif key=="backspace":self.query=self.query[:-1];self.index=0
        elif key=="clear":self.query="";self.index=0
        elif key=="esc":
            if self.query:self.query="";self.index=0
            else:return "quit"
        elif key=="quit":return "quit"
        elif key=="refresh":return "refresh"
        elif key=="enter":
            if matches:return matches[min(self.index,len(matches)-1)]
        elif len(key)==1 and key.isprintable() and len(self.query)<100:
            self.query+=key;self.index=0
        return None

def _pad(value,width):
    value=clip(value,width)
    return value+" "*max(0,width-cells(value))

def _style(value,code,color):
    return f"\x1b[{code}m{value}\x1b[0m" if color else value

def render(state,rows,data,width,height,color=False):
    """Every line is bounded by terminal cells; no network requests, no ANSI input."""
    width=max(1,min(width,150));height=max(1,min(height,46))
    out=[]
    if width<24 or height<9:
        return "\n".join(clip(x,width) for x in ["Zenith Agent","Resize for command palette","Esc: exit"][:height])
    wide=width>=78 and height>=15
    title="Zenith Agent  "+str(data["version"])
    out.append(_style(clip(title,width),"1;36",color))
    out.append(clip("Command navigation  |  Preview unless explicitly authorized",width))
    out.append(_style("-"*width,"90",color))
    matches=state.matches(rows)
    selected=min(state.index,max(0,len(matches)-1))
    query=clip("Find: /"+state.query+"_",width)
    out.append(query)
    if wide:
        left=max(30,min(width//2,54));right=width-left-3
        available=height-7
        out.append(_pad("Commands ("+str(len(matches))+")",left)+" | "+clip("Selected command / readiness",right))
        detail=[]
        if matches:
            e=matches[selected]
            detail=[("/"+e.name,"1;36"),(e.description,"0"),("Route: "+" ".join(e.route),"0"),("","0")]
        else:detail=[("No matching command.","33"),("Change the search text.","0"),("","0")]
        detail += [("Native executables (PATH):","1")]
        detail += [(f"{name:<12} "+("found" if d["found"] else "missing"),"32" if d["found"] else "33") for name,d in data["agents"].items()]
        detail += [("API credentials (presence):","1")]
        for name,d in data.get("apis",{}).items():
            if d["policy"]=="local":label="local / unchecked"
            elif d.get("credential_configured") and d.get("account_id_configured",True) and d.get("base_configured",True):label="set / unchecked"
            else:label="setup needed"
            detail.append((name+": "+label,"0"))
        start=max(0,min(selected-available+1,len(matches)-available))
        for i in range(available):
            pos=start+i
            if pos<len(matches):
                e=matches[pos];label=("> " if pos==selected else "  ")+"/"+e.name
                item=_style(_pad(label,left),"7" if pos==selected else "0",color)
            else:item=" "*left
            content,style=detail[i] if i<len(detail) else ("","0")
            out.append(item+" | "+_style(clip(content,right),style,color))
    else:
        available=max(1,height-8)
        out.append(clip("Commands ("+str(len(matches))+")",width))
        start=max(0,min(selected-available+1,len(matches)-available))
        for i in range(available):
            pos=start+i
            if pos<len(matches):
                line=("> " if pos==selected else "  ")+"/"+matches[pos].name
                out.append(_style(clip(line,width),"7" if pos==selected else "0",color))
            else:out.append("")
        out.append(clip(matches[selected].description if matches else "No matching command.",width))
    out.append(_style("-"*width,"90",color))
    out.append(clip("Up/Down  Enter: open  Esc: clear/exit  Ctrl+R: refresh",width))
    return "\n".join(out[:height])

@contextmanager
def screen():
    """Enable alternate screen and raw keyboard; always restore console state."""
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.environ.get("TERM")=="dumb":
        raise OSError("Full-screen TUI needs an interactive VT terminal")
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.GetStdHandle.argtypes=[wintypes.DWORD]
        kernel.GetStdHandle.restype=wintypes.HANDLE
        kernel.GetConsoleMode.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        handle=kernel.GetStdHandle(-11 & 0xffffffff);mode=wintypes.DWORD()
        if not kernel.GetConsoleMode(handle,ctypes.byref(mode)) or not kernel.SetConsoleMode(handle,mode.value|4):
            raise OSError("Windows terminal does not support VT mode")
        restore=lambda:kernel.SetConsoleMode(handle,mode.value)
    else:
        import termios,tty
        fd=sys.stdin.fileno();mode=termios.tcgetattr(fd);tty.setcbreak(fd)
        restore=lambda:termios.tcsetattr(fd,termios.TCSADRAIN,mode)
    try:
        sys.stdout.write("\x1b[?1049h\x1b[?25l");sys.stdout.flush()
        yield
    finally:
        try:
            sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?1049l");sys.stdout.flush()
        finally:restore()

def read_key():
    if os.name=="nt":
        import msvcrt
        c=msvcrt.getwch()
        if c in ("\x00","\xe0"):
            return {"H":"up","P":"down","G":"home","O":"end","I":"pageup","Q":"pagedown"}.get(msvcrt.getwch(),"ignore")
    else:
        import select
        fd=sys.stdin.fileno()
        raw=os.read(fd,1)
        if not raw:return "quit"
        if raw==b"\x1b":
            while len(raw)<8 and select.select([fd],[],[],0.045)[0]:
                raw+=os.read(fd,1)
                if raw[-1:] in b"ABHF~":break
            return {b"\x1b":"esc",b"\x1b[A":"up",b"\x1b[B":"down",b"\x1b[H":"home",b"\x1b[F":"end",b"\x1b[5~":"pageup",b"\x1b[6~":"pagedown",b"\x1bOH":"home",b"\x1bOF":"end"}.get(raw,"ignore")
        # Decode complete UTF-8 keystrokes, not partial multibyte fragments.
        leading=raw[0]
        extra=1 if 0xc2<=leading<=0xdf else 2 if 0xe0<=leading<=0xef else 3 if 0xf0<=leading<=0xf4 else 0
        for _ in range(extra):
            if not select.select([fd],[],[],0.12)[0]:return "ignore"
            raw+=os.read(fd,1)
        c=raw.decode("utf-8",errors="replace")
    return {"\r":"enter","\n":"enter","\x1b":"esc","\x03":"quit","\x04":"quit","\x08":"backspace","\x7f":"backspace","\x15":"clear","\x12":"refresh"}.get(c,c)

def _open(entry):
    """Leave alternate screen before line input, actual CLI and native output."""
    from .orchestrator import main as cli
    print(f"Zenith  /{entry.name}\n{entry.description}\nRoute: {' '.join(entry.route)}")
    print("Enter arguments using quotes; blank opens help; :cancel returns.")
    print("Execution/edit/provider flags are never inserted automatically.")
    try:
        text=input(f"/{entry.name} ").strip()
        if text==":cancel":return
        args=shlex.split(text) if text else ["--help"]
        try:code=cli(["/"+entry.name,*args])
        except SystemExit as exc:code=exc.code
        if code:print(f"Command exited with status {code}.")
        input("Enter to return to Zenith...")
    except (EOFError,KeyboardInterrupt):return
    except (ValueError,OSError) as exc:
        print("zenith: "+clean(exc),file=sys.stderr)
        try:input("Enter to return...")
        except (EOFError,KeyboardInterrupt):pass

def main(argv):
    p=argparse.ArgumentParser(prog="zenith tui",description="Full-screen searchable command navigator")
    p.add_argument("--snapshot",action="store_true",help="Print a static plain frame instead of opening the terminal")
    p.add_argument("--plain",action="store_true",help="Disable color; retains keyboard navigation")
    p.add_argument("--width",type=int,default=100,help="Snapshot width")
    p.add_argument("--height",type=int,default=26,help="Snapshot height")
    p.add_argument("--query",default="",help="Initial command filter")
    args=p.parse_args(argv)
    rows=entries();data=status_data();state=State(clean(args.query)[:100])
    if args.snapshot:
        print(render(state,rows,data,args.width,args.height));return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.environ.get("TERM")=="dumb":
        print("Zenith TUI requires a VT terminal; use zenith console or zenith tui --snapshot.",file=sys.stderr)
        return 2
    try:
        while True:
            chosen=None
            with screen():
                while True:
                    size=shutil.get_terminal_size((100,26))
                    frame=render(state,rows,data,max(1,size.columns-1),size.lines,use_color(sys.stdout,args.plain))
                    sys.stdout.write("\x1b[H\x1b[2J"+frame.replace("\n","\r\n"));sys.stdout.flush()
                    choice=state.apply(read_key(),rows,max(1,size.lines-8))
                    if choice=="quit":return 0
                    if choice=="refresh":data=status_data()
                    if isinstance(choice,Entry):chosen=choice;break
            if chosen:_open(chosen)
    except KeyboardInterrupt:return 0
    except OSError as exc:
        print(f"zenith tui: {clean(exc)}; use zenith console",file=sys.stderr);return 2
