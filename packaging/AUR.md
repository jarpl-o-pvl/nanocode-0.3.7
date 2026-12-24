# Публикация NanoCode в AUR

Цель: на любом Arch Linux команда `paru -S nanocode` (или `yay -S nanocode`) сама скачивает исходники, собирает и ставит NanoCode. Для этого нужны две вещи: публичный архив исходников и пакет в AUR.

Имя `nanocode` в AUR свободно (проверено по AUR RPC).

---

## Шаг 1. Исходники (уже готово)

Публичный репозиторий: <https://github.com/jarpl-o-pvl/nanocode>. Релиз `v0.2.0` создан, а `PKGBUILD` уже указывает на автоархив GitHub по тегу:

```text
https://github.com/jarpl-o-pvl/nanocode/archive/refs/tags/v0.2.0.tar.gz
```

Проверьте адрес и sha256:

```bash
python3 scripts/prepare_aur.py --github-user jarpl-o-pvl --github-archive --check
```

Если `--check` пишет `Проверка URL: OK`, значит ссылка рабочая. Скрипт обновляет `packaging/PKGBUILD`, `packaging/.SRCINFO`, `aur/PKGBUILD` и `aur/.SRCINFO`.

Другой хостинг:

```bash
python3 scripts/prepare_aur.py --source-url https://example.com/nanocode-0.2.0.tar.gz --check
```

---

## Шаг 2. Что завести в AUR и как залить пакет

1. Зарегистрируйтесь в AUR: <https://aur.archlinux.org/register>. Подтвердите письмо.
2. Создайте SSH-ключ (если его нет):
   ```bash
   ssh-keygen -t ed25519 -C "aur"
   cat ~/.ssh/id_ed25519.pub
   ```
3. Вставьте открытый ключ в настройках аккаунта AUR: <https://aur.archlinux.org/account> → «SSH Keys». Проверка:
   ```bash
   ssh aur@aur.archlinux.org help
   ```
4. Загрузите пакет:
   ```bash
   git clone ssh://aur@aur.archlinux.org/nanocode.git
   cp aur/PKGBUILD aur/.SRCINFO nanocode/
   cd nanocode
   git add PKGBUILD .SRCINFO
   git commit -m "add nanocode 0.2.0-1"
   git push
   ```

Через несколько минут пакет появится на <https://aur.archlinux.org/packages/nanocode>.

> `.SRCINFO` должен попасть в git обязательно: без него AUR не видит пакет. Если установлен `pkgbuild-org` или `auracle`, можно пересоздать его командой `makepkg --printsrcinfo > .SRCINFO`, но готовый файл уже лежит в `aur/`.

---

## Шаг 3. Проверка на любом Arch

```bash
paru -S nanocode        # или: yay -S nanocode
nanocode
```

`paru`/`yay` скачают архив по ссылке из PKGBUILD, сверят sha256, выполнят `package()` из PKGBUILD и поставят пакет.

- `sudo pacman -S nanocode` **без настройки** так не заработает: обычный pacman не читает AUR. Для этого пакет должен попасть в официальные репозитории Arch (`extra`), а это решает сопровождающий Arch через запрос в AUR.
- Для AUR-пакета `sudo` не нужен: `paru`/`yay` сами спросят пароль для установки.

---

## Если меняется версия

1. Поднимите `__version__` в `nanocode/__init__.py` и `version` в `pyproject.toml`.
2. Выполните `python3 scripts/build_package.py` и закоммитьте изменения в GitHub.
3. Создайте GitHub Release с тегом `v<версия>`: автоархив по тегу создаётся сам.
4. Выполните `python3 scripts/prepare_aur.py --github-user jarpl-o-pvl --github-archive --check`.
5. Скопируйте `aur/PKGBUILD` и `aur/.SRCINFO` в клон AUR-репозитория, сделайте commit и `git push`.
