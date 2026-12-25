# NanoCode

**NanoCode 0.3.11** — приложение для терминала Linux и Termux (Android). Оно отвечает на вопросы через бесплатный ИИ, создаёт файлы и целые проекты обычными словами («создай игру змейка»), работает с папкой проекта, подключается к GitHub и устанавливает программы.

- Полноэкранный интерфейс: чат, панель модели и системы, лог выполнения, выбор папки проекта.
- **Создание файлов обычными словами**: ИИ читает и создаёт файлы только внутри выбранной папки. В чате есть `/build`, `/create`, `/edit`, `/tree`, `/read`, `/find`, `/mkdir`, `/mv`, `/rm`, `/run`, `/test`.
- **10 ИИ-ролей и 100 агентов**: OpenRouter `:free`, Groq, Google Gemini, Mistral, Cerebras, GitHub Models, локальный Ollama и Pollinations без ключа.
- **GitHub**: токен, репозитории, ветки, коммиты, чтение и отправка файлов одним коммитом, pull request, создание репозитория (`/gh` в TUI и `nanocode github`).
- **Пакеты**: `nanocode pkg` и `/pkg` — `pacman` в Arch (17 способов, AUR), `pkg` в Termux, `apt`/`dnf`/`zypper`/`apk`/`emerge`, а также `pip` и `npm`.
- **Каждая функция — своя команда**: `ask`, `chat`, `install`, `build`, `create`, `edit`, `files`, `read`, `write`, `find`, `mv`, `rm`, `run`, `search`, `pkg`, `github`, `key`, `agents`, `providers`, `setup`, `doctor`, `tui`, `repl`.
- **Бесплатно**: без ключа работает анонимная модель Pollinations; дополнительные ИИ подключаются бесплатными ключами.

Пакет называется **`nanocode`**, команда — **`nanocode`**.

---

## Установка

Исходники и релизы: <https://github.com/jarpl-o-pvl/nanocode-0.3.7>.

### Любой Linux: одна команда

Нужен только Python 3.10+. ZIP и другие файлы не нужны: команда скачивает исходники с GitHub (через `curl`, `wget` или встроенный Python) и ставит NanoCode в `~/.local` без root.

```bash
curl -fsSL https://raw.githubusercontent.com/jarpl-o-pvl/nanocode-0.3.7/main/install.sh | sh
```

Затем откройте новый терминал (или выполните `export PATH="$HOME/.local/bin:$PATH"`) и запустите:

```bash
nanocode
```

Удалить: `rm -rf ~/.local/lib/nanocode ~/.local/bin/nanocode`.

### Termux (Android)

```bash
pkg install python curl
curl -fsSL https://raw.githubusercontent.com/jarpl-o-pvl/nanocode-0.3.7/main/install.sh | sh
nanocode
```

На Termux скрипт сам ставит NanoCode в `$PREFIX` (`/data/data/com.termux/files/usr`), который уже в PATH. Пакеты ставятся через `pkg install` (`nanocode pkg <имя>` или `/pkg`), Python-пакеты — `nanocode pkg --pip <имя>`, Node.js-пакеты — `nanocode pkg --npm <имя>`. Для Node.js: `pkg install nodejs`. Если `curl` не установлен, `install.sh` скачает архив через Python.

Скрипт `install.sh` лежит в корне репозитория. Его можно скачать и запустить вручную, а также задать каталог установки: `NANOCODE_PREFIX=/opt/nanocode sh install.sh`.

### Arch Linux: pacman и paru

Пакет **не опубликован** в официальных репозиториях Arch или AUR: для публикации нужен аккаунт AUR. Файлы `aur/PKGBUILD` и `aur/.SRCINFO` уже подготовлены под GitHub-репозиторий `jarpl-o-pvl/nanocode` и релиз `v0.2.0`. Пошаговая инструкция публикации: [packaging/AUR.md](packaging/AUR.md). После заливки в AUR на любом Arch заработает `paru -S nanocode` (или `yay -S nanocode`).

