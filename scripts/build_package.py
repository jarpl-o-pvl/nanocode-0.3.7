#!/usr/bin/env python3
"""Build NanoCode source tarball, PKGBUILD, Arch package and local repo.

This is a dependency-free helper for environments without makepkg/repo-add.
On Arch Linux the generated PKGBUILD also works with the normal tools:
    cd packaging && makepkg -si

Artifacts:
    packaging/nanocode-<ver>.tar.gz
    packaging/PKGBUILD
    packaging/.SRCINFO
    repo/nanocode-<ver>-1-any.pkg.tar.zst
    repo/nanocode.db.tar.gz (+ nanocode.db symlink)
    repo/nanocode.files.tar.gz (+ nanocode.files symlink)
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKGNAME = "nanocode"
PKGREL = "1"
PKGDESC = "Terminal AI installer with 5 free AI supervisors, 50 agents and 17 install methods (pacman/AUR/curl)"
LICENSE = "MIT"
PACKAGER = "NanoCode contributors"
DEPENDS = ["python>=3.10"]
OPTDEPENDS = [
    "sudo: установка пакетов из официальных репозиториев Arch (также doas или pkexec)",
    "yay: установка пакетов из AUR",
    "paru: альтернативный AUR-помощник",
    "curl: скачивание пакетов и сборка из AUR без помощника (также wget)",
    "base-devel: git, makepkg и bsdtar для сборки AUR-пакетов",
    "ollama: локальные бесплатные модели ИИ",
]
PLACEHOLDER_USER = "USER"
PKG_FILES = (
    "nanocode",
    "README.md",
    "LICENSE",
    "pyproject.toml",
)
PAYLOAD_FILES = (
    ("packaging/nanocode.sh", "usr/bin/nanocode", 0o755),
    ("packaging/nanocode_entry.py", "usr/lib/nanocode/nanocode_entry.py", 0o644),
)


def _read_version() -> str:
    text = (ROOT / "nanocode" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("Не найдена версия в nanocode/__init__.py")
    return match.group(1)


def _build_epoch() -> int:
    raw = os.environ.get("SOURCE_DATE_EPOCH")
    if raw and raw.isdigit():
        return int(raw)
    return int(time.time())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tarinfo(name: str, size: int, mode: int, mtime: int, is_dir: bool = False) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = 0 if is_dir else size
    info.mode = mode
    info.mtime = mtime
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
    return info


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes, mode: int, mtime: int) -> None:
    tar.addfile(_tarinfo(name, len(data), mode, mtime), io.BytesIO(data))


def _make_source_tarball(version: str, epoch: int, out_path: Path) -> None:
    top = f"{PKGNAME}-{version}"
    files: list[tuple[str, Path, int]] = []
    for item in PKG_FILES:
        base = ROOT / item
        if base.is_dir():
            for path in sorted(base.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                files.append((f"{top}/{path.relative_to(ROOT).as_posix()}", path, 0o644))
        else:
            files.append((f"{top}/{item}", base, 0o644))
    files.append((f"{top}/packaging/nanocode.sh", ROOT / "packaging" / "nanocode.sh", 0o755))
    files.append((f"{top}/packaging/nanocode_entry.py", ROOT / "packaging" / "nanocode_entry.py", 0o644))
    files.sort(key=lambda row: row[0])

    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.PAX_FORMAT) as tar:
        root_info = _tarinfo(top, 0, 0o755, epoch, is_dir=True)
        tar.addfile(root_info)
        for name, path, mode in files:
            data = path.read_bytes()
            _add_bytes(tar, name, data, mode, epoch)
    gz_buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buffer, mtime=epoch, compresslevel=9) as gz:
        gz.write(raw_tar.getvalue())
    out_path.write_bytes(gz_buffer.getvalue())


def default_source_url(version: str, github_user: str | None = None) -> tuple[str, str]:
    """Return (homepage, source URL) for the public GitHub release asset."""
    user = (github_user or os.environ.get("NANOCODE_GITHUB_USER") or PLACEHOLDER_USER).strip()
    homepage = f"https://github.com/{user}/{PKGNAME}"
    source = (
        f"{homepage}/releases/download/v{version}/"
        f"{PKGNAME}-{version}.tar.gz"
    )
    return homepage, source


def _write_pkgbuild(
    version: str,
    source_sha: str,
    homepage: str,
    source_url: str,
) -> None:
    opt_lines = "\n".join(f"  '{item}'" for item in OPTDEPENDS)
    pkgbuild = f"""# Maintainer: {PACKAGER}
