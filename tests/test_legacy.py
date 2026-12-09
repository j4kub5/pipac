import configparser
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch, call

import cli as pipac


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        process = patch("cli.subprocess.run", side_effect=AssertionError("Unexpected subprocess"))
        self.run_command = process.start()
        self.addCleanup(process.stop)
        detector = patch("shutil.which", return_value=None)
        self.detect = detector.start()
        self.addCleanup(detector.stop)
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        for context in (redirect_stdout(self.stdout), redirect_stderr(self.stderr)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)

    def invoke(self, *args):
        with patch("sys.argv", ["pipac", *args]):
            try:
                return pipac.main() or 0
            except SystemExit as exc:
                return exc.code
        return 0

    def complete(self, args, returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    def simulate(self, explicit="a 1\nb 1\n", deps="c 1\n"):
        explicit = {line.split()[0] for line in explicit.splitlines()}
        deps = {line.split()[0] for line in deps.splitlines()}

        self.detect.side_effect = lambda name: "/bin/yay" if name == "yay" else None

        def run(args, **kwargs):
            if args == ["yay", "-Qe"]:
                return self.complete(args, stdout="".join(f"{n} 1\n" for n in sorted(explicit)))
            if args == ["yay", "-Qd"]:
                return self.complete(args, stdout="".join(f"{n} 1\n" for n in sorted(deps)))
            if args == ["pacman", "-Qdtq"]:
                return self.complete(args, int(not deps), stdout="".join(f"{n}\n" for n in sorted(deps)))
            if "-D" in args:
                names = set(args[args.index("-D") + 2:])
                if "--asdeps" in args:
                    explicit.difference_update(names)
                    deps.update(names)
                else:
                    deps.difference_update(names)
                    explicit.update(names)
            elif "-S" in args:
                names = {arg for arg in args[args.index("-S") + 1:] if not arg.startswith("-")}
                (deps if "--asdeps" in args else explicit).update(names)
            elif args[:4] == ["sudo", "pacman", "-R", "--noconfirm"]:
                deps.difference_update(args[4:])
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
        self.assertEqual(pipac.parse_package_lists([a, b]), ({"pac": {"a", "b", "d"}, "fp": set(), "uv": set()}, {"c", "e"}))

    def test_empty_and_missing_list(self):
        self.assertEqual(pipac.parse_package_lists([self.list_file("# empty\n")]), ({"pac": set(), "fp": set(), "uv": set()}, set()))
        with self.assertRaises(FileNotFoundError):
            pipac.parse_package_lists([str(self.root / "missing")])
        self.assertEqual(self.invoke("-po", str(self.root / "missing")), 1)
        self.assertIn(str(self.root / "missing"), self.stderr.getvalue())
        self.run_command.assert_not_called()

    def test_xdg_config_and_default_lists(self):
        cfg = self.root / "pipac"
        cfg.mkdir()
        (cfg / "packages.md").touch()
        (cfg / "testhost.org").touch()
        custom = self.root / "extra.txt"
        (cfg / "pipac.ini").write_text("[default]\npackage_manager=paru\n[lists]\nextra=" + str(custom))
        with patch("cli.os.uname") as uname:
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
                self.detect.side_effect = lambda name: "/bin/" + name if name == available else None
                self.assertEqual(pipac.get_package_manager(), expected)

    def test_manager_config_and_missing(self):
        config = configparser.ConfigParser()
        config.read_string("[default]\npackage_manager=paru\n")
        self.detect.return_value = "/bin/paru"
        self.assertEqual(pipac.get_package_manager(config), "paru")
        self.detect.assert_called_once_with("paru")
        self.run_command.assert_not_called()
        self.detect.return_value = None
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
            pipac.mark_install_reason("yay", {"x"}, explicit=False,
                                      expected_state=pipac.get_installed_packages("yay"))
            self.run_command.assert_called_with(["yay", "-D", "--asdeps", "x"], check=True)
            pipac.mark_install_reason("yay", {"x"}, explicit=True,
                                      expected_state=pipac.get_installed_packages("yay"))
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
        self.assertEqual([cmd for cmd in commands if "-D" in cmd or "-R" in cmd or "-S" in cmd], [["yay", "-D", "--asdeps", "b"], ["sudo", "pacman", "-R", "--noconfirm", "b", "c"], ["yay", "-S", "--needed", "--sysupgrade", "--refresh", "d"]])

    def test_help(self):
        self.assertEqual(self.invoke(), 0)
        self.run_command.assert_not_called()


class SafetyTests(IsolatedTest):
    def assert_no_mutations(self):
        for command in self.run_command.call_args_list:
            self.assertTrue(command.args[0][1] in ("-Qe", "-Qd", "-Qdtq"), command)

    def test_prune_no_lists(self):
        self.simulate()
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-poi"), 1)
        self.assert_no_mutations()

    def test_prune_empty_comments_optional_only(self):
        self.simulate()
        for content in ("", "# comment\n; more\n", "&c\n"):
            with self.subTest(content=content):
                self.run_command.reset_mock()
                with patch("builtins.input", return_value="y"):
                    self.assertEqual(self.invoke("-poi", self.list_file(content)), 1)
                self.assert_no_mutations()

    def test_standalone_orphans_without_lists(self):
        self.simulate()
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-o"), 0)
        self.assertIn(["sudo", "pacman", "-R", "--noconfirm", "c"], [c.args[0] for c in self.run_command.call_args_list])

    def test_refused_prune_stops_orphans_and_install(self):
        self.simulate()
        with patch("builtins.input", return_value="n"):
            self.assertEqual(self.invoke("-poi", self.list_file("a d\n")), 1)
        self.assert_no_mutations()

    def test_refused_explicit_stops_prune(self):
        self.simulate()
        with patch("builtins.input", return_value="n"):
            self.assertEqual(self.invoke("-po", self.list_file("c\n")), 1)
        self.assert_no_mutations()

    def test_refused_explicit_stops_install(self):
        self.simulate()
        with patch("builtins.input", return_value="n"):
            self.assertEqual(self.invoke("-i", self.list_file("c d\n")), 1)
        self.assert_no_mutations()

    def test_arch_drift_during_confirmation_prevents_write(self):
        self.simulate()
        original = self.run_command.side_effect

        def confirm(*args):
            def changed(cmd, **kw):
                if cmd == ["yay", "-Qe"]:
                    return self.complete(cmd, stdout="a 1\nb 1\nnew 1\n")
                return original(cmd, **kw)
            self.run_command.side_effect = changed
            return "yes"

        with patch("builtins.input", side_effect=confirm):
            self.assertEqual(self.invoke("-poi", self.list_file("a\n")), 1)
        self.assert_no_mutations()
        self.assertIn("changed", self.stderr.getvalue().lower())

    def test_failed_mark_stops_orphans(self):
        self.simulate()
        original = self.run_command.side_effect
        def run(args, **kw):
            if "-D" in args:
                raise subprocess.CalledProcessError(2, args)
            return original(args, **kw)
        self.run_command.side_effect = run
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-poi", self.list_file("a d\n")), 1)
        commands = [c.args[0] for c in self.run_command.call_args_list]
        self.assertFalse(any("-R" in cmd for cmd in commands))
        self.assertFalse(any("-S" in cmd for cmd in commands))

    def test_failed_cleanup_stops_install(self):
        self.simulate()
        original = self.run_command.side_effect
        def run(args, **kw):
            if "-R" in args:
                raise subprocess.CalledProcessError(2, args)
            return original(args, **kw)
        self.run_command.side_effect = run
        with patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-oi", self.list_file("a d")), 1)
        self.assertFalse(any("-S" in c.args[0] for c in self.run_command.call_args_list))

    def test_pacman_no_orphans(self):
        self.run_command.side_effect = lambda args, **kw: self.complete(args, 1)
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertTrue(pipac.remove_orphans("sudo pacman", set()))
        self.assertFalse(any("-R" in c.args[0] for c in self.run_command.call_args_list))

    def test_pacman_orphan_query_error(self):
        self.run_command.side_effect = lambda args, **kw: self.complete(args, 1, stderr="database error")
        with self.assertRaises(RuntimeError):
            pipac.remove_orphans("sudo pacman", set())

    def test_protected_orphans_and_helpers(self):
        for pm in ("yay", "paru", "sudo pacman"):
            with self.subTest(pm=pm):
                self.run_command.reset_mock()
                explicit, deps = {"a"}, {"libxml2-legacy", "keep"}
                def run(args, **kw):
                    if args[1:] == ["-Qe"]:
                        return self.complete(args, stdout="a 1\n")
                    if args[1:] == ["-Qd"]:
                        return self.complete(args, int(not deps), stdout="".join(n+" 1\n" for n in sorted(deps)))
                    if args == ["pacman", "-Qdtq"]:
                        return self.complete(args, int(not deps), stdout="".join(n+"\n" for n in sorted(deps)))
                    self.assertEqual(args, ["sudo", "pacman", "-R", "--noconfirm", "libxml2-legacy"])
                    self.assertTrue(kw["check"])
                    deps.remove("libxml2-legacy")
                    return self.complete(args)
                self.run_command.side_effect = run
                with patch("builtins.input", return_value="y") as consent:
                    self.assertTrue(pipac.remove_orphans(pm, {"keep"}))
                consent.assert_called_once()
                self.assertEqual(deps, {"keep"})

    def test_only_protected_no_prompt(self):
        self.simulate()
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertTrue(pipac.remove_orphans("yay", {"c"}))
        self.assert_no_mutations()

    def test_declared_optional_survives_standalone_o(self):
        self.simulate()
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertEqual(self.invoke("-o", self.list_file("a &c")), 0)
        self.assert_no_mutations()

    def test_declared_regular_but_dependency_survives_o(self):
        self.simulate()
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertEqual(self.invoke("-o", self.list_file("a c")), 0)
        self.assert_no_mutations()

    def test_iterative_orphans(self):
        for answers, expected, remaining in ((["y", "y"], True, {"keep"}), (["y", "n"], False, {"parent", "keep"}), (["n"], False, {"leaf", "parent", "keep"})):
            with self.subTest(answers=answers):
                self.run_command.reset_mock()
                deps = {"leaf", "parent", "keep"}
                removed = []
                def run(args, **kw):
                    if args == ["yay", "-Qe"]:
                        return self.complete(args, stdout="a 1\n")
                    if args == ["yay", "-Qd"]:
                        return self.complete(args, stdout="".join(n+" 1\n" for n in sorted(deps)))
                    if args == ["pacman", "-Qdtq"]:
                        names = {"keep"} | ({"leaf"} if "leaf" in deps else {"parent"} & deps)
                        return self.complete(args, stdout="".join(n+"\n" for n in sorted(names)))
                    self.assertEqual(args[:4], ["sudo", "pacman", "-R", "--noconfirm"])
                    self.assertEqual(args[4:], ["leaf"] if not removed else ["parent"])
                    removed.extend(args[4:])
                    deps.difference_update(args[4:])
                    return self.complete(args)
                self.run_command.side_effect = run
                with patch("builtins.input", side_effect=answers) as consent:
                    self.assertIs(pipac.remove_orphans("yay", {"keep"}), expected)
                self.assertEqual(consent.call_count, len(answers))
                self.assertEqual(deps, remaining)

    def test_cleanup_rejects_unexpected_postcondition(self):
        for change in ("none", "extra removal", "addition", "reason change"):
            with self.subTest(change=change):
                explicit, deps = {"a"}, {"x", "keep"}
                def run(args, **kw):
                    if args == ["yay", "-Qe"]:
                        return self.complete(args, int(not explicit), stdout="".join(n+" 1\n" for n in sorted(explicit)))
                    if args == ["yay", "-Qd"]:
                        return self.complete(args, int(not deps), stdout="".join(n+" 1\n" for n in sorted(deps)))
                    if args == ["pacman", "-Qdtq"]:
                        return self.complete(args, stdout="x\n")
                    self.assertEqual(args, ["sudo", "pacman", "-R", "--noconfirm", "x"])
                    if change != "none":
                        deps.remove("x")
                    if change == "extra removal":
                        deps.remove("keep")
                    if change == "addition":
                        deps.add("new")
                    if change == "reason change":
                        deps.remove("keep")
                        explicit.add("keep")
                    return self.complete(args)
                self.run_command.side_effect = run
                with patch("builtins.input", return_value="y"), self.assertRaises(RuntimeError):
                    pipac.remove_orphans("yay", {"keep"})

    def test_cleanup_rejects_drift_after_consent(self):
        for change in ("orphan", "inventory"):
            with self.subTest(change=change):
                self.simulate()
                original = self.run_command.side_effect
                def consent(*args):
                    def run(cmd, **kw):
                        if change == "orphan" and cmd == ["pacman", "-Qdtq"]:
                            return self.complete(cmd, 1)
                        if change == "inventory" and cmd == ["yay", "-Qe"]:
                            return self.complete(cmd, stdout="a 1\nb 1\nnew 1\n")
                        return original(cmd, **kw)
                    self.run_command.side_effect = run
                    return "y"
                with patch("builtins.input", side_effect=consent), self.assertRaises(RuntimeError):
                    pipac.remove_orphans("yay", set())
                self.assert_no_mutations()

    def test_cleanup_rejects_inconsistent_orphan_inventory(self):
        self.simulate()
        original = self.run_command.side_effect
        self.run_command.side_effect = lambda cmd, **kw: self.complete(cmd, stdout="a\n") if cmd == ["pacman", "-Qdtq"] else original(cmd, **kw)
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")), self.assertRaises(RuntimeError):
            pipac.remove_orphans("yay", set())
        self.assert_no_mutations()

    def test_cleanup_eof_is_error(self):
        self.simulate()
        with patch("builtins.input", side_effect=EOFError):
            self.assertEqual(self.invoke("-o"), 1)
        self.assert_no_mutations()

    def test_install_failure_stops_optional_install(self):
        self.simulate()
        original = self.run_command.side_effect
        def run(args, **kw):
            if "-S" in args:
                raise subprocess.CalledProcessError(2, args)
            return original(args, **kw)
        self.run_command.side_effect = run
        self.assertEqual(self.invoke("-i", self.list_file("a d &e\n")), 1)
        self.assertEqual(sum("-S" in c.args[0] for c in self.run_command.call_args_list), 1)


class InitializationTests(IsolatedTest):
    @contextmanager
    def interactive(self):
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True):
            yield

    def test_init_creates_sorted_list(self):
        self.simulate(explicit="b 1\na 1\n")
        with self.interactive(), patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-n"), 0)
        self.assertEqual((self.root / "pipac" / "packages.txt").read_text(), "a\nb\n")
        self.assertEqual(len(self.run_command.call_args_list), 2)

    def test_init_decline(self):
        self.simulate()
        with self.interactive(), patch("builtins.input", return_value="n"):
            self.assertEqual(self.invoke("-n"), 1)
        self.assertFalse((self.root / "pipac" / "packages.txt").exists())

    def test_redirected_output_still_lists_packages(self):
        self.simulate()
        with patch("builtins.input", side_effect=AssertionError("Unexpected prompt")):
            self.assertEqual(self.invoke("-n"), 1)
        self.assertEqual(set(self.stdout.getvalue().splitlines()), {"a", "b"})
        self.assertFalse((self.root / "pipac" / "packages.txt").exists())

    def test_redirected_input_still_lists_packages(self):
        self.simulate()
        with patch("sys.stdin", io.StringIO()), patch("sys.stdout.isatty", return_value=True), patch("builtins.input", side_effect=AssertionError("Unexpected prompt")):
            self.assertEqual(self.invoke("-n"), 1)
        self.assertEqual(set(self.stdout.getvalue().splitlines()), {"a", "b"})

    def test_existing_file_not_overwritten_with_defaults_disabled(self):
        cfg = self.root / "pipac"
        cfg.mkdir()
        (cfg / "pipac.ini").write_text("[default]\nuse_default_lists=false\n")
        target = cfg / "packages.txt"
        target.write_text("KEEP\n")
        self.simulate()
        with self.interactive(), patch("builtins.input", return_value="y"):
            self.assertEqual(self.invoke("-n"), 1)
        self.assertEqual(target.read_text(), "KEEP\n")

    def test_version_without_side_effects(self):
        with patch("cli.load_config", side_effect=AssertionError("Unexpected config load")):
            self.assertEqual(self.invoke("--version"), 0)
        self.assertEqual(self.stdout.getvalue(), "pipac 0.3.0\n")
        self.assertFalse((self.root / "pipac").exists())
        self.run_command.assert_not_called()

    def test_short_version_not_reserved(self):
        self.assertEqual(self.invoke("-v"), 2)
        self.run_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
