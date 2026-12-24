import tempfile
import unittest

from nanocode.installer import INSTALL_METHODS, Installer, methods_for
from tests.fakes import RecordingInstaller, candidate


class InstallerCommandTests(unittest.TestCase):
    def test_official_non_root_uses_sudo(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, euid=1000)
        item = candidate("prismlauncher", "official")
        self.assertEqual(
            installer.command(item),
            ["sudo", "pacman", "-S", "--needed", "--noconfirm", "prismlauncher"],
        )
        self.assertEqual(
            installer.preview(item),
            "sudo pacman -S --needed --noconfirm prismlauncher",
        )

    def test_official_root_does_not_use_sudo(self):
        installer = RecordingInstaller(tools={"pacman"}, euid=0)
        self.assertEqual(
            installer.command(candidate("firefox", "official")),
            ["pacman", "-S", "--needed", "--noconfirm", "firefox"],
        )

    def test_aur_prefers_yay_and_never_uses_sudo(self):
        installer = RecordingInstaller(tools={"pacman", "sudo", "yay", "paru"}, euid=1000)
        self.assertEqual(
            installer.command(candidate("spotify", "aur")),
            ["yay", "-S", "--needed", "spotify"],
        )
        installer2 = RecordingInstaller(tools={"paru"}, euid=1000)
        self.assertEqual(
            installer2.command(candidate("spotify", "aur")),
            ["paru", "-S", "--needed", "spotify"],
        )

    def test_unsafe_names_are_rejected_before_execution(self):
        installer = RecordingInstaller()
        for bad in ("foo; rm -rf /", "-foo", "../foo", "foo bar", "foo\nbar", ""):
            item = candidate("placeholder", "official")
            item = type(item)(**{**item.__dict__, "name": bad})
            with self.assertRaises(ValueError):
                installer.command(item)
            self.assertIn("недопустимая", installer.preview(item))
            result = installer.execute(item)
            self.assertFalse(result.ok)
            self.assertEqual(installer.runs, [])

    def test_unknown_source_rejected(self):
        installer = RecordingInstaller()
        item = candidate("x", "official")
        item = type(item)(**{**item.__dict__, "source": "flatpak"})
        with self.assertRaises(ValueError):
            installer.command(item)


class InstallerPreflightTests(unittest.TestCase):
    def test_official_requires_pacman(self):
        installer = RecordingInstaller(tools=set())
        ok, message = installer.preflight(candidate("prismlauncher", "official"))
        self.assertFalse(ok)
        self.assertIn("pacman", message)

    def test_official_requires_sudo_for_non_root(self):
        installer = RecordingInstaller(tools={"pacman"}, euid=1000)
        ok, message = installer.preflight(candidate("prismlauncher", "official"))
        self.assertFalse(ok)
        self.assertIn("sudo", message)

    def test_official_ok(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, euid=1000)
        ok, message = installer.preflight(candidate("prismlauncher", "official"))
        self.assertTrue(ok)
        self.assertIn("pacman", message)

    def test_aur_fails_as_root(self):
        installer = RecordingInstaller(tools={"pacman", "yay"}, euid=0)
        ok, message = installer.preflight(candidate("spotify", "aur"))
        self.assertFalse(ok)
        self.assertIn("root", message)

    def test_aur_requires_helper(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, euid=1000)
        ok, message = installer.preflight(candidate("spotify", "aur"))
        self.assertFalse(ok)
        self.assertIn("yay или paru", message)

    def test_aur_ok(self):
        installer = RecordingInstaller(tools={"yay"}, euid=1000)
        ok, message = installer.preflight(candidate("spotify", "aur"))
        self.assertTrue(ok)
        self.assertIn("yay", message)

    def test_dry_run_skips_tool_checks(self):
        installer = RecordingInstaller(tools=set())
        ok, _message = installer.preflight(candidate("prismlauncher", "official"), require_tools=False)
        self.assertTrue(ok)


