"""ASCII splash screen with animation, shown when NanoCode starts."""

from __future__ import annotations

import sys
import time

from .ui import Console

LOGO = (
    r"  _   _    _    _   _  ___   ____  _____  ____  ",
    r" | \ | |  / \  | \ | |/ _ \ |  _ \| ____||  _ \ ",
    r" |  \| | / _ \ |  \| | | | || | | |  _|  | | | |",
    r" | |\  |/ ___ \| |\  | |_| || |_| | |___ | |_| |",
    r" |_| \_/_/   \_\_| \_|\___/ |____/|_____||____/ ",
)

AI_NAMES = ("Planner", "Researcher", "Auditor", "Installer", "Validator")

PARTICLES = ("·", "•", "◦", "∘", " ")


def _tty(console: Console) -> bool:
    try:
        return bool(getattr(console.out, "isatty", lambda: False)())
    except Exception:
        return False


def show_splash(console: Console, version: str = "") -> None:
    """Print the animated NanoCode splash screen."""
    tty = _tty(console)
    animate = bool(console.color and tty and getattr(console, "animation", True))

    if not animate:
        for line in LOGO:
            console.line(line)
        console.line()
        console.line("             N A N O C O D E", "bold")
        if version:
            console.line(f"  NanoCode {version}")
        console.line("  terminal AI · 5 roles · 50 agents · free models")
        # activation summary (static)
        console.line()
        console.line("◆ INITIALIZING AI SYSTEM", "bold")
        for idx, name in enumerate(AI_NAMES, 1):
            console.line(f"  ✓ AI-{idx} {name:<12} ONLINE", "green")
        console.line("  50 AGENTS DETECTED")
        console.line("  SYSTEM READY")
        return

    # 1. dark screen
    console.raw("\033[2J\033[H")
    time.sleep(0.05)

    # 2. logo drawn symbol by symbol
    for index, line in enumerate(LOGO):
        code = ("35", "36", "33", "32", "34", "35")[index % 6]
        for ch in line:
            console.raw(console._c(ch, code))
            # speed up: flush in chunks
        console.raw("\n")
        time.sleep(0.04)
    time.sleep(0.1)

    # 3. decorative particles
    for _ in range(3):
        row = "   " + " ".join(PARTICLES[i % len(PARTICLES)] for i in range(18))
        console.raw(console._c(row, "2") + "\n")
        time.sleep(0.03)

    # 4. scanning line
    width = 60
    for i in range(width):
        bar = "─" * i + "◆" + " " * (width - i - 1)
        console.raw("\r\033[K" + console._c(bar, "36"))
        time.sleep(0.012)
    console.raw("\n")
    time.sleep(0.05)

    # 5. name
    console.raw("\n")
    for ch in "             N A N O C O D E":
        console.raw(console._c(ch, "1;33"))
        time.sleep(0.01)
    console.raw("\n\n")
    time.sleep(0.1)

    # 6. version
    if version:
        console.raw(console._c(f"  NanoCode {version}", "1") + "\n")
        console.raw(console._c("  terminal AI · 5 roles · 50 agents · free models", "2") + "\n")
        time.sleep(0.1)

    # 7-9. init + 5 AI + 50 agents
    console.raw("\n" + console._c("◆ INITIALIZING AI SYSTEM", "1") + "\n")
    time.sleep(0.1)
    for idx, name in enumerate(AI_NAMES, 1):
        console.raw(f"  \033[32m✓\033[0m AI-{idx} {name:<12} ONLINE\n")
        time.sleep(0.06)
    # agent scan
    for i in range(0, 51, 5):
        console.raw("\r\033[K" + console._c(f"  Scanning agents... {i}/50", "36"))
        time.sleep(0.02)
    console.raw("\r\033[K" + console._c("  50 AGENTS DETECTED", "32") + "\n")
    time.sleep(0.1)
    console.raw(console._c("  SYSTEM READY", "1;32") + "\n")
    time.sleep(0.15)
    # restore cursor visibility
    console.raw("\033[?25h")
