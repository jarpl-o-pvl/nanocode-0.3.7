"""Detect Linux distribution and available package manager (stdlib only)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

DISTRO_INFO = {
    "termux": ("Termux", "pkg", "pkg install -y {name}"),
    "arch": ("Arch Linux", "pacman", "pacman -S --needed --noconfirm {name}"),
    "debian": ("Debian/Ubuntu", "apt", "apt install -y {name}"),
    "fedora": ("Fedora", "dnf", "dnf install -y {name}"),
    "opensuse": ("openSUSE", "zypper", "zypper install -y {name}"),
    "alpine": ("Alpine", "apk", "apk add {name}"),
    "gentoo": ("Gentoo", "emerge", "emerge {name}"),
}


def _read_os_release() -> dict[str, str]:
    data: dict[str, str] = {}
    for path in ("/etc/os-release", "/data/data/com.termux/files/usr/etc/os-release"):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if "=" in line:
                        key, value = line.split("=", 1)
                        data[key] = value.strip().strip('"')
        except OSError:
            continue
    return data


def detect_distro() -> tuple[str, str, str]:
    """Return (distro_key, distro_name, preferred_manager)."""
    if os.environ.get("TERMUX_VERSION") or Path("/data/data/com.termux").exists():
        return "termux", DISTRO_INFO["termux"][0], "pkg"
    info = _read_os_release()
    distro_id = (info.get("ID") or "").lower()
    id_like = (info.get("ID_LIKE") or "").lower()
    if "arch" in distro_id or "arch" in id_like:
        return "arch", DISTRO_INFO["arch"][0], "pacman"
    if "debian" in distro_id or "ubuntu" in distro_id or "debian" in id_like:
        return "debian", DISTRO_INFO["debian"][0], "apt"
    if "fedora" in distro_id or "rhel" in distro_id or "fedora" in id_like:
        return "fedora", DISTRO_INFO["fedora"][0], "dnf"
    if "suse" in distro_id or "suse" in id_like:
        return "opensuse", DISTRO_INFO["opensuse"][0], "zypper"
    if "alpine" in distro_id:
        return "alpine", DISTRO_INFO["alpine"][0], "apk"
    if "gentoo" in distro_id:
        return "gentoo", DISTRO_INFO["gentoo"][0], "emerge"
    # fallback: try to find any known manager
    for key, (_name, manager, _cmd) in DISTRO_INFO.items():
        if shutil.which(manager):
            return key, _name, manager
    return "unknown", "Unknown", ""


def available_managers() -> list[str]:
    result = []
    for _key, (_name, manager, _cmd) in DISTRO_INFO.items():
        if shutil.which(manager):
            result.append(manager)
    # paru/yay are aur helpers but also work on arch
    for extra in ("paru", "yay", "pkexec", "sudo", "doas"):
        if shutil.which(extra):
            result.append(extra)
    return sorted(set(result))


def install_command(manager: str, name: str) -> list[str]:
    """Return argv list for installing package via manager."""
    name = name.strip()
    if manager == "pkg":
        return ["pkg", "install", "-y", name]
    if manager == "pacman":
        return ["pacman", "-S", "--needed", "--noconfirm", name]
    if manager == "apt":
        return ["apt", "install", "-y", name]
    if manager == "dnf":
        return ["dnf", "install", "-y", name]
    if manager == "zypper":
        return ["zypper", "install", "-y", name]
    if manager == "apk":
        return ["apk", "add", name]
    if manager == "emerge":
        return ["emerge", name]
    if manager == "paru":
        return ["paru", "-S", "--needed", "--noconfirm", name]
    if manager == "yay":
        return ["yay", "-S", "--needed", "--noconfirm", name]
    return []