class InstallMethodCatalogTests(unittest.TestCase):
    def test_catalog_has_at_least_ten_methods_per_source(self):
        self.assertGreaterEqual(len(methods_for("official")), 10)
        self.assertGreaterEqual(len(methods_for("aur")), 10)
        self.assertGreaterEqual(len(INSTALL_METHODS), 10)
        ids = {method.id for method in INSTALL_METHODS}
        for expected in (
            "pacman-sudo",
            "helper-paru",
            "helper-yay",
            "curl-pacman",
            "curl-extract",
            "git-makepkg-sudo",
            "curl-makepkg-local",
        ):
            self.assertIn(expected, ids)

    def test_doas_used_when_sudo_is_missing(self):
        installer = RecordingInstaller(tools={"pacman", "doas"}, euid=1000)
        self.assertEqual(
            installer.command(candidate("firefox", "official")),
            ["doas", "pacman", "-S", "--needed", "--noconfirm", "firefox"],
        )

    def test_pkexec_used_when_sudo_and_doas_are_missing(self):
        installer = RecordingInstaller(tools={"pacman", "pkexec"}, euid=1000)
        self.assertEqual(
            installer.command(candidate("firefox", "official")),
            ["pkexec", "pacman", "-S", "--needed", "--noconfirm", "firefox"],
        )

    def test_paru_used_when_yay_is_missing(self):
        installer = RecordingInstaller(tools={"paru"}, euid=1000)
        self.assertEqual(
            installer.command(candidate("spotify", "aur")),
            ["paru", "-S", "--needed", "spotify"],
        )

    def test_pikaur_and_trizen_are_supported(self):
        for helper in ("pikaur", "trizen", "pacaur"):
            installer = RecordingInstaller(tools={helper}, euid=1000)
            self.assertEqual(
                installer.command(candidate("spotify", "aur")),
                [helper, "-S", "--needed", "spotify"],
            )

    def test_curl_extract_works_without_pacman_or_root(self):
        installer = RecordingInstaller(tools={"curl", "bsdtar"}, euid=1000)
        item = candidate("firefox", "official")
        available = [method.id for method in installer.available_methods(item)]
        self.assertEqual(available, ["curl-extract"])
        argv = installer.command(item)
        self.assertEqual(argv[:4], ["curl", "-fL", "--retry", "2"])
        self.assertIn("https://geo.mirror.pkgbuild.com/extra/os/any/firefox-1.0-1-any.pkg.tar.zst", argv)

    def test_curl_pacman_plan_downloads_and_uses_pacman_u(self):
        installer = RecordingInstaller(tools={"curl", "pacman", "sudo"}, euid=1000)
        item = candidate("firefox", "official")
        available = installer.available_methods(item)
        self.assertIn("curl-pacman", [method.id for method in available])
        method = next(method for method in available if method.id == "curl-pacman")
        steps = installer._plan_steps(item, method)
        self.assertEqual(steps[0].argv[0], "curl")
        self.assertEqual(steps[1].argv[:3], ("sudo", "pacman", "-U"))

    def test_aur_makepkg_methods_available_without_helpers(self):
        installer = RecordingInstaller(
            tools={"curl", "git", "makepkg", "bsdtar", "sudo", "pacman"},
            euid=1000,
        )
        ids = [method.id for method in installer.available_methods(candidate("spotify", "aur"))]
        self.assertEqual(
            ids,
            [
                "git-makepkg-sudo",
                "curl-makepkg-sudo",
                "git-makepkg-pacman",
                "curl-makepkg-pacman",
                "git-makepkg-local",
                "curl-makepkg-local",
            ],
        )

    def test_describe_methods_reports_counts(self):
        installer = RecordingInstaller(tools={"pacman", "sudo", "paru"}, euid=1000)
        official = installer.describe_methods("official")
        aur = installer.describe_methods("aur")
        self.assertGreaterEqual(sum(1 for _m, ok, _r in official if ok), 2)
        self.assertGreaterEqual(sum(1 for _m, ok, _r in aur if ok), 1)
        ids = [method.id for method, ok, _r in aur if ok]
        self.assertIn("helper-paru", ids)