Пока пакета нет в AUR, в каталоге проекта есть готовый локальный репозиторий и установочный скрипт. После него работают обычные команды `sudo pacman -S nanocode` и `paru -S nanocode`.

В каталоге проекта:

```bash
./scripts/install-arch.sh          # добавит репозиторий и установит nanocode
sudo pacman -S nanocode            # теперь эта команда работает
paru -S nanocode                   # и эта тоже, если paru установлен
nanocode
```

Установить сразу через paru:

```bash
./scripts/install-arch.sh --paru
```

Что делает `install-arch.sh`:

1. Копирует локальный репозиторий в `/opt/nanocode/repo`.
2. Добавляет в `/etc/pacman.conf` секцию:
   ```ini
   [nanocode]
   SigLevel = Optional TrustAll
   Server = file:///opt/nanocode/repo
   ```
   Репозиторий локальный и **неподписанный**, поэтому для него разрешена установка без подписи. Остальные репозитории не затрагиваются.
3. Выполняет `sudo pacman -Sy` и устанавливает `nanocode` через `sudo pacman -S nanocode` (или через `paru -S nanocode`/`yay -S nanocode` с флагом `--paru`/`--yay`).

Скрипт запускается **не от root**: он сам вызывает `sudo`. Нужны `pacman` и `sudo`. Для `--paru` нужен установленный `paru`.

> Для `paru -S nanocode` без локального репозитория пакет должен быть опубликован в AUR. Сейчас он там не опубликован; локальный репозиторий решает это без аккаунта AUR.

Если нужно пересобрать пакет из исходников (нужен `python3` и `zstd`):

```bash
./scripts/install-arch.sh --rebuild
# или только сборка:
python3 scripts/build_package.py
```

Ручная сборка через штатные инструменты Arch (нужен `base-devel`):

```bash
cd packaging
makepkg -si
```

Удаление:

```bash
sudo pacman -Rns nanocode
# затем удалите секцию [nanocode] из /etc/pacman.conf и каталог /opt/nanocode
```

> На Arch Linux доступны все 17 способов. На Termux и других дистрибутивах (Debian/Ubuntu, Fedora, openSUSE, Alpine, Gentoo) `nanocode install` и `nanocode pkg` ставят пакеты через менеджер системы (`pkg`, `apt`, `dnf`, `zypper`, `apk`, `emerge`).

---

## Быстрый старт

```bash
nanocode                            # полноэкранный интерфейс: чат + панель модели
nanocode -w ~/projects/game         # открыть сразу папку проекта
```

При первом запуске (или по запросу) выбирается папка проекта. После выбора у ИИ есть доступ только к этой папке: он читает, создаёт, изменяет и удаляет файлы внутри неё, но не выходит наружу.

Примеры запросов в чате:

```text
создай игру змейка на HTML                → ИИ создаст index.html и напишет, как запустить
создай сайт-портфолио                       → ИИ создаст файлы сайта в папке проекта
добавь в игру счёт очков                    → ИИ прочитает файл через READ и вернёт новый файл
/build создай телеграм-бота на Python       → то же явно
/create app.py скрипт для резервных копий  → один файл
/edit app.py добавь обработку ошибок        → изменить существующий файл
/tree                                       → все файлы папки
/pkg firefox                                → скачать и установить пакет
/pkg pip requests                           → пакет Python
/gh token                                   → подключить GitHub
```

Команды чата: `/help`, `/new`, `/chats`, `/rename`, `/del`, `/clear`, `/model`, `/settings`, `/status`, `/search`, `/build`, `/create`, `/edit`, `/ls`, `/tree`, `/read`, `/find`, `/mkdir`, `/mv`, `/rm`, `/run`, `/test`, `/pkg`, `/gh`, `/copy`, `/exit`. Кнопка STOP, F5 или Ctrl+C останавливают ответ ИИ.

### Каждая функция — своя команда

