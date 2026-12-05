import configparser
import unittest

import cli
import config


class SelectionTests(unittest.TestCase):
    def select(self, selection=None, available=("pac", "fp", "uv"), pac=(), fp=(), uv=(),
               deps=(), **flags):
        return cli.select_backends(selection, set(available),
                                   {"pac": set(pac), "fp": set(fp), "uv": set(uv)}, set(deps),
                                   **{**dict(prune=False, install=False, orphans=False, new=False), **flags})

    def test_auto_new(self):
        self.assertEqual(self.select(new=True), {"pac", "fp", "uv"})

    def test_auto_prune_fp_only(self):
        self.assertEqual(self.select(fp=("org.a.B",), prune=True, orphans=True), {"fp"})

    def test_optional_only_arch_mixed(self):
        with self.assertRaises(ValueError):
            self.select(deps=("foo",), fp=("org.a.B",), prune=True)

    def test_explicit_empty_prune(self):
        with self.assertRaises(ValueError):
            self.select("pac,uv", pac=("foo",), prune=True, orphans=True)

    def test_empty_prune(self):
        with self.assertRaises(ValueError):
            self.select(prune=True, install=True, orphans=True)
        with self.assertRaises(ValueError):
            self.select(prune=True, new=True)

    def test_unavailable_declared(self):
        for flags in (dict(prune=True), dict(install=True), dict(new=True)):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.select(available=("pac",), pac=("foo",), uv=("ruff",), **flags)

    def test_unselected_missing(self):
        self.assertEqual(self.select("pac", available=("pac",), pac=("foo",), uv=("ruff",), install=True), {"pac"})

    def test_invalid_selector(self):
        for value in ("", "pac,", ",uv", "PAC", "uv,other"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.select(value, new=True)
        self.assertEqual(self.select("uv,uv,pac", new=True), {"uv", "pac"})

    def test_orphans_scope(self):
        self.assertEqual(self.select(orphans=True), {"pac"})
        self.assertEqual(self.select(fp=("org.a.B",), orphans=True), {"pac", "fp"})
        self.assertEqual(self.select("uv", orphans=True), set())
        self.assertEqual(self.select("fp", orphans=True), set())

    def test_new_precedence(self):
        self.assertEqual(self.select(pac=("foo",), new=True, prune=True, install=True), {"pac", "fp", "uv"})

    def test_explicit_new_requires_every_selected_manager(self):
        with self.assertRaisesRegex(ValueError, "uv"):
            self.select("pac,uv", available=("pac",), new=True)

    def test_help_names_all_ecosystems(self):
        help_text = " ".join(cli.create_parser().format_help().split())
        new = help_text.split("-n, --new", 1)[1].split("--backend", 1)[0]
        orphans = help_text.split("-o, --orphans", 1)[1].split("-i, --install", 1)[0]
        self.assertIn("Flatpak", new)
        self.assertIn("UV", new)
        self.assertIn("runtimes", orphans)
        self.assertIn("UV", orphans)

    def test_no_manager(self):
        with self.assertRaises(ValueError):
            self.select(available=(), new=True)


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(config.flatpak_settings(configparser.ConfigParser()), ("system", "flathub"))

    def test_user_scope(self):
        c = configparser.ConfigParser()
        c.read_string("[flatpak]\nscope=user\nremote=test\n")
        self.assertEqual(config.flatpak_settings(c), ("user", "test"))

    def test_bad_config(self):
        for setting in ("scope=both", "remote=", "remote=--all", "remote=https://example.com"):
            with self.subTest(setting=setting):
                c = configparser.ConfigParser()
                c.read_string("[flatpak]\n" + setting)
                with self.assertRaises(ValueError):
                    config.flatpak_settings(c)
