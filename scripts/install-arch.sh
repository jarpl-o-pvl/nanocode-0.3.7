#!/usr/bin/env bash
# NanoCode bootstrap for Arch Linux.
# Adds a local unsigned [nanocode] repository and installs the package.
# After it runs, both commands work:
#   sudo pacman -S nanocode
#   paru -S nanocode
# Use --paru to install through paru right away.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKGVER="0.2.0"
PKGREL="1"
PKG_FILE="nanocode-${PKGVER}-${PKGREL}-any.pkg.tar.zst"
REPO_SRC="$ROOT/repo"
REPO_DST="/opt/nanocode/repo"
PACMAN_CONF="/etc/pacman.conf"
MODE="pacman"
REBUILD=0

say() { printf '%s\n' "$*"; }
die() { printf 'Ошибка: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Использование: ./scripts/install-arch.sh [--paru | --yay] [--rebuild]

  (без флагов)  добавить локальный репозиторий и установить через sudo pacman -S nanocode
  --paru        то же, но установить через paru -S nanocode
  --yay         то же, но установить через yay -S nanocode
  --rebuild     пересобрать пакет из исходников перед установкой
EOF
}

for arg in "$@"; do
  case "$arg" in
    --paru) MODE="paru" ;;
    --yay) MODE="yay" ;;
    --rebuild) REBUILD=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "неизвестный аргумент: $arg (см. --help)" ;;
  esac
done

if [[ "${EUID}" -eq 0 ]]; then
  die "запустите скрипт как обычный пользователь: ./scripts/install-arch.sh (он сам вызовет sudo)."
fi
command -v pacman >/dev/null 2>&1 || die "не найден pacman. Этот установщик работает в Arch Linux и производных с pacman."
command -v sudo >/dev/null 2>&1 || die "не найден sudo. Установите sudo или запустите установку вручную от root."
[[ -f "$PACMAN_CONF" ]] || die "не найден $PACMAN_CONF."

if [[ "$REBUILD" == 1 || ! -f "$REPO_SRC/$PKG_FILE" ]]; then
  command -v python3 >/dev/null 2>&1 || die "для пересборки нужен python3. Установите: sudo pacman -S python"
  say "Собираю пакет и локальный репозиторий…"
  python3 "$ROOT/scripts/build_package.py"
fi

for required in "$REPO_SRC/$PKG_FILE" "$REPO_SRC/nanocode.db.tar.gz" "$REPO_SRC/nanocode.files.tar.gz"; do
  [[ -f "$required" ]] || die "не найден артефакт $required. Запустите: python3 scripts/build_package.py"
done

if [[ "$MODE" != "pacman" ]] && ! command -v "$MODE" >/dev/null 2>&1; then
  die "не найден $MODE. Установите его из AUR, затем повторите: ./scripts/install-arch.sh --$MODE
Например для paru: sudo pacman -S --needed base-devel git && git clone https://aur.archlinux.org/paru.git && (cd paru && makepkg -si)"
fi

say "Копирую локальный репозиторий в $REPO_DST …"
sudo install -d -m 755 "$REPO_DST"
sudo install -m 644 "$REPO_SRC/$PKG_FILE" "$REPO_DST/$PKG_FILE"
sudo rm -f "$REPO_DST"/nanocode.db "$REPO_DST"/nanocode.db.tar.gz "$REPO_DST"/nanocode.files "$REPO_DST"/nanocode.files.tar.gz
sudo cp -a "$REPO_SRC"/nanocode.db "$REPO_SRC"/nanocode.db.tar.gz "$REPO_DST"/
sudo cp -a "$REPO_SRC"/nanocode.files "$REPO_SRC"/nanocode.files.tar.gz "$REPO_DST"/

if grep -q '^\[nanocode\]' "$PACMAN_CONF"; then
  say "Секция [nanocode] уже есть в $PACMAN_CONF."
else
  say "Добавляю секцию [nanocode] в $PACMAN_CONF …"
  printf '\n[nanocode]\nSigLevel = Optional TrustAll\nServer = file://%s\n' "$REPO_DST" | sudo tee -a "$PACMAN_CONF" >/dev/null
fi

say "Обновляю базы pacman и устанавливаю nanocode…"
sudo pacman -Sy --noconfirm
if [[ "$MODE" == "pacman" ]]; then
  sudo pacman -S --needed --noconfirm nanocode
else
  "$MODE" -S --needed --noconfirm nanocode
fi

say ""
say "Готово. Проверьте: nanocode --version"
say "Теперь на этом компьютере работают команды:"
say "  sudo pacman -S nanocode"
say "  paru -S nanocode   (если установлен paru)"
say "Удалить NanoCode: sudo pacman -Rns nanocode"
say "Убрать локальный репозиторий: удалите секцию [nanocode] из $PACMAN_CONF и каталог $REPO_DST."