```bash
# ИИ и создание файлов
nanocode ask "Чем pacman отличается от apt?"
nanocode chat                              # диалог в одну строку
nanocode build "создай игру змейка"        # ИИ создаст файлы в рабочей папке
nanocode create app.py "скрипт для заметок"
nanocode edit app.py "добавь тёмную тему"

# Файлы рабочей папки (по умолчанию текущая; -w DIR — другая)
nanocode files --tree                      # список файлов
nanocode read app.py                       # прочитать файл
nanocode write notes.txt "текст"           # записать файл (или текст из stdin)
nanocode find "def main"                   # поиск по файлам
nanocode mv old.txt new.txt                # переименовать
nanocode rm old.txt                        # удалить
nanocode run python3 app.py                # выполнить команду в папке

# Интернет, пакеты, ИИ
nanocode search "linux kernel"             # поиск в интернете
nanocode pkg firefox                       # пакет системы (pacman/pkg/apt/dnf/…)
nanocode pkg --pip requests                # пакет Python
nanocode pkg --npm typescript              # пакет Node.js
nanocode key groq                          # ключ Groq (gemini, mistral, cerebras, github, openrouter, pollinations)
nanocode providers                         # какие ИИ доступны
nanocode setup                             # бесплатный ключ OpenRouter

# GitHub
nanocode github whoami
nanocode github repos
nanocode github commits owner/repo
nanocode -w ~/game github push owner/repo -m "Первая версия игры"
nanocode github pr owner/repo "Заголовок" feature-branch

# Установка программ
nanocode install "Скачай мне Майнкрафт"
nanocode install --dry-run "поставь блендер"
nanocode install --choice 1 --yes "Скачай мне Майнкрафт"
nanocode install --verbose "поставь телегу пж"  # журнал всех 100 агентов

# Служебные
nanocode agents        # 10 ИИ и 100 агентов
nanocode doctor        # окружение, менеджеры пакетов, доступные ИИ
nanocode tui [DIR]     # полноэкранный интерфейс
nanocode repl          # старый однострочный интерфейс (--classic)
nanocode --version     # nanocode 0.3.11
```

### Что будет при запросе «Скачай мне Майнкрафт»

1. Локальный разбор распознаёт сленг: «майнкрафт» → `minecraft`.
2. 50 поисковиков ищут пакеты в официальных репозиториях Arch и AUR.
3. 30 аналитиков оценивают варианты. ИИ-аналитики получают список кандидатов и возвращают выбор в JSON; программа проверяет, что выбор есть в списке.
4. Выводится список. По умолчанию рекомендуется **Prism Launcher** (`prismlauncher`, официальный репозиторий `extra`, открытый код, вход через аккаунт Microsoft, моды). Также показываются Modrinth App, официальный лаунчер из AUR и другие варианты.
5. Вы выбираете номер (Enter = рекомендуемый вариант), затем подтверждаете установку.
6. Агенты-проверяющие проверяют окружение и выбирают первый доступный способ из 17. Только один выбранный исполнитель запускает установку. Обычно это:
   ```bash
   sudo pacman -S --needed --noconfirm prismlauncher
   ```
   Если `sudo` нет, будет `doas` или `pkexec`. Если `pacman` не сработал, NanoCode сам попробует `yay`, `paru`, другой AUR-помощник или скачает пакет через `curl` и поставит его через `pacman -U`. Для AUR-пакета это `yay`/`paru`/`pikaur`, сборка через `git clone` + `makepkg` или снимок AUR через `curl` + `makepkg`. AUR-помощник и `makepkg` нельзя запускать от root, поэтому `sudo` к ним не добавляется.

Minecraft — платная игра, нужен аккаунт Microsoft. NanoCode устанавливает лаунчер, а не саму игру.

---

## Способы установки