class InstallerExecuteTests(unittest.TestCase):
    def test_fallback_to_yay_when_pacman_fails(self):
        installer = RecordingInstaller(returncodes=[1, 0], verify=True)
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(result.attempts), 2)
        self.assertEqual(
            installer.runs,
            [
                ["sudo", "pacman", "-S", "--needed", "--noconfirm", "prismlauncher"],
                ["yay", "-S", "--needed", "prismlauncher"],
            ],
        )

    def test_fallback_to_curl_pacman_after_pacman_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = RecordingInstaller(
                tools={"pacman", "sudo", "curl"},
                returncodes=[1, 0],
                cache_dir=tmp,
            )
            item = candidate("prismlauncher", "official")
            result = installer.execute(item)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(len(result.attempts), 2)
            self.assertEqual(len(installer.downloads), 1)
            self.assertIn("prismlauncher-1.0-1-any.pkg.tar.zst", installer.downloads[0])
            self.assertEqual(installer.runs[1][:3], ["sudo", "pacman", "-U"])

    def test_curl_extract_installs_without_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = f"{tmp}/cache"
            prefix = f"{tmp}/local"
            installer = RecordingInstaller(
                tools={"curl", "bsdtar"},
                cache_dir=cache,
                local_prefix=prefix,
            )
            result = installer.execute(candidate("prismlauncher", "official"))
            self.assertTrue(result.ok, result.message)
            self.assertIsNone(result.verified)
            self.assertIn("распакован", result.message)
            self.assertEqual(installer.runs[0][0], "bsdtar")
            self.assertIn(prefix, installer.runs[0])

    def test_aur_curl_makepkg_local_without_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = f"{tmp}/cache"
            prefix = f"{tmp}/local"
            installer = RecordingInstaller(
                tools={"curl", "makepkg", "bsdtar"},
                cache_dir=cache,
                local_prefix=prefix,
            )
            result = installer.execute(candidate("minecraft-launcher", "aur"))
            self.assertTrue(result.ok, result.message)
            self.assertIn("curl-makepkg-local", [m.id for m in methods_for("aur")])
            self.assertEqual(result.command[0], "bsdtar")
            self.assertIn("https://aur.archlinux.org/cgit/aur.git/snapshot/minecraft-launcher.tar.gz", installer.downloads)

    def test_aur_git_makepkg_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            installer = RecordingInstaller(
                tools={"git", "makepkg", "sudo"},
                cache_dir=tmp,
            )
            result = installer.execute(candidate("spotify", "aur"))
            self.assertTrue(result.ok, result.message)
            self.assertEqual(installer.runs[0][:2], ["git", "clone"])
            self.assertEqual(installer.runs[1], ["makepkg", "-si", "--noconfirm"])
            self.assertTrue(installer.run_cwds[1])

    def test_success_and_verification(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, verify=True)
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertTrue(result.ok)
        self.assertTrue(result.verified)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            installer.runs,
            [["sudo", "pacman", "-S", "--needed", "--noconfirm", "prismlauncher"]],
        )

    def test_nonzero_exit(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, returncode=1)
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertFalse(result.ok)
        self.assertEqual(result.returncode, 1)
        self.assertIn("кодом 1", result.message)

    def test_missing_binary(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, raise_on_run=FileNotFoundError())
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertFalse(result.ok)
        self.assertEqual(result.returncode, 127)
        self.assertIn("не найдена", result.message)

    def test_verification_failure_is_reported(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, verify=False)
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertTrue(result.ok)
        self.assertFalse(result.verified)
        self.assertIn("pacman -Q", result.message)

    def test_verification_unknown(self):
        installer = RecordingInstaller(tools={"pacman", "sudo"}, verify=None)
        result = installer.execute(candidate("prismlauncher", "official"))
        self.assertTrue(result.ok)
        self.assertIsNone(result.verified)
        self.assertIn("не удалось", result.message)


if __name__ == "__main__":
    unittest.main()