pkgname={PKGNAME}
pkgver={version}
pkgrel={PKGREL}
pkgdesc="{PKGDESC}"
url="{homepage}"
arch=('any')
license=('{LICENSE}')
depends=('{DEPENDS[0]}')
optdepends=(
{opt_lines}
)
# Исходники скачиваются с публичного адреса: GitHub Release или автоархив по тегу v$pkgver.
# Адрес задаётся login: python3 scripts/prepare_aur.py --github-user <логин> [--github-archive]
source=("$pkgname-$pkgver.tar.gz::{source_url}")
sha256sums=('{source_sha}')

package() {{
  cd "$srcdir/$pkgname-$pkgver"
  install -Dm755 packaging/nanocode.sh "$pkgdir/usr/bin/nanocode"
  install -Dm644 packaging/nanocode_entry.py "$pkgdir/usr/lib/nanocode/nanocode_entry.py"
  install -d "$pkgdir/usr/lib/nanocode/nanocode"
  find nanocode -maxdepth 1 -type f -name '*.py' -exec install -Dm644 {{}} "$pkgdir/usr/lib/nanocode/nanocode/" \\;
  install -Dm644 README.md "$pkgdir/usr/share/doc/$pkgname/README.md"
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}}
"""
    (ROOT / "packaging" / "PKGBUILD").write_text(pkgbuild, encoding="utf-8")


def _write_srcinfo(
    version: str,
    source_sha: str,
    homepage: str,
    source_url: str,
) -> None:
    lines = [
        f"pkgbase = {PKGNAME}",
        f"\tpkgdesc = {PKGDESC}",
        f"\tpkgver = {version}",
        f"\tpkgrel = {PKGREL}",
        f"\turl = {homepage}",
        "\tarch = any",
        f"\tlicense = {LICENSE}",
    ]
    for dep in DEPENDS:
        lines.append(f"\tdepends = {dep}")
    for opt in OPTDEPENDS:
        lines.append(f"\toptdepends = {opt}")
    lines.append(f"\tsource = {PKGNAME}-{version}.tar.gz::{source_url}")
    lines.append(f"\tsha256sums = {source_sha}")
    lines.append("")
    lines.append(f"pkgname = {PKGNAME}")
    lines.append("")
    (ROOT / "packaging" / ".SRCINFO").write_text("\n".join(lines), encoding="utf-8")


def _collect_tree(base: Path) -> tuple[list[Path], list[Path]]:
    dirs: list[Path] = []
    files: list[Path] = []
    for current, dirnames, filenames in os.walk(base):
        dirnames.sort()
        filenames.sort()
        current_path = Path(current)
        for name in dirnames:
            dirs.append((current_path / name).relative_to(base))
        for name in filenames:
            files.append((current_path / name).relative_to(base))
    dirs.sort(key=lambda p: p.as_posix())
    files.sort(key=lambda p: p.as_posix())
    return dirs, files


def _pkgbuild_sha256() -> str:
    return _sha256((ROOT / "packaging" / "PKGBUILD").read_bytes())


def _build_package(
    version: str,
    epoch: int,
    source_tarball: Path,
    out_dir: Path,
) -> tuple[Path, bytes, int, list[str], str]:
    full_version = f"{version}-{PKGREL}"
    with tempfile.TemporaryDirectory(prefix="nanocode-pkg-") as tmp_name:
        tmp = Path(tmp_name)
        src_root = tmp / "src"
        src_root.mkdir()
        with tarfile.open(source_tarball, "r:gz") as tar:
            tar.extractall(src_root, filter="data")
        source = src_root / f"{PKGNAME}-{version}"
        if not source.is_dir():
            raise SystemExit("В исходном архиве нет каталога проекта")

        stage = tmp / "stage"
        # Install payload exactly like package() in PKGBUILD.
        for rel_source, rel_dest, mode in PAYLOAD_FILES:
            dest = stage / rel_dest
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel_source, dest)
            dest.chmod(mode)
        pkg_module_dir = stage / "usr" / "lib" / "nanocode" / "nanocode"
        pkg_module_dir.mkdir(parents=True, exist_ok=True)
        for module in sorted((source / "nanocode").glob("*.py")):
            target = pkg_module_dir / module.name
            shutil.copyfile(module, target)
            target.chmod(0o644)
        doc_dir = stage / "usr" / "share" / "doc" / PKGNAME
        doc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / "README.md", doc_dir / "README.md")
        (doc_dir / "README.md").chmod(0o644)
        license_dir = stage / "usr" / "share" / "licenses" / PKGNAME
        license_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / "LICENSE", license_dir / "LICENSE")
        (license_dir / "LICENSE").chmod(0o644)

        dirs, files = _collect_tree(stage)
        installed_size = sum((stage / rel).stat().st_size for rel in files)

        pkg_info_lines = [
            "# Generated by nanocode-build-package.py",
            f"pkgname = {PKGNAME}",
            f"pkgbase = {PKGNAME}",
            "xdata = pkgtype=pkg",
            f"pkgver = {full_version}",
            f"pkgdesc = {PKGDESC}",
            f"builddate = {epoch}",
            f"packager = {PACKAGER}",
            f"size = {installed_size}",
            "arch = any",
            f"license = {LICENSE}",
        ]
        pkg_info_lines.extend(f"depend = {dep}" for dep in DEPENDS)
        pkg_info_lines.extend(f"optdepend = {opt}" for opt in OPTDEPENDS)
        pkg_info = ("\n".join(pkg_info_lines) + "\n").encode("utf-8")

        build_info_lines = [
            "format = 2",
            f"pkgname = {PKGNAME}",
            f"pkgbase = {PKGNAME}",
            f"pkgver = {full_version}",
            "pkgarch = any",
            f"pkgbuild_sha256sum = {_pkgbuild_sha256()}",
            f"packager = {PACKAGER}",
            f"builddate = {epoch}",
            "builddir = /build",
            "startdir = /build",
            "buildtool = nanocode-build-package.py",
            f"buildtoolver = {version}",
            f"buildenv = SOURCE_DATE_EPOCH={epoch}",
            "options = !strip",
            "options = !debug",
        ]
        build_info = ("\n".join(build_info_lines) + "\n").encode("utf-8")

        mtree_lines = [
            "#mtree",
            "/set type=file uid=0 gid=0 mode=644",
        ]
        for dot_name, dot_data in ((".BUILDINFO", build_info), (".PKGINFO", pkg_info)):
            mtree_lines.append(
                f"./{dot_name} time={float(epoch)} size={len(dot_data)} sha256digest={_sha256(dot_data)}"
            )
        mtree_lines.append("/set mode=755")
        for rel in dirs:
            mtree_lines.append(f"./{rel.as_posix()} time={float(epoch)} type=dir")
        for rel in files:
            path = stage / rel
            mode = stat.S_IMODE(path.stat().st_mode)
            data = path.read_bytes()
            mode_part = "" if mode == 0o644 else f" mode={mode:o}"
            mtree_lines.append(
                f"./{rel.as_posix()} time={float(epoch)}{mode_part} size={len(data)} sha256digest={_sha256(data)}"
            )
        mtree = gzip.compress(("\n".join(mtree_lines) + "\n").encode("utf-8"), mtime=epoch)

        tar_path = tmp / "package.tar"
        with tarfile.open(tar_path, mode="w", format=tarfile.PAX_FORMAT) as tar:
            _add_bytes(tar, ".BUILDINFO", build_info, 0o644, epoch)
            _add_bytes(tar, ".MTREE", mtree, 0o644, epoch)
            _add_bytes(tar, ".PKGINFO", pkg_info, 0o644, epoch)
            for rel in dirs:
                tar.addfile(_tarinfo(rel.as_posix() + "/", 0, 0o755, epoch, is_dir=True))
            for rel in files:
                path = stage / rel
                data = path.read_bytes()
                mode = stat.S_IMODE(path.stat().st_mode)
                _add_bytes(tar, rel.as_posix(), data, mode, epoch)

        filename = f"{PKGNAME}-{full_version}-any.pkg.tar.zst"
        package_path = out_dir / filename
        if package_path.exists():
            package_path.unlink()
        result = subprocess.run(
            ["zstd", "-q", "-f", "-19", "--no-progress", str(tar_path), "-o", str(package_path)],
            check=False,
        )
        if result.returncode != 0 or not package_path.exists():
            raise SystemExit("Не удалось сжать пакет через zstd. Установите пакет zstd.")
        package_bytes = package_path.read_bytes()

        file_list: list[str] = []
        for rel in dirs:
            file_list.append(rel.as_posix() + "/")
        for rel in files:
            file_list.append(rel.as_posix())

        return package_path, package_bytes, installed_size, file_list, filename


def _write_repo_db(
    version: str,
    package_bytes: bytes,
    filename: str,
    installed_size: int,
    file_list: list[str],
    repo_dir: Path,
    epoch: int,
) -> None:
    full_version = f"{version}-{PKGREL}"
    entry = f"{PKGNAME}-{full_version}"
    desc_lines = [
        f"%FILENAME%\n{filename}",
        f"%NAME%\n{PKGNAME}",
        f"%BASE%\n{PKGNAME}",
        f"%VERSION%\n{full_version}",
        f"%DESC%\n{PKGDESC}",
        f"%CSIZE%\n{len(package_bytes)}",
        f"%ISIZE%\n{installed_size}",
        f"%SHA256SUM%\n{_sha256(package_bytes)}",
        f"%ARCH%\nany",
        f"%LICENSE%\n{LICENSE}",
        f"%PACKAGER%\n{PACKAGER}",
        f"%BUILDDATE%\n{epoch}",
    ]
    if DEPENDS:
        desc_lines.append("%DEPENDS%\n" + "\n".join(DEPENDS))
    if OPTDEPENDS:
        desc_lines.append("%OPTDEPENDS%\n" + "\n".join(OPTDEPENDS))
    desc = ("\n\n".join(desc_lines) + "\n").encode("utf-8")
    files_content = ("%FILES%\n" + "\n".join(file_list) + "\n").encode("utf-8")

    for db_name, include_files in ((f"{PKGNAME}.db.tar.gz", False), (f"{PKGNAME}.files.tar.gz", True)):
        db_path = repo_dir / db_name
        with tarfile.open(db_path, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
            _add_bytes(tar, f"{entry}/desc", desc, 0o644, epoch)
            if include_files:
                _add_bytes(tar, f"{entry}/files", files_content, 0o644, epoch)
        short = db_path.name[: -len(".tar.gz")]
        link = repo_dir / short
        if link.exists() or link.is_symlink():
            link.unlink()
        os.symlink(db_path.name, link)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать пакет NanoCode и локальный репозиторий pacman.")
    parser.add_argument(
        "--github-user",
        help="логин GitHub для публичного адреса исходников (или переменная NANOCODE_GITHUB_USER)",
    )
    parser.add_argument(
        "--source-url",
        help="полный публичный URL архива исходников (переопределяет --github-user)",
    )
    args = parser.parse_args(argv)
    version = _read_version()
    epoch = _build_epoch()
    packaging_dir = ROOT / "packaging"
    repo_dir = ROOT / "repo"
    dist_dir = ROOT / "dist"
    packaging_dir.mkdir(parents=True, exist_ok=True)
    repo_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)
    if shutil.which("zstd") is None:
        raise SystemExit("Не найден zstd. Установите пакет zstd.")

    source_tarball = packaging_dir / f"{PKGNAME}-{version}.tar.gz"
    _make_source_tarball(version, epoch, source_tarball)
    shutil.copyfile(source_tarball, dist_dir / source_tarball.name)
    source_sha = _sha256(source_tarball.read_bytes())
    homepage, source_url = default_source_url(version, args.github_user)
    if args.source_url:
        source_url = args.source_url
    _write_pkgbuild(version, source_sha, homepage, source_url)
    _write_srcinfo(version, source_sha, homepage, source_url)

    package_path, package_bytes, installed_size, file_list, filename = _build_package(
        version, epoch, source_tarball, repo_dir
    )
    _write_repo_db(version, package_bytes, filename, installed_size, file_list, repo_dir, epoch)

    print(f"Source:  {source_tarball.relative_to(ROOT)}  sha256={source_sha}")
    print(f"Package: {package_path.relative_to(ROOT)}  size={len(package_bytes)}  installed={installed_size}")
    print(f"Repo:    {repo_dir.relative_to(ROOT)}/  (db + files db + symlinks)")
    print(f"AUR source URL: {source_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