В NanoCode 17 способов установки: 11 для официальных репозиториев Arch и 11 для AUR (5 AUR-помощников подходят для обоих источников). Перед установкой показывается выбранный способ и точная команда. Если инструмент не найден или прав не хватает, способ пропускается; если команда завершилась ошибкой, NanoCode автоматически пробует следующий доступный способ и пишет в мини-лог, какой способ сработал.

| № | Способ | Источник | Что нужно |
|---:|---|---|---|
| 1 | `pacman` от root | официальный | root, `pacman` |
| 2 | `sudo pacman -S` | официальный | `pacman`, `sudo`, обычный пользователь |
| 3 | `doas pacman -S` | официальный | `pacman`, `doas`, обычный пользователь |
| 4 | `pkexec pacman -S` | официальный | `pacman`, `pkexec`, обычный пользователь |
| 5 | `yay -S` | официальный, AUR | `yay`, обычный пользователь |
| 6 | `paru -S` | официальный, AUR | `paru`, обычный пользователь |
| 7 | `pikaur -S` | официальный, AUR | `pikaur`, обычный пользователь |
| 8 | `trizen -S` | официальный, AUR | `trizen`, обычный пользователь |
| 9 | `pacaur -S` | официальный, AUR | `pacaur`, обычный пользователь |
| 10 | `curl` + `pacman -U` | официальный | `curl` или `wget`, `pacman`, root/`sudo`/`doas`/`pkexec` |
| 11 | `curl` + распаковка в `~/.local` без root | официальный | `curl` или `wget`, `bsdtar` (пакет `libarchive`) |
| 12 | `git clone` AUR + `makepkg -si` | AUR | `git`, `makepkg` (`base-devel`), `sudo`, обычный пользователь |
| 13 | снимок AUR через `curl` + `makepkg -si` | AUR | `curl` или `wget`, `makepkg`, `sudo`, обычный пользователь |
| 14 | `git clone` AUR + `makepkg -d` + `pacman -U` | AUR | `git`, `makepkg`, `pacman`, root/`sudo`/`doas`/`pkexec`, обычный пользователь |
| 15 | снимок AUR через `curl` + `makepkg -d` + `pacman -U` | AUR | `curl` или `wget`, `makepkg`, `pacman`, root/`sudo`/`doas`/`pkexec`, обычный пользователь |
| 16 | `git clone` AUR + `makepkg -d` + распаковка в `~/.local` | AUR | `git`, `makepkg`, `bsdtar`, обычный пользователь |
| 17 | снимок AUR через `curl` + `makepkg -d` + распаковка в `~/.local` | AUR | `curl` или `wget`, `makepkg`, `bsdtar`, обычный пользователь |

Как это работает:

- Способы 1–9 и 12–17 ставят пакет штатно, через пакетный менеджер. После них NanoCode проверяет установку командой `pacman -Q`.
- Способы 10 и 11 скачивают пакет только с официального зеркала Arch `https://geo.mirror.pkgbuild.com`. Имя файла собирается из проверенных имени пакета, репозитория, архитектуры и версии из Arch API.
- Способы 12–17 берут AUR-пакет только с `https://aur.archlinux.org` (git или снимок `.tar.gz`). Архив распаковывается встроенной проверкой путей: только обычные файлы и папки, без выхода за каталог сборки.
- Способы 11, 16 и 17 не требуют root: пакет распаковывается в `~/.local` (или в `$NANOCODE_LOCAL_PREFIX`). Это запасной вариант. Для таких пакетов не выполняются post-install скрипты и не ставятся зависимости; `pacman -Q` их не видит. Если есть `pacman` и права, NanoCode сначала использует штатные способы.
- Если `makepkg -d` не может собрать пакет без зависимостей, способ завершается ошибкой, и NanoCode переходит к следующему.
- Все команды запускаются списком аргументов, без shell. ИИ по-прежнему не пишет команды: он выбирает только пакет из списка Arch API/AUR. Список способов и шаблоны зашиты в `nanocode/installer.py`.

Посмотреть, какие способы доступны на этом компьютере: `nanocode doctor`.

---

## Бесплатные ИИ

