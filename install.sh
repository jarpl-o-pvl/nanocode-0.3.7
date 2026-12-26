#!/bin/sh
# NanoCode installer for Linux and Termux (Android).
set -eu
REPO="${NANOCODE_REPO:-jarpl-o-pvl/nanocode-0.3.7}"
VERSION="${NANOCODE_VERSION:-1.0.1 Beta}"
TERMUX_PREFIX_DIR=""
if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux ]; then
  TERMUX_PREFIX_DIR="${PREFIX:-/data/data/com.termux/files/usr}"
fi
PREFIX="${NANOCODE_PREFIX:-${TERMUX_PREFIX_DIR:-$HOME/.local}}"
LIB_DIR="$PREFIX/lib/nanocode"
BIN_DIR="$PREFIX/bin"
URL="${NANOCODE_TARBALL_URL:-https://github.com/$REPO/archive/refs/heads/main.tar.gz}"
say() { printf '%s\n' "$*"; }
die() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }
PY=""
for cand in python3 python python3.13 python3.12 python3.11 python3.10; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$(command -v "$cand")"
      break
    fi
  fi
done
if [ -z "$PY" ]; then
  die "нужен Python 3.10 или новее."
fi
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT HUP INT TERM
ARCHIVE="$TMP/nanocode.tar.gz"
downloaded=""
if command -v curl >/dev/null 2>&1; then
  curl -fsSL --retry 3 -o "$ARCHIVE" "$URL" && downloaded="1" || true
fi
if [ -z "$downloaded" ] && command -v wget >/dev/null 2>&1; then
  wget -q -O "$ARCHIVE" "$URL" && downloaded="1" || true
fi
if [ -z "$downloaded" ]; then
  "$PY" - "$URL" "$ARCHIVE" <<'PYEOF' && downloaded="1" || true
import sys, urllib.request
url, dest = sys.argv[1], sys.argv[2]
req = urllib.request.Request(url, headers={"User-Agent": "NanoCode-installer"})
with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
    out.write(resp.read())
PYEOF
fi
[ -n "$downloaded" ] || die "не удалось скачать $URL"
if command -v tar >/dev/null 2>&1; then
  tar -xzf "$ARCHIVE" -C "$TMP" || die "не удалось распаковать"
else
  "$PY" - "$ARCHIVE" "$TMP" <<'PYEOF' || die "не удалось распаковать"
import sys, tarfile
with tarfile.open(sys.argv[1], "r:gz") as tar:
    tar.extractall(sys.argv[2])
PYEOF
fi
SRC="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -n 1)"
[ -n "$SRC" ] && [ -d "$SRC/nanocode" ] || die "в архиве нет каталога nanocode"
say "Устанавливаю в $LIB_DIR …"
rm -rf "$LIB_DIR"
mkdir -p "$LIB_DIR" "$BIN_DIR"
cp -R "$SRC/nanocode" "$LIB_DIR/nanocode"
CLI_URL="https://raw.githubusercontent.com/$REPO/054f5148986a4794244029fed1adb0e5788810eb/nanocode/cli.py"
if command -v curl >/dev/null 2>&1; then
  curl -fsSL -o "$LIB_DIR/nanocode/cli.py" "$CLI_URL" 2>/dev/null || true
elif command -v wget >/dev/null 2>&1; then
  wget -q -O "$LIB_DIR/nanocode/cli.py" "$CLI_URL" 2>/dev/null || true
fi
[ -f "$SRC/scripts/patch_tui_install.py" ] && "$PY" "$SRC/scripts/patch_tui_install.py" "$LIB_DIR/nanocode/tui.py"
find "$LIB_DIR" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
cat > "$LIB_DIR/nanocode-entry.py" <<'PYEOF'
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nanocode.cli import main
if __name__ == "__main__":
    raise SystemExit(main())
PYEOF
cat > "$BIN_DIR/nanocode" <<EOF
#!/bin/sh
exec "$PY" "$LIB_DIR/nanocode-entry.py" "\$@"
EOF
chmod 755 "$BIN_DIR/nanocode"
"$BIN_DIR/nanocode" --version >/dev/null 2>&1 || die "nanocode установлен, но не запускается"
say "Готово: NanoCode установлен в $PREFIX"
say "Запустите: nanocode"