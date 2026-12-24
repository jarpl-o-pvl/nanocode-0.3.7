"""Known apps and slang aliases understood by the local intent parser."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KnownApp:
    """A known application and hints for searching trusted package sources."""

    canonical: str
    display: str
    aliases: tuple[str, ...]
    queries: tuple[str, ...]
    hints: tuple[str, ...] = ()
    needs_choice: bool = False
    note: str = ""


KNOWN_APPS: tuple[KnownApp, ...] = (
    KnownApp(
        canonical="minecraft",
        display="Minecraft",
        aliases=(
            "minecraft",
            "майнкрафт лаунчер",
            "лаунчер майнкрафта",
            "лаунчер для майнкрафта",
            "майнкравт",
            "майнекрафт",
            "майн",
            "майнкрафт",
            "mine craft",
            "маенкрафт",
            "майнкрафтик",
        ),
        queries=("prismlauncher", "modrinth-app", "minecraft-launcher", "minecraft"),
        hints=("prismlauncher",),
        needs_choice=True,
        note=(
            "Minecraft — платная игра с аккаунтом Microsoft. "
            "Prism Launcher — рекомендуемый открытый лаунчер."
        ),
    ),
    KnownApp(
        canonical="telegram",
        display="Telegram",
        aliases=("telegram", "телеграм", "телеграмм", "телега", "телегу", "телеге", "тг", "tg"),
        queries=("telegram-desktop", "telegram"),
        hints=("telegram-desktop",),
    ),
    KnownApp(
        canonical="google-chrome",
        display="Google Chrome",
        aliases=("google chrome", "chrome", "хром", "гугл хром", "хромиум", "chromium"),
        queries=("google-chrome", "chromium"),
        hints=("google-chrome",),
        needs_choice=True,
        note=(
            "Google Chrome есть в AUR. Chromium — открытая альтернатива "
            "из официального репозитория Arch."
        ),
    ),
    KnownApp(
        canonical="firefox",
        display="Firefox",
        aliases=("firefox", "фаерфокс", "файрфокс", "лиса", "лису", "лисичку", "лисичка", "мозила", "mozilla"),
        queries=("firefox",),
        hints=("firefox",),
    ),
    KnownApp(
        canonical="browser",
        display="Браузер",
        aliases=("браузер", "browser", "интернет браузер"),
        queries=("firefox", "chromium", "google-chrome", "brave-bin"),
        hints=("firefox",),
        needs_choice=True,
        note="Для обычного использования рекомендую Firefox из официального репозитория.",
    ),
    KnownApp(
        canonical="steam",
        display="Steam",
        aliases=("steam", "стим", "стимчик"),
        queries=("steam",),
        hints=("steam",),
        needs_choice=True,
        note="Steam есть в официальном репозитории Arch (multilib).",
    ),
    KnownApp(
        canonical="discord",
        display="Discord",
        aliases=("discord", "дискорд", "диск", "дис"),
        queries=("discord", "vesktop", "discord-canary"),
        hints=("discord",),
        needs_choice=True,
        note="Официальный Discord есть в официальном репозитории Arch.",
    ),
    KnownApp(
        canonical="spotify",
        display="Spotify",
        aliases=("spotify", "спотифай", "спотик", "спотифаем"),
        queries=("spotify", "spotify-launcher"),
        hints=("spotify", "spotify-launcher"),
    ),
    KnownApp(
        canonical="code",
        display="Visual Studio Code",
        aliases=("vs code", "vscode", "вс код", "визуал студио код", "код", "code"),
        queries=("code", "vscodium"),
        hints=("code",),
        needs_choice=True,
        note="Code — официальная сборка VS Code в репозитории Arch. VSCodium — сборка без телеметрии.",
    ),
    KnownApp(
        canonical="blender",
        display="Blender",
        aliases=("blender", "блендер", "бленд"),
        queries=("blender",),
        hints=("blender",),
    ),
    KnownApp(
        canonical="gimp",
        display="GIMP (замена Photoshop)",
        aliases=("photoshop", "фотошоп", "фошоп", "gimp", "гимп"),
        queries=("gimp", "krita"),
        hints=("gimp",),
        needs_choice=True,
        note="Photoshop не поставляется для Linux. GIMP — бесплатная замена из официального репозитория.",
    ),
    KnownApp(
        canonical="libreoffice-fresh",
        display="LibreOffice",
        aliases=("libreoffice", "либреофис", "либре офис", "офис", "ворд", "word", "эксель", "excel"),
        queries=("libreoffice-fresh", "libreoffice-still", "onlyoffice-bin"),
        hints=("libreoffice-fresh",),
        needs_choice=True,
        note="LibreOffice Fresh — свежая версия; Still — более консервативная.",
    ),
    KnownApp(
        canonical="qbittorrent",
        display="qBittorrent",
        aliases=("qbittorrent", "qbit", "квибит", "торрент", "торрент клиент", "torrent"),
        queries=("qbittorrent",),
        hints=("qbittorrent",),
    ),
    KnownApp(
        canonical="obs-studio",
        display="OBS Studio",
        aliases=("obs studio", "obs", "обс", "обс студия", "стрим", "для стрима"),
        queries=("obs-studio",),
        hints=("obs-studio",),
    ),
    KnownApp(
        canonical="vlc",
        display="VLC",
        aliases=("vlc", "влс", "видик", "видеоплеер", "видео плеер", "плеер"),
        queries=("vlc", "mpv"),
        hints=("vlc",),
    ),
    KnownApp(
        canonical="docker",
        display="Docker",
        aliases=("docker", "докер"),
        queries=("docker", "docker-compose"),
        hints=("docker",),
    ),
)

KNOWN_BY_CANONICAL = {app.canonical: app for app in KNOWN_APPS}

HINT_REASONS = {
    "prismlauncher": "рекомендуемый открытый лаунчер для Minecraft",
    "gimp": "бесплатная замена Photoshop",
    "firefox": "надёжный браузер с открытым кодом",
    "libreoffice-fresh": "свободный офисный пакет, свежая версия",
    "telegram-desktop": "официальный клиент Telegram",
    "google-chrome": "оригинальный браузер Google",
    "code": "официальная сборка Visual Studio Code",
}