NanoCode использует только бесплатные источники. Платные модели OpenRouter отфильтровываются: принимаются только ID с суффиксом `:free`, у которых цена запроса и ответа равна нулю.

### 1. Без настройки: Pollinations, одна анонимная модель

Сразу после установки работает `openai-fast` через `https://text.pollinations.ai/openai`. Ключ и регистрация не нужны.

Ограничения бесплатного тарифа Pollinations: промпт — не больше 16 000 символов (около 4 000 токенов) вместе со всей историей чата, ответ — не больше 1 500 токенов, один ответ примерно раз в 45 секунд с одного IP, до 100 ответов в день. NanoCode сам укладывает запрос в лимит: сокращает список файлов, убирает старые сообщения и укорачивает слишком длинные, а при ответе HTTP 413 повторяет запрос с коротким промптом. Поэтому длинный чат и большая папка больше не дают ошибку на каждый вопрос. Если лимит по времени исчерпан, выводится сообщение с временем ожидания.

Если Pollinations Classic закрыт в вашем регионе (HTTP 502) или дневной лимит исчерпан (HTTP 402), NanoCode сам переключается на резервные бесплатные ИИ без ключа: Kilo Gateway и AI Horde. Об этом появляется строка в статусе. Если все резервные источники недоступны, можно получить бесплатный ключ Pollinations на <https://enter.pollinations.ai/keys> и выполнить `nanocode key pollinations` — тогда запросы идут через `https://gen.pollinations.ai`.

### 2. Пять разных бесплатных моделей: OpenRouter

```bash
nanocode setup
```

1. Откройте <https://openrouter.ai/settings/keys> и создайте ключ. Карта и пополнение не нужны.
2. Вставьте ключ в `nanocode setup`.

NanoCode проверит ключ, возьмёт только бесплатные модели с нулевой ценой и назначит до пяти разных моделей пяти ролям ИИ. Ключ хранится в `~/.config/nanocode/config.json` с правами `600`. Можно не сохранять его в файл, а задать переменную окружения `OPENROUTER_API_KEY`.

Актуальный бесплатный тариф OpenRouter (на декабрь 2026): 20 запросов в минуту и 50 запросов в день для моделей `:free` без покупки кредитов. Список бесплатных моделей и лимиты меняет провайдер; NanoCode запрашивает список при каждом запуске. Одна установка тратит 5 запросов (или 6, если понадобился перевод неизвестного сленга).

### 3. Локальные модели: Ollama (необязательно)

Если на компьютере запущен Ollama (`http://127.0.0.1:11434`) и в нём есть модели, NanoCode автоматически добавит до трёх локальных моделей. Это полностью бесплатно и работает без интернета для самих ответов ИИ:

```bash
sudo pacman -S ollama
sudo systemctl enable --now ollama
ollama pull qwen2.5:7b
```

### 4. Ещё 5 ИИ: Groq, Gemini, Mistral, Cerebras, GitHub Models

Каждый подключается своим бесплатным ключом и работает через OpenAI-совместимый API. Ключ сохраняется в `~/.config/nanocode/config.json` с правами `600`:

```bash
nanocode key groq        # https://console.groq.com/keys
nanocode key gemini      # https://aistudio.google.com/apikey
nanocode key mistral     # https://console.mistral.ai/api-keys
nanocode key cerebras    # https://cloud.cerebras.ai
nanocode key github      # https://github.com/settings/tokens (права repo)
```

Один токен GitHub включает и GitHub-команды, и бесплатную модель GitHub Models. В пул входят модели всех подключённых провайдеров: они распределяются по кругу, чтобы каждый дал свои роли. Выбрать конкретную модель можно в `/model` (например `groq:llama-3.3-70b-versatile`).

### Честно о «10 ИИ»

