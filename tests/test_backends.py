import subprocess
import sys
import unittest
from unittest.mock import patch



def complete(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class FlatpakTests(unittest.TestCase):
    def setUp(self):
        from backends import fp
        self.fp = fp
        mock = patch("backends.fp.subprocess.run", side_effect=AssertionError("unexpected command"))
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def test_inventory_scope(self):
        self.run.side_effect = lambda *a, **k: complete("Ref\norg.a.B/x86_64/stable\napp/org.a.B/x86_64/beta\n")
        self.assertEqual(self.fp.inventory("system"),
                         {"org.a.B": {"app/org.a.B/x86_64/stable", "app/org.a.B/x86_64/beta"}})
        self.assertEqual(self.run.call_args.args[0], ["flatpak", "list", "--app", "--system", "--columns=ref:full"])

    def test_user_scope(self):
        self.run.side_effect = lambda *a, **k: complete()
        self.assertEqual(self.fp.inventory("user"), {})
        self.assertIn("--user", self.run.call_args.args[0])
        self.assertNotIn("--system", self.run.call_args.args[0])

    def test_malformed_refs(self):
        for output in ("org.a.B\n", "app/org.a.B/x86_64/\n", "org.a.B/x86_64/stable…\n",
                       "runtime/org.a.B/x86_64/stable\n", "garbage\n"):
            with self.subTest(output=output), self.assertRaises((ValueError, RuntimeError)):
                self.run.side_effect = lambda *a, **k: complete(output)
                self.fp.inventory("system")

    def test_nonzero_query(self):
        self.run.side_effect = lambda *a, **k: complete(stderr="query error", code=2)
        with self.assertRaises(RuntimeError):
            self.fp.inventory("system")

    def test_remote_missing(self):
        self.run.side_effect = lambda *a, **k: complete(stderr="remote not found", code=1)
        with self.assertRaises(RuntimeError):
            self.fp.resolve_missing("user", "flathub", {"org.a.B"})

    def test_ambiguous_remote(self):
        self.run.side_effect = lambda *a, **k: complete("org.a.B/x86_64/stable\norg.a.B/x86_64/beta\n")
        with self.assertRaises(RuntimeError):
            self.fp.resolve_missing("system", "flathub", {"org.a.B"})

    def test_exact_remote_ref(self):
        self.run.side_effect = lambda *a, **k: complete("org.a.B/x86_64/stable\norg.a.C/x86_64/stable\n")
        self.assertEqual(self.fp.resolve_missing("system", "flathub", {"org.a.B"}),
                         {"org.a.B": "app/org.a.B/x86_64/stable"})
        self.assertIn("flathub", self.run.call_args.args[0])

    def test_exact_uninstall(self):
        ref = "app/org.a.B/x86_64/stable"
        with patch.object(self.fp, "inventory", side_effect=[{"org.a.B": {ref}}, {}]):
            self.run.side_effect = lambda *a, **k: complete()
            self.assertEqual(self.fp.uninstall("user", {ref}), {})
        cmd = self.run.call_args.args[0]
        self.assertEqual(cmd, ["flatpak", "uninstall", "--user", "--app", "--assumeyes", ref])
        self.assertNotIn("--delete-data", cmd)

    def test_install_returns_verified_inventory(self):
        ref = "app/org.a.B/x86_64/stable"
        installed = {"org.a.B": {ref}}
        self.run.side_effect = lambda *a, **k: complete()
        with patch.object(self.fp, "inventory", return_value=installed) as inventory:
            self.assertEqual(self.fp.install("system", "flathub", {ref}), installed)
        inventory.assert_called_once_with("system")

    def test_cancelled_uninstall(self):
        ref = "app/org.a.B/x86_64/stable"
        with patch.object(self.fp, "inventory", return_value={"org.a.B": {ref}}):
            self.run.side_effect = lambda *a, **k: complete()
            with self.assertRaises(RuntimeError):
                self.fp.uninstall("system", {ref})

    def test_cancelled_install(self):
        ref = "app/org.a.B/x86_64/stable"
        with patch.object(self.fp, "inventory", return_value={}):
            self.run.side_effect = lambda *a, **k: complete()
            with self.assertRaises(RuntimeError):
                self.fp.install("system", "flathub", {ref})

    def simulate_unused(self, scope, runtimes, remove):
        apps = {"app/org.a.B/x86_64/stable"}
        commands = []
        def run(args, **kw):
            self.assertIn(f"--{scope}", args)
            self.assertNotIn("--system" if scope == "user" else "--user", args)
            if args[1] == "uninstall":
                commands.append(args)
                self.assertEqual(args, ["flatpak", "uninstall", f"--{scope}", "--unused"])
                self.assertEqual(kw, {"check": True})
                code = remove(apps, runtimes)
                if code:
                    raise subprocess.CalledProcessError(code, args)
                return complete()
            if "--runtime" in args:
                self.assertIn("--all", args)
                self.assertIn("--columns=ref:full", args)
                return complete("\n".join(sorted(runtimes)))
            self.assertIn("--app", args)
            return complete("\n".join(sorted(apps)))
        self.run.side_effect = run
        return commands

    def test_native_unused_no_pipac_prompt_or_bindings(self):
        for scope in ("user", "system"):
            with self.subTest(scope=scope):
                ref = "runtime/org.a.Platform/x86_64/stable"
                runtimes = {ref}
                commands = self.simulate_unused(scope, runtimes, lambda apps, refs: 0)
                with patch.dict(sys.modules, {"gi": None}), patch("builtins.input", side_effect=AssertionError("unexpected PiPac prompt")):
                    self.fp.remove_unused(scope)
                self.assertEqual(len(commands), 1)
                self.assertEqual(runtimes, {ref})

    def test_native_unused_accepts_related_runtime_removal(self):
        keep = "runtime/org.a.Platform/x86_64/stable"
        sdk = "runtime/org.a.Sdk/x86_64/stable"
        codecs = "runtime/org.freedesktop.Platform.codecs-extra/x86_64/25.08-extra"
        runtimes = {keep, sdk, codecs}
        def remove(apps, refs):
            refs.difference_update({sdk, codecs})
            return 0
        commands = self.simulate_unused("system", runtimes, remove)
        with patch.dict(sys.modules, {"gi": None}), patch("builtins.input", side_effect=AssertionError("unexpected PiPac prompt")):
            self.fp.remove_unused("system")
        self.assertEqual(runtimes, {keep})
        self.assertEqual(len(commands), 1)

    def test_native_unused_nonzero_aborts_without_retry(self):
        for code in (1, 2):
            with self.subTest(code=code):
                commands = self.simulate_unused("system", set(), lambda apps, refs: code)
                with patch.dict(sys.modules, {"gi": None}), self.assertRaises(subprocess.CalledProcessError) as error:
                    self.fp.remove_unused("system")
                self.assertEqual(error.exception.returncode, code)
                self.assertEqual(len(commands), 1)

    def test_native_unused_rejects_inventory_changes(self):
        for change in ("app removal", "app addition", "runtime addition"):
            with self.subTest(change=change):
                def remove(apps, refs):
                    if change == "app removal":
                        apps.clear()
                    elif change == "app addition":
                        apps.add("app/org.a.New/x86_64/stable")
                    else:
                        refs.add("runtime/org.a.New/x86_64/stable")
                    return 0
                commands = self.simulate_unused("system", set(), remove)
                with patch.dict(sys.modules, {"gi": None}), self.assertRaisesRegex(RuntimeError, "inventory"):
                    self.fp.remove_unused("system")
                self.assertEqual(len(commands), 1)

    def test_native_unused_postquery_failure_stops(self):
        commands = self.simulate_unused("system", set(), lambda apps, refs: 0)
        original = self.run.side_effect
        def run(args, **kw):
            if commands and args[1] == "list":
                return complete(stderr="query failed", code=1)
            return original(args, **kw)
        self.run.side_effect = run
        with patch.dict(sys.modules, {"gi": None}), self.assertRaisesRegex(RuntimeError, "query failed"):
            self.fp.remove_unused("system")
        self.assertEqual(len(commands), 1)


class UVTests(unittest.TestCase):
    def setUp(self):
        from backends import uv
        self.uv = uv
        mock = patch("backends.uv.subprocess.run", side_effect=AssertionError("unexpected command"))
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def test_tool_names_not_entrypoints(self):
        self.run.side_effect = lambda *a, **k: complete("httpie v3.2.4\n- http\n- https\nruff v0.14.0\n- ruff\nMy_Tool v1.0\n- alias\n")
        self.assertEqual(self.uv.inventory(), {"httpie", "ruff", "my-tool"})
        self.assertEqual(self.run.call_args.args[0][:3], ["uv", "tool", "list"])

    def test_empty(self):
        for result in (complete(), complete(stderr="No tools installed\n")):
            self.run.side_effect = lambda *a, **k: result
            self.assertEqual(self.uv.inventory(), set())

    def test_invalid_inventory(self):
        for output, stderr in (("- entry\n", ""), ("ruff\n", ""), ("ruff v1\nunknown output\n", ""),
                               ("ruff v1\n", "warning: corrupt receipt"), ("my-tool v1\nmy_tool v2\n", "")):
            with self.subTest(output=output, stderr=stderr), self.assertRaises((ValueError, RuntimeError)):
                self.run.side_effect = lambda *a, **k: complete(output, stderr)
                self.uv.inventory()

    def test_query_failure(self):
        self.run.side_effect = lambda *a, **k: complete(stderr="error", code=1)
        with self.assertRaises(RuntimeError):
            self.uv.inventory()

    def test_install(self):
        self.run.side_effect = lambda *a, **k: complete()
        with patch.object(self.uv, "inventory", return_value={"ruff"}):
            self.assertEqual(self.uv.install("ruff"), {"ruff"})
        self.assertEqual(self.run.call_args.args[0], ["uv", "tool", "install", "ruff"])

    def test_uninstall(self):
        self.run.side_effect = lambda *a, **k: complete()
        with patch.object(self.uv, "inventory", return_value=set()):
            self.assertEqual(self.uv.uninstall("ruff"), set())
        self.assertEqual(self.run.call_args.args[0], ["uv", "tool", "uninstall", "ruff"])

    def test_false_success(self):
        self.run.side_effect = lambda *a, **k: complete()
        with patch.object(self.uv, "inventory", return_value=set()), self.assertRaises(RuntimeError):
            self.uv.install("ruff")
        with patch.object(self.uv, "inventory", return_value={"ruff"}), self.assertRaises(RuntimeError):
            self.uv.uninstall("ruff")
