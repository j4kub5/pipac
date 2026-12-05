import configparser
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch, call

import pipac


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        process = patch("pipac.subprocess.run", side_effect=AssertionError("Unexpected subprocess"))
        self.run_command = process.start()
        self.addCleanup(process.stop)
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        for context in (redirect_stdout(self.stdout), redirect_stderr(self.stderr)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)

    def invoke(self, *args):
        with patch("sys.argv", ["pipac", *args]):
            try:
                pipac.main()
            except SystemExit as exc:
                return exc.code
        return 0

    def complete(self, args, returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    def simulate(self, explicit="a 1\nb 1\n", deps="c 1\n"):
        def run(args, **kwargs):
            if args == ["which", "yay"]:
                return self.complete(args)
            if args == ["yay", "-Qe"]:
                return self.complete(args, stdout=explicit)
            if args == ["yay", "-Qd"]:
                return self.complete(args, stdout=deps)
            return self.complete(args)
        self.run_command.side_effect = run

    def list_file(self, content, name="custom.txt"):
        path = self.root / name
        path.write_text(content)
        return str(path)


class BaselineTests(IsolatedTest):
    def test_parse_multiple_lists(self):
        a = self.list_file("a b # comment\n&c\n* heading\n; comment\n")
        b = self.list_file("b d ; comment\n&c &e\n", "second.org")
        self.assertEqual(pipac.parse_package_lists([a, b]), ({"a", "b", "d"}, {"c", "e"}))

    def test_empty_and_missing_list(self):
        self.assertEqual(pipac.parse_package_lists([self.list_file("# empty\n")]), (set(), set()))
        with self.assertRaises(SystemExit) as exc:
            pipac.parse_package_lists([str(self.root / "missing")])
        self.assertEqual(exc.exception.code, 1)

    def test_xdg_config_and_default_lists(self):
        cfg = self.root / "pipac"
        cfg.mkdir()
        (cfg / "packages.md").touch()
        (cfg / "testhost.org").touch()
        custom = self.root / "extra.txt"
        (cfg / "pipac.ini").write_text("[default]\npackage_manager=paru\n[lists]\nextra=" + str(custom))
        with patch("pipac.os.uname") as uname:
            uname.return_value.nodename = "testhost"
            config = pipac.load_config()
            self.assertEqual(config.get("default", "package_manager"), "paru")
            self.assertEqual(pipac.get_lists(config), [str(cfg / "packages.md"), str(cfg / "testhost.org"), str(custom)])

    def test_disable_defaults(self):
        config = configparser.ConfigParser()
        config.read_string("[default]\nuse_default_lists=false\n")
        self.assertEqual(pipac.get_lists(config), [])
        self.assertFalse((self.root / "pipac").exists())

    def test_config_fallback(self):
        with patch.dict(os.environ, {"HOME": str(self.root)}, clear=True):
            self.assertEqual(pipac.get_config_dir(), str(self.root / ".config" / "pipac"))

    def test_manager_preference(self):
        for available, expected in [("yay", "yay"), ("paru", "paru"), ("pacman", "sudo pacman")]:
            with self.subTest(available=available):
                self.run_command.side_effect = lambda args, **kw: self.complete(args, int(args[1] != available))
                self.assertEqual(pipac.get_package_manager(), expected)

    def test_manager_config_and_missing(self):
        config = configparser.ConfigParser()
        config.read_string("[default]\npackage_manager=paru\n")
        self.run_command.side_effect = lambda args, **kw: self.complete(args)
        self.assertEqual(pipac.get_package_manager(config), "paru")
        self.run_command.assert_called_with(["which", "paru"], capture_output=True)
        self.run_command.side_effect = lambda args, **kw: self.complete(args, 1)
        with self.assertRaises(SystemError):
            pipac.get_package_manager(config)

    def test_installed_packages(self):
        self.simulate()
        self.assertEqual(pipac.get_installed_packages("yay"), ({"a", "b"}, {"c"}))

    def test_query_error(self):
        self.run_command.side_effect = lambda args, **kw: self.complete(args, 2, stderr="error")
        with self.assertRaises(RuntimeError):
            pipac.get_installed_packages("yay")

    def test_install_commands(self):
        self.simulate()
        pipac.install_packages("yay", {"x"})
        self.run_command.assert_called_with(["yay", "-S", "--needed", "--sysupgrade", "--refresh", "x"], check=True)
        pipac.install_packages("sudo pacman", {"y"}, as_deps=True)
        self.run_command.assert_called_with(["sudo", "pacman", "-S", "--needed", "--sysupgrade", "--refresh", "--asdeps", "y"], check=True)

    def test_mark_commands(self):
        self.simulate()
        with patch("builtins.input", return_value="yes"):
            pipac.mark_as_deps("yay", {"x"})
            self.run_command.assert_called_with(["yay", "-D", "--asdeps", "x"], check=True)
            pipac.mark_as_explicit("yay", {"x"})
            self.run_command.assert_called_with(["yay", "-D", "--asexplicit", "x"], check=True)

    def test_new_lists_only_missing_explicit(self):
        self.simulate()
        self.assertEqual(self.invoke("-n", self.list_file("a\n")), 1)
        self.assertEqual(self.stdout.getvalue(), "b\n")

    def test_combined_operations_order(self):
        self.simulate()
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-poi", self.list_file("a d\n")), 0)
        commands = [c.args[0] for c in self.run_command.call_args_list]
        self.assertEqual(commands[-3:], [["yay", "-D", "--asdeps", "b"], ["yay", "-Yc"], ["yay", "-S", "--needed", "--sysupgrade", "--refresh", "d"]])

    def test_help(self):
        self.assertEqual(self.invoke(), 0)
        self.run_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