В NanoCode десять ИИ-ролей: Планировщик, Исследователь, Аудитор, Установщик, Проверяющий, Кодер, Тестировщик, Ревьюер, Git-мастер, Документатор. Если доступно 10 разных моделей, каждая роль получает свою. Если моделей меньше (например, без ключа доступна одна анонимная модель), роли используют резервную модель, но её голос **не дублируется**: в выводе видно фактическое число уникальных моделей и причины, по которым часть ролей не голосовала. `nanocode providers` показывает текущее распределение.

---

## Создание файлов обычными словами

В полноэкранном чате достаточно написать обычными словами: «создай игру змейка», «сделай сайт-визитку», «напиши скрипт для сортировки файлов». ИИ отвечает блоками:

```text
=== FILE: index.html ===
<полное содержимое файла>
=== END FILE ===
=== DELETE: old.txt ===
=== READ: app.py ===
```

NanoCode сам применяет блоки к выбранной папке, показывает список созданных файлов и при необходимости отправляет ИИ содержимое запрошенных файлов для правки. Если ИИ вернул один обычный блок кода ``` без разметки, файл всё равно сохраняется: имя берётся из запроса или выбирается `index.html`/`main.py`. Записать можно только внутрь папки проекта: пути с `..` и абсолютные пути вне папки отклоняются.

- `/build <запрос>` — явно попросить ИИ создать или изменить проект.
- `/create <файл> <описание>` — создать один файл.
- `/edit <файл> <инструкция>` — изменить файл целиком.
- `/tree`, `/ls`, `/read`, `/find`, `/mkdir`, `/mv`, `/rm` — ручные операции с файлами папки без ИИ.
- Проверить результат: `/run <команда>` или `/test`. Команды с `sudo` и опасные команды требуют подтверждения.

---

## GitHub

Подключение: `nanocode key github` (или `/gh token` в TUI, или `/settings → GitHub токен`). Токен с правами `repo` хранится в конфиге с правами `600`; переменные окружения `GITHUB_TOKEN`/`GH_TOKEN` тоже подходят.

| Действие | TUI | Терминал |
|---|---|---|
| Проверить аккаунт | `/gh status` | `nanocode github whoami` |
| Репозитории | `/gh repos` | `nanocode github repos` |
| Ветки | `/gh branches <репо>` | `nanocode github branches <репо>` |
| Коммиты | `/gh commits <репо> [ветка]` | `nanocode github commits <репо> -b main` |
| Прочитать файл | `/gh get <репо> <файл>` | `nanocode github get <репо> <файл>` |
| Закоммитить файлы папки | `/gh push <репо> <сообщение>` | `nanocode -w DIR github push <репо> -m "сообщение"` |
| Создать ветку | `/gh branch <репо> <имя> [от]` | `nanocode github branch <репо> <имя> --from main` |
| Pull request | `/gh pr <репо> <заголовок> <ветка>` | `nanocode github pr <репо> "Заголовок" <ветка>` |
| Создать репозиторий | `/gh create-repo <имя> [private]` | `nanocode github create-repo <имя> --private` |
| Удалить файл | — | `nanocode github delete <репо> <файл> -m "сообщение"` |

Отправка файлов создаёт **один коммит** через Git Data API (blob → tree → commit → обновление ветки). В коммит попадают текстовые файлы папки до 500 КБ каждый; `.git`, `__pycache__`, `node_modules`, `.venv` и двоичные файлы пропускаются. Сначала показываются подтверждение и список файлов.

---

## 100 агентов

Каждый запуск установки создаёт 100 агентов: по 10 на каждую из десяти ИИ-ролей.

| Группа | Сколько | Что делает |
|---|---:|---|
| Поисковики | 50 (10 × 5) | Ищут пакеты по разным запросам в официальных репозиториях Arch (30 агентов) и AUR (20 агентов). Одинаковые запросы к API кэшируются. |
| Аналитики | 10 | ИИ-аналитики: получают список кандидатов и возвращают `choice`, `source`, `confidence`, `reason`, `warnings`. Голос каждой уникальной модели учитывается один раз. |
| Оценщики | 10 | Детерминированно считают рейтинг: официальный репозиторий, совпадение имени, голоса AUR, устаревшие пакеты, темы и дополнения. |
| Аудиторы | 10 | Проверяют имя пакета, HTTPS-ссылку на `archlinux.org`/`aur.archlinux.org`, репозиторий и блокируют устаревшие AUR-пакеты. |
| Проверяющие | 10 | Выбирают для каждого из вариантов первый доступный способ из 17: `pacman` через root/`sudo`/`doas`/`pkexec`, AUR-помощник, сборка через `makepkg` или `curl`. |
| Исполнители | 10 | Закреплены за вариантами 1–5 (остальные получают «пропущено»). Запускает установку только исполнитель выбранного варианта; при ошибке он автоматически пробует запасные способы. |

Роли ИИ-5…ИИ-10 (Кодер, Тестировщик, Ревьюер, Git-мастер, Документатор) также участвуют в анализе установки и в пуле моделей для чата и создания файлов.

Посмотреть структуру: `nanocode agents`. Журнал конкретных 100 агентов с итогами: `nanocode install --verbose "..."`. В конце каждого запуска выводится сводка: сколько агентов отработало, ошибок и пропусков.

---

## Безопасность и ограничения

- ИИ **не генерирует команды терминала**. Он выбирает только имя пакета из списка, полученного от Arch API или AUR API. Неверный выбор отбрасывается.
- Имена пакетов проверяются регулярным выражением. Команда запускается списком аргументов, без shell. Метасимволы в поисковых запросах отклоняются.
- Поиск идёт только по HTTPS к `archlinux.org` и `aur.archlinux.org` (адреса можно переопределить переменными только для тестов).
- Устаревшие AUR-пакеты и ссылки не на доверенный домен блокируются.
- Перед установкой показывается точная команда. Нужно выбрать вариант и подтвердить установку. Флаги `--choice`/`--yes` предназначены для осознанной автоматизации.
- `sudo`, `doas` или `pkexec` используются только для `pacman` и `pacman -U`. AUR-помощник и `makepkg` запускаются от обычного пользователя; они сами вызывают `sudo` при необходимости.
- AUR — пользовательские PKGBUILD. Помощник покажет их перед сборкой; проверяйте файлы. NanoCode не скачивает программы по произвольным ссылкам из интернета: только официальное зеркало `geo.mirror.pkgbuild.com` (пакет из Arch API) и `aur.archlinux.org` (git или снимок).
- Автоустановка использует до 17 способов. Если нет `pacman`, могут сработать только `curl` + `bsdtar` с распаковкой в `~/.local`. Если для AUR нет помощника, нужны `git`/`curl`, `makepkg` и `bsdtar` или права на `pacman -U`.
- Распаковка в `~/.local` не выполняет скрипты установки и не ставит зависимости. Используйте её только как запасной вариант.
- Бесплатные модели и лимиты могут меняться. Если модель недоступна, используется резервная; если недоступны все, выводится ошибка.
- Локальный репозиторий `[nanocode]` не подписан. Исходники открыты, пакет можно пересобрать командой `python3 scripts/build_package.py` или через `makepkg`.
- `paru -S nanocode` работает через тот же локальный репозиторий `[nanocode]`, пока пакет не опубликован в AUR.

---

## Настройки

Файл конфигурации: `~/.config/nanocode/config.json` (или `$XDG_CONFIG_HOME/nanocode/config.json`).

| Переменная | Назначение |
|---|---|
| `OPENROUTER_API_KEY` | Бесплатный ключ OpenRouter; переопределяет ключ из файла. |
| `GROQ_API_KEY` | Ключ Groq (бесплатный тариф). |
| `GEMINI_API_KEY` | Ключ Google Gemini (бесплатный тариф). |
| `MISTRAL_API_KEY` | Ключ Mistral (бесплатный тариф). |
| `CEREBRAS_API_KEY` | Ключ Cerebras (бесплатный тариф). |
| `GITHUB_TOKEN`, `GH_TOKEN` | Токен GitHub: команды `/gh` и модель GitHub Models. |
| `NANOCODE_GROQ_BASE` и др. | Базовые URL Groq, Gemini, Mistral, Cerebras, GitHub Models (для тестов). |
| `NANOCODE_GITHUB_API` | Адрес GitHub API (по умолчанию `https://api.github.com`). |
| `NANOCODE_OPENROUTER_BASE` | Базовый URL OpenRouter API. |
| `NANOCODE_POLLINATIONS_BASE` | Базовый URL Pollinations. |
| `NANOCODE_POLLINATIONS_ENABLED` | `0`/`false` — отключить резервную анонимную модель. |
| `NANOCODE_OLLAMA_BASE` | Адрес Ollama, по умолчанию `http://127.0.0.1:11434`. |
| `NANOCODE_REQUEST_TIMEOUT` | Таймаут запроса к ИИ в секундах. |
| `NANOCODE_SEARCH_TIMEOUT` | Таймаут поиска пакетов в секундах. |
| `NANOCODE_ARCH_API`, `NANOCODE_AUR_RPC` | Адреса API поиска (для тестовых серверов). |
| `NANOCODE_CACHE_DIR` | Каталог загрузок и сборки (по умолчанию `~/.cache/nanocode`). |
| `NANOCODE_LOCAL_PREFIX` | Каталог распаковки без root (по умолчанию `~/.local`). |

