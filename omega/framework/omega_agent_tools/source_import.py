"""Fetch pinned official skill archives for local review; never execute their contents."""
from __future__ import annotations
import io
import json
import re
import tarfile
import urllib.request
from pathlib import Path,PurePosixPath
from .providers import _NoRedirect

SOURCES={"openclaw":("openclaw/openclaw",("skills/",)),
         "gemini":("google-gemini/demolab",("skills/",)),
         "claude":("anthropics/skills",("skills/",)),
         "codex":("openai/skills",("skills/",)),
         "codex-plugins":("openai/plugins",("plugins/",".agents/skills/")),
         "antigravity-gemini":("google-gemini/gemini-skills",("skills/",)),
         "hermes":("NousResearch/hermes-agent",("skills/","optional-skills/")),
         "opencode":("anomalyco/opencode",(".opencode/skills/","packages/plugins/","packages/core/src/plugin/skill/"))}
MAX_ARCHIVE=64*1024*1024
MAX_TOTAL=128*1024*1024

def fetch(provider,revision,destination,opener=None):
    if provider not in SOURCES or not re.fullmatch("[0-9a-fA-F]{40}",revision):
        raise ValueError("Choose a supported official repository and exact 40-character commit SHA")
    repo,prefixes=SOURCES[provider]
    dest=Path(destination)
    if dest.exists() or dest.is_symlink():raise ValueError("Destination must be new")
    url=f"https://codeload.github.com/{repo}/tar.gz/{revision.lower()}"
    opener=opener or urllib.request.build_opener(_NoRedirect(),urllib.request.ProxyHandler({}))
    with opener.open(url,timeout=60) as response:
        data=response.read(MAX_ARCHIVE+1)
    if len(data)>MAX_ARCHIVE:raise ValueError("Archive limit exceeded; obtain reviewed local checkout manually")
    files={};total=0
    with tarfile.open(fileobj=io.BytesIO(data),mode="r:gz") as archive:
        for i,entry in enumerate(archive):
            total+=entry.size
            if i>20000 or total>MAX_TOTAL:raise ValueError("Expanded archive limit exceeded")
            path=PurePosixPath(entry.name)
            if path.is_absolute() or ".." in path.parts or "\\" in entry.name or any(":" in part for part in path.parts):
                raise ValueError("Unsafe archive path")
            if len(path.parts)<2:continue
            rel=PurePosixPath(*path.parts[1:]).as_posix()
            if not rel.startswith(prefixes) and rel not in {"LICENSE","LICENSE.md","LICENSE.txt","COPYING"}:continue
            if entry.isdir():continue
            if not entry.isfile():raise ValueError("Non-regular entry in skill archive rejected")
            if rel in files:raise ValueError("Duplicate archive path")
            if entry.size>8*1024*1024:raise ValueError("Skill resource too large")
            stream=archive.extractfile(entry)
            if stream is None:raise ValueError("Unreadable entry")
            files[rel]=stream.read()
    if not any(x.endswith("/SKILL.md") for x in files):raise ValueError("No skill bundles found at known official paths")
    dest.mkdir(mode=0o700)
    for rel,value in files.items():
        path=dest/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(value)
    manifest={"repository":repo,"commit":revision.lower(),"url":url,"files":len(files),"status":"unreviewed; do not install or execute"}
    (dest/"zeyin-source.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    return manifest
