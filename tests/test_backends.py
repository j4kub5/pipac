import subprocess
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

    def test_unused_refusal(self):
        self.run.side_effect = lambda *a, **k: complete()
        with patch("builtins.input", return_value="n"):
            self.assertIs(self.fp.remove_unused("system"), False)
        self.assertFalse(any(c.args[0][1] == "uninstall" for c in self.run.call_args_list))

    def test_unused_inventory_drift_during_consent(self):
        for changed in ("apps", "runtimes"):
            with self.subTest(changed=changed):
                self.run.reset_mock()
                self.run.side_effect = lambda *a, **k: complete()
                drifted = False
                def run(args, **kw):
                    if args[1] == "uninstall":
                        self.fail("cleanup after inventory drift")
                    if drifted and ((changed == "apps" and "--app" in args) or
                                    (changed == "runtimes" and "--runtime" in args)):
                        return complete("org.a.B/x86_64/stable\n")
                    return complete()
                self.run.side_effect = run
                def consent(*args):
                    nonlocal drifted
                    drifted = True
                    return "y"
                with patch("builtins.input", side_effect=consent), self.assertRaises(RuntimeError):
                    self.fp.remove_unused("system")
                self.assertFalse(any(c.args[0][1] == "uninstall" for c in self.run.call_args_list))

    def test_unused_scope(self):
        with patch("builtins.input", return_value="yes"):
            def run(args, **kw):
                if args[:2] == ["flatpak", "uninstall"]:
                    return complete("Nothing unused to uninstall\n")
                if args[:2] == ["flatpak", "list"]:
                    return complete()
                raise AssertionError(args)
            self.run.side_effect = run
            self.assertIs(self.fp.remove_unused("user"), True)
        commands = [c.args[0] for c in self.run.call_args_list]
        self.assertIn(["flatpak", "uninstall", "--user", "--unused", "--assumeyes"], commands)
        self.assertTrue(all("--system" not in cmd for cmd in commands))

    def test_cleanup_rechecks_until_native_noop_with_retained_runtimes(self):
        required = "org.a.Platform/x86_64/stable"
        unused = "org.a.Sdk/x86_64/stable"
        extension = "org.a.Sdk.Locale/x86_64/stable"
        runtimes = {required, unused, extension}
        mutations = []
        def run(args, **kw):
            if args[:2] == ["flatpak", "uninstall"]:
                mutations.append(args)
                if len(mutations) == 1:
                    runtimes.remove(unused)
                elif len(mutations) == 2:
                    runtimes.remove(extension)
                else:
                    return complete("Nothing unused to uninstall\n")
                return complete("Uninstall complete.\n")
            if "--runtime" in args:
                return complete("\n".join(sorted(runtimes)))
            return complete("org.a.B/x86_64/stable\n")
        self.run.side_effect = run
        with patch("builtins.input", return_value="yes") as consent:
            self.assertIs(self.fp.remove_unused("system"), True)
        consent.assert_called_once()
        self.assertEqual(runtimes, {required})
        self.assertEqual(len(mutations), 3)
        self.assertTrue(all(cmd == ["flatpak", "uninstall", "--system", "--unused", "--assumeyes"]
                            for cmd in mutations))

    def test_runtime_inventory_includes_extensions_and_full_refs(self):
        def run(args, **kw):
            if args[:2] == ["flatpak", "uninstall"]:
                return complete("Nothing unused to uninstall\n")
            if "--runtime" in args:
                if "--all" not in args or "--columns=ref:full" not in args:
                    return complete(stderr="incomplete inventory options", code=1)
                return complete("org.a.Platform.Locale/x86_64/stable\n")
            return complete("org.a.B/x86_64/stable\n")
        self.run.side_effect = run
        with patch("builtins.input", return_value="yes"):
            self.fp.remove_unused("user")

    def test_cleanup_rejects_noop_with_changed_runtimes(self):
        runtimes = {"org.a.Platform/x86_64/stable"}
        def run(args, **kw):
            if args[:2] == ["flatpak", "uninstall"]:
                runtimes.clear()
                return complete("Nothing unused to uninstall\n")
            if "--runtime" in args:
                return complete("\n".join(runtimes))
            return complete()
        self.run.side_effect = run
        with patch("builtins.input", return_value="yes"), self.assertRaises(RuntimeError):
            self.fp.remove_unused("system")

    def test_cleanup_does_not_retry_after_native_error(self):
        self.run.side_effect = lambda *a, **k: (
            complete(stderr="denied", code=1) if a[0][1] == "uninstall" else complete())
        with patch("builtins.input", return_value="yes"), self.assertRaises(RuntimeError):
            self.fp.remove_unused("system")
        self.assertEqual(sum(c.args[0][1] == "uninstall" for c in self.run.call_args_list), 1)

    def test_uncertain_cleanup_stops(self):
        with patch("builtins.input", return_value="yes"):
            def run(args, **kw):
                if args[:2] == ["flatpak", "uninstall"]:
                    return complete("Uninstall complete.\n")
                if "--runtime" in args:
                    return complete("org.a.Platform/x86_64/stable\n")
                return complete()
            self.run.side_effect = run
            with self.assertRaisesRegex(RuntimeError, "verify"):
                self.fp.remove_unused("system")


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