---

## Разработка и проверка

Требуется Python 3.10+. Внешних Python-зависимостей нет: только стандартная библиотека.

```bash
python3 -m compileall -q nanocode
python3 -m unittest discover -s tests -t . -v
python3 -m nanocode --help
python3 -m nanocode agents
python3 -m nanocode ask "Привет"
python3 -m nanocode install --dry-run "Скачай мне Майнкрафт"
```

Сборка пакета и локального репозитория (нужен `zstd`):

```bash
python3 scripts/build_package.py
```

Скрипт создаёт:

- `packaging/nanocode-0.2.0.tar.gz`, `packaging/PKGBUILD`, `packaging/.SRCINFO` (PKGBUILD содержит публичный URL GitHub Release; логин задаётся `--github-user` или `NANOCODE_GITHUB_USER`);
- `repo/nanocode-0.2.0-1-any.pkg.tar.zst`;
- `repo/nanocode.db.tar.gz` и `repo/nanocode.files.tar.gz` (плюс короткие симлинки для pacman).

Структура проекта:

```text
nanocode/            исходный код (Python, только stdlib)
  cli.py             точки входа и отдельные команды
  repl.py            единая строка ввода в стиле Claude Code
  tui.py             полноэкранный интерфейс (curses) и слэш-команды
  builder.py         создание и правка файлов ИИ-агентом (блоки FILE/READ/DELETE)
  github.py          клиент GitHub REST API: файлы, коммиты, ветки, PR
  workflow.py        оркестратор 100 агентов и 10 ИИ
  agents.py          описание 10 ИИ и 100 агентов
  distros.py         определение системы и менеджера пакетов (Arch, Termux, Debian, …)
  ai.py              OpenRouter :free, Groq, Gemini, Mistral, Cerebras, GitHub Models, Ollama, Pollinations
  slang.py           распознавание сленга
  package_search.py  Arch API и AUR RPC
  ranking.py         рейтинг и аудит безопасности
  installer.py       17 способов установки и автоперебор запасных
  config.py, ui.py, catalog.py, utils.py
packaging/           PKGBUILD, .SRCINFO, исходный тарболл, launcher, AUR.md
repo/                готовый локальный репозиторий pacman
aur/                 готовые PKGBUILD и .SRCINFO для заливки в AUR
scripts/             install-arch.sh, build_package.py, prepare_aur.py
tests/               модульные тесты (unittest, без сети)
```

---

## Лицензия

MIT. См. [LICENSE](LICENSE).
