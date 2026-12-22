#!/bin/sh
# ZEYIN Agent installer.
# Downloads one pinned release, checks it against the release's SHA256SUMS, and installs it into its own
# virtual environment. Nothing else changes: no sudo, no PATH edits, no shell start-up files.
#
#   sh install.sh                          the version pinned below
#   ZEYIN_VERSION=0.21.0 sh install.sh     another release
#   ZEYIN_VENV=/opt/zeyin sh install.sh    another place for the virtual environment
set -eu

VERSION="${ZEYIN_VERSION:-0.27.0}"
REPO="nanamarukanata-hub/zeyin-agent"
VENV="${ZEYIN_VENV:-$HOME/.local/share/zeyin/venv}"
BASE="https://github.com/$REPO/releases/download/zeyin-agent-v$VERSION"
WHEEL="omega_agent_tools-$VERSION-py3-none-any.whl"

say() { printf '%s\n' "$*" >&2; }
die() { say "zeyin install: $*"; exit 1; }

case "$VERSION" in *[!0-9A-Za-z.+-]*|'') die "not a version: $VERSION" ;; esac
command -v python3 >/dev/null 2>&1 || die "python3 is required (3.10 or newer)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "Python 3.10 or newer is required"
command -v git >/dev/null 2>&1 || die "git is required (2.30 or newer)"
if command -v curl >/dev/null 2>&1; then
  fetch() { curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 -o "$2" "$1"; }
elif command -v wget >/dev/null 2>&1; then
  fetch() { wget -q --https-only -O "$2" "$1"; }
else
  die "curl or wget is required"
fi
if command -v sha256sum >/dev/null 2>&1; then
  digest() { sha256sum "$1" | cut -d ' ' -f 1; }
elif command -v shasum >/dev/null 2>&1; then
  digest() { shasum -a 256 "$1" | cut -d ' ' -f 1; }
else
  die "sha256sum or shasum is required"
fi

TMP=$(mktemp -d 2>/dev/null || mktemp -d -t zeyin)
trap 'rm -rf "$TMP"' EXIT INT TERM

say "Downloading ZEYIN Agent $VERSION from github.com/$REPO"
fetch "$BASE/SHA256SUMS" "$TMP/SHA256SUMS" || die "cannot download SHA256SUMS for $VERSION"
fetch "$BASE/$WHEEL" "$TMP/$WHEEL" || die "cannot download $WHEEL"
WANT=$(awk -v f="$WHEEL" '$2 == f || $2 == "*" f { print $1 }' "$TMP/SHA256SUMS")
[ -n "$WANT" ] || die "$WHEEL is not listed in SHA256SUMS. Nothing was installed."
GOT=$(digest "$TMP/$WHEEL")
[ "$WANT" = "$GOT" ] || die "checksum mismatch for $WHEEL (SHA256SUMS $WANT, download $GOT). Nothing was installed."
say "Checksum OK"

if [ -e "$VENV" ] && [ ! -x "$VENV/bin/python" ]; then
  die "$VENV exists but is not a virtual environment. Nothing was installed."
fi
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV" || die "cannot create $VENV (on Debian and Ubuntu: apt install python3-venv)"
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade "$TMP/$WHEEL" || die "pip install failed"
GOT_VERSION=$("$VENV/bin/zeyin" --version 2>/dev/null) || die "installed, but $VENV/bin/zeyin does not start"

say ""
say "Installed $GOT_VERSION at $VENV/bin/zeyin"
say "Next:"
say "  $VENV/bin/zeyin selfcheck      # checks the suit itself, offline"
say "  $VENV/bin/zeyin env plan       # pinned tools and seats this machine still lacks; nothing changes"
say "To call it as zeyin, put $VENV/bin on PATH, or: ln -s $VENV/bin/zeyin ~/.local/bin/zeyin"
