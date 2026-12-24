#!/bin/sh
# NanoCode installer for Linux.
# Installs into ~/.local (no root, no zip, no extra files needed).
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/jarpl-o-pvl/nanocode-0.3.7/main/install.sh | sh
#
# Options (environment variables):
#   NANOCODE_PREFIX   install prefix (default: ~/.local)
#   NANOCODE_VERSION  version tag to download (default: 0.3.7)
#   NANOCODE_TARBALL_URL  full URL of the source archive
set -eu

REPO="${NANOCODE_REPO:-jarpl-o-pvl/nanocode-0.3.7}"
VERSION="${NANOCODE_VERSION:-0.3.7}"
PREFIX="${NANOCODE_PREFIX:-$HOME/.local}"
LIB_DIR="$PREFIX/lib/nanocode"
BIN_DIR="$PREFIX/bin"
URL="${NANOCODE_TARBALL_URL:-https://github.com/$REPO/archive/refs/heads/main.tar.gz}"

say() { printf '%s\n' "$*"; }
die() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }

# 1. Check Python 3.10+.
PY=""
for cand in python3 python3.13 python3.12 python3.11 python3.10; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$(command -v "$cand")"
      break
    fi
  fi
done
if [ -z "$PY" ]; then
  die "нужен Python 3.10 или новее. Arch: sudo pacman -S python. Debian/Ubuntu: sudo apt install python3."
fi

command -v tar >/dev/null 2>&1 || die "нужна программа tar."

# 2. Download the source archive.
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT HUP INT TERM
ARCHIVE="$TMP/nanocode.tar.gz"

say "Скачиваю NanoCode $VERSION …"
if command -v curl >/dev/null 2>&1; then
  curl -fsSL --retry 3 -o "$ARCHIVE" "$URL" || die "не удалось скачать $URL"
elif command -v wget >/dev/null 2>&1; then
  wget -q -O "$ARCHIVE" "$URL" || die "не удалось скачать $URL"
else
  die "нужен curl или wget."
fi

tar -xzf "$ARCHIVE" -C "$TMP" || die "не удалось распаковать архив."
SRC="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -n 1)"
[ -n "$SRC" ] && [ -d "$SRC/nanocode" ] || die "в архиве нет каталога nanocode."

# 3. Install files into ~/.local.
say "Устанавливаю в $LIB_DIR …"
rm -rf "$LIB_DIR"
mkdir -p "$LIB_DIR" "$BIN_DIR"
cp -R "$SRC/nanocode" "$LIB_DIR/nanocode"
find "$LIB_DIR" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
[ -f "$SRC/README.md" ] && cp "$SRC/README.md" "$LIB_DIR/README.md"
[ -f "$SRC/LICENSE" ] && cp "$SRC/LICENSE" "$LIB_DIR/LICENSE"

cat > "$LIB_DIR/nanocode-entry.py" <<'PYEOF'
#!/usr/bin/env python3
"""Entry point for the user-local NanoCode install."""
import os
import sys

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
chmod 644 "$LIB_DIR/nanocode-entry.py"

# 4. Make sure ~/.local/bin is in PATH for bash, zsh and sh.
add_path_line() {
  rc="$1"
  [ -f "$rc" ] || return 0
  grep -Fq 'NanoCode PATH' "$rc" 2>/dev/null && return 0
  printf '\n# NanoCode PATH\nexport PATH="%s:$PATH"\n' "$BIN_DIR" >> "$rc"
}
added=""
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
      if [ -f "$rc" ]; then
        add_path_line "$rc"
        added="1"
      fi
    done
    ;;
esac

# 5. Check the result.
"$BIN_DIR/nanocode" --version >/dev/null 2>&1 || die "nanocode установлен, но не запускается. Проверьте: $BIN_DIR/nanocode --version"

say ""
say "Готово: NanoCode установлен в $PREFIX"
case ":$PATH:" in
  *":$BIN_DIR:"*)
    say "Запустите в терминале: nanocode"
    ;;
  *)
    if [ -n "$added" ]; then
      say "Откройте новый терминал и запустите: nanocode"
      say "Или сейчас выполните: export PATH=\"$BIN_DIR:\$PATH\""
    else
      say "Добавьте $BIN_DIR в PATH и запустите: nanocode"
      say "Например: export PATH=\"$BIN_DIR:\$PATH\""
    fi
    ;;
esac
say "Удалить NanoCode: rm -rf \"$LIB_DIR\" \"$BIN_DIR/nanocode\""
