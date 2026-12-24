#!/usr/bin/env python3
"""Подготовить NanoCode к публикации в AUR.

Скрипт берёт готовый архив исходников packaging/nanocode-<ver>.tar.gz,
прописывает в PKGBUILD и .SRCINFO публичный URL (GitHub Release),
кладёт готовые файлы в каталог aur/ и печатает шаги публикации.

Примеры:
    python3 scripts/prepare_aur.py --github-user ivan
    python3 scripts/prepare_aur.py --github-user ivan --github-archive --check
    python3 scripts/prepare_aur.py --github-user ivan --check
    python3 scripts/prepare_aur.py --source-url https://example.com/nanocode-0.2.0.tar.gz --check
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_package as bp  # noqa: E402

ROOT = bp.ROOT


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fetch(url: str) -> bytes:
    """Скачать файл по публичному URL."""
    request = urllib.request.Request(url, headers={"User-Agent": "nanocode-aur-prepare"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def _check_url(url: str, expected_sha: str) -> bool:
    """Скачать архив по публичному URL и сверить sha256."""
    try:
        data = _fetch(url)
    except urllib.error.HTTPError as exc:
        print(f"Проверка URL: HTTP {exc.code} — файл ещё не загружен по адресу:\n  {url}")
        return False
    except (urllib.error.URLError, OSError) as exc:
        print(f"Проверка URL не удалась: {exc}")
        return False
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha:
        print(
            "Проверка URL: файл скачался, но sha256 не совпадает.\n"
            f"  ожидалось: {expected_sha}\n  получено:  {actual}\n"
            "Загрузите на хостинг именно packaging/nanocode-<ver>.tar.gz."
        )
        return False
    print(f"Проверка URL: OK — sha256 совпадает ({expected_sha}).")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Подготовить PKGBUILD, .SRCINFO и файлы для AUR.",
    )
    parser.add_argument(
        "--github-user",
        help="логин GitHub; URL: https://github.com/<логин>/nanocode/releases/download/v<ver>/nanocode-<ver>.tar.gz",
    )
    parser.add_argument(
        "--source-url",
        help="полный публичный URL архива исходников (вместо --github-user)",
    )
    parser.add_argument(
        "--github-archive",
        action="store_true",
        help="использовать автоархив GitHub по тегу v<ver> (без GitHub Release) и его sha256",
    )
    parser.add_argument(
        "--out",
        default="aur",
        help="каталог для готовых файлов AUR (по умолчанию: aur)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="скачать архив по URL и сверить sha256 перед публикацией",
    )
    args = parser.parse_args(argv)

    version = bp._read_version()
    tarball = ROOT / "packaging" / f"{bp.PKGNAME}-{version}.tar.gz"
    dist_copy = ROOT / "dist" / tarball.name
    if not tarball.exists():
        print(
            "Нет архива исходников: packaging/nanocode-<ver>.tar.gz.\n"
            "Сначала выполните: python3 scripts/build_package.py",
            file=sys.stderr,
        )
        return 1
    if dist_copy.exists() and dist_copy.read_bytes() != tarball.read_bytes():
        shutil.copyfile(tarball, dist_copy)

    homepage, source_url = bp.default_source_url(version, args.github_user)
    if args.source_url:
        source_url = args.source_url
    if bp.PLACEHOLDER_USER in source_url:
        print(
            "Укажите ваш логин GitHub: python3 scripts/prepare_aur.py --github-user <логин>\n"
            "или полный адрес: --source-url https://example.com/nanocode-0.2.0.tar.gz",
            file=sys.stderr,
        )
        return 2

    source_sha = _sha256_file(tarball)
    if args.github_archive:
        # Автоархив GitHub по тегу: https://github.com/<логин>/nanocode/archive/refs/tags/v<ver>.tar.gz
        source_url = f"{homepage}/archive/refs/tags/v{version}.tar.gz"
        try:
            source_sha = hashlib.sha256(_fetch(source_url)).hexdigest()
        except urllib.error.HTTPError as exc:
            print(
                f"Архив GitHub по тегу v{version} недоступен: HTTP {exc.code}.\n"
                "Сначала создайте GitHub Release с тегом v" + version + ".",
                file=sys.stderr,
            )
            return 3
        except (urllib.error.URLError, OSError) as exc:
            print(f"Не удалось скачать {source_url}: {exc}", file=sys.stderr)
            return 3
    bp._write_pkgbuild(version, source_sha, homepage, source_url)
    bp._write_srcinfo(version, source_sha, homepage, source_url)

    out_dir = ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "packaging" / "PKGBUILD", out_dir / "PKGBUILD")
    shutil.copyfile(ROOT / "packaging" / ".SRCINFO", out_dir / ".SRCINFO")

    print(f"Архив исходников: {tarball.relative_to(ROOT)}")
    print(f"sha256:           {source_sha}")
    print(f"Публичный URL:    {source_url}")
    print(f"Файлы AUR:        {out_dir.relative_to(ROOT)}/PKGBUILD, {out_dir.relative_to(ROOT)}/.SRCINFO")
    print()

    if args.check:
        if not _check_url(source_url, source_url if False else source_sha):
            print("Публикация в AUR пока невозможна: сначала загрузите архив по этому URL.")
            return 3
        print()

    print("Дальше:")
    if args.github_archive:
        print(f"  1. Архив по тегу v{version} уже доступен: {source_url}")
    else:
        print("  1. Загрузите архив dist/{} как asset GitHub Release с тегом v{}:".format(tarball.name, version))
        print(f"     {homepage}/releases/new?tag=v{version}")
    print("  2. Создайте аккаунт AUR и добавьте SSH-ключ: https://aur.archlinux.org/register")
    print("  3. Залейте пакет в AUR:")
    print("     git clone ssh://aur@aur.archlinux.org/nanocode.git")
    print(f"     cp {args.out}/PKGBUILD {args.out}/.SRCINFO nanocode/")
    print("     cd nanocode && git add PKGBUILD .SRCINFO")
    print('     git commit -m "add nanocode {}" && git push'.format(version))
    print("  4. Проверка на любом Arch: paru -S nanocode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
