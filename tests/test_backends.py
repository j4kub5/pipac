import subprocess
import sys
import io
from contextlib import redirect_stderr
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock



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

    def fake_flatpak(self, candidates):
        installation = Mock()
        installation.list_unused_refs.side_effect = lambda *a: [
            SimpleNamespace(format_ref=lambda value=value: value)
            for value in sorted(candidates)]
        api = Mock()
        api.Installation.new_system.return_value = installation
        api.Installation.new_user.return_value = installation
        gi = Mock()
        self.enter_modules = patch.dict(sys.modules, {
            "gi": gi, "gi.repository": SimpleNamespace(
                Flatpak=api, GLib=SimpleNamespace(Error=ValueError))})
        self.enter_modules.start()
        self.addCleanup(self.enter_modules.stop)
        return gi, api, installation

    def cleanup_state(self, runtimes, candidates, remove=None):
        apps = {"app/org.a.B/x86_64/stable"}
        commands = []
        self.fake_flatpak(candidates)
        def run(args, **kw):
            if args[1] == "uninstall":
                commands.append(args)
                if remove:
                    return remove(apps, runtimes, candidates)
                runtimes.difference_update(candidates)
                candidates.clear()
                return complete("Uninstall complete.\n")
            if "--runtime" in args:
                self.assertIn("--all", args)
                self.assertIn("--columns=ref:full", args)
                return complete("\n".join(sorted(runtimes)))
            return complete("\n".join(sorted(apps)))
        self.run.side_effect = run
        return apps, commands

    def test_unused_api_uses_selected_scope(self):
        ref = "runtime/org.a.Sdk/x86_64/stable"
        gi, api, installation = self.fake_flatpak({ref})
        for scope in ("user", "system"):
            with self.subTest(scope=scope):
                self.assertEqual(self.fp.unused_refs(scope), {ref})
        gi.require_version.assert_called_with("Flatpak", "1.0")
        api.Installation.new_user.assert_called_once_with(None)
        api.Installation.new_system.assert_called_once_with(None)
        installation.list_unused_refs.assert_called_with(None, None)
        self.run.assert_not_called()

    def test_missing_gi_is_clear_error(self):
        with patch.dict(sys.modules, {"gi": None}), self.assertRaisesRegex(RuntimeError, "PyGObject"):
            self.fp.unused_refs("system")

    def test_unused_api_failure_is_error(self):
        _, _, installation = self.fake_flatpak(set())
        installation.list_unused_refs.side_effect = ValueError("metadata broken")
        with self.assertRaisesRegex(RuntimeError, "metadata broken"):
            self.fp.unused_refs("system")

    def test_unused_api_rejects_non_runtime_ref(self):
        self.fake_flatpak({"app/org.a.B/x86_64/stable"})
        with self.assertRaises(RuntimeError):
            self.fp.unused_refs("system")

    def test_no_unused_no_prompt_or_uninstall(self):
        _, commands = self.cleanup_state({"runtime/org.a.Platform/x86_64/stable"}, set())
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")):
            self.assertIs(self.fp.remove_unused("system"), True)
        self.assertEqual(commands, [])

    def test_unused_refusal(self):
        ref = "runtime/org.a.Sdk/x86_64/stable"
        runtimes = {ref}
        _, commands = self.cleanup_state(runtimes, {ref})
        out = io.StringIO()
        with redirect_stderr(out), patch("builtins.input", return_value="n"):
            self.assertIs(self.fp.remove_unused("system"), False)
        self.assertIn(ref, out.getvalue())
        self.assertEqual(commands, [])
        self.assertEqual(runtimes, {ref})

    def test_unused_inventory_drift_during_consent(self):
        for changed in ("apps", "runtimes", "candidates"):
            with self.subTest(changed=changed):
                ref = "runtime/org.a.Sdk/x86_64/stable"
                runtimes, candidates = {ref}, {ref}
                apps, commands = self.cleanup_state(runtimes, candidates)
                def consent(*args):
                    if changed == "apps":
                        apps.add("app/org.a.C/x86_64/stable")
                    elif changed == "runtimes":
                        runtimes.add("runtime/org.a.Platform/x86_64/stable")
                    else:
                        candidates.clear()
                    return "y"
                with patch("builtins.input", side_effect=consent), self.assertRaises(RuntimeError):
                    self.fp.remove_unused("system")
                self.assertEqual(commands, [])

    def test_unused_scope_and_exact_candidates(self):
        required = "runtime/org.a.Platform/x86_64/stable"
        unused = "runtime/org.a.Sdk/x86_64/stable"
        extension = "runtime/org.a.Sdk.Locale/x86_64/stable"
        runtimes = {required, unused, extension}
        _, commands = self.cleanup_state(runtimes, {unused, extension})
        out = io.StringIO()
        with redirect_stderr(out), patch("builtins.input", return_value="yes") as consent:
            self.assertIs(self.fp.remove_unused("user"), True)
        self.assertEqual(commands, [["flatpak", "uninstall", "--user", "--unused", "--assumeyes"]])
        self.assertEqual(runtimes, {required})
        self.assertIn(unused, out.getvalue())
        self.assertIn(extension, out.getvalue())
        self.assertNotIn(required, out.getvalue())
        consent.assert_called_once()

    def test_new_candidates_require_separate_consent(self):
        first = "runtime/org.a.Sdk/x86_64/stable"
        second = "runtime/org.a.Sdk.Locale/x86_64/stable"
        for answer in ("y", "n"):
            with self.subTest(answer=answer):
                runtimes = {first, second}
                def remove(apps, runtimes, candidates):
                    runtimes.difference_update(candidates)
                    candidates.clear()
                    if second in runtimes:
                        candidates.add(second)
                    return complete("Uninstall complete.\n")
                _, commands = self.cleanup_state(runtimes, {first}, remove)
                with patch("builtins.input", side_effect=["y", answer]) as consent:
                    self.assertIs(self.fp.remove_unused("system"), answer == "y")
                self.assertEqual(consent.call_count, 2)
                self.assertEqual(len(commands), 2 if answer == "y" else 1)
                self.assertEqual(runtimes, set() if answer == "y" else {second})

    def test_cleanup_rejects_inconsistent_candidate_inventory(self):
        _, commands = self.cleanup_state(set(), {"runtime/org.a.Sdk/x86_64/stable"})
        with patch("builtins.input", side_effect=AssertionError("unexpected prompt")), self.assertRaises(RuntimeError):
            self.fp.remove_unused("system")
        self.assertEqual(commands, [])

    def test_cleanup_rejects_unexpected_changes(self):
        for change in ("extra removal", "addition", "app removal", "noop", "contradictory noop", "native error"):
            with self.subTest(change=change):
                ref = "runtime/org.a.Sdk/x86_64/stable"
                required = "runtime/org.a.Platform/x86_64/stable"
                runtimes = {ref, required}
                def remove(apps, runtimes, candidates):
                    if change == "native error":
                        return complete(stderr="denied", code=1)
                    if change == "noop":
                        return complete("Nothing unused to uninstall\n")
                    runtimes.remove(ref)
                    candidates.clear()
                    if change == "extra removal":
                        runtimes.remove(required)
                    if change == "addition":
                        runtimes.add("runtime/org.a.New/x86_64/stable")
                    if change == "app removal":
                        apps.clear()
                    return complete("Nothing unused to uninstall\n" if change == "contradictory noop" else "Uninstall complete.\n")
                _, commands = self.cleanup_state(runtimes, {ref}, remove)
                with patch("builtins.input", return_value="yes"), self.assertRaises(RuntimeError):
                    self.fp.remove_unused("system")
                self.assertEqual(len(commands), 1)

    def test_partial_cleanup_rechecks_and_requires_consent(self):
        first = "runtime/org.a.Sdk/x86_64/stable"
        second = "runtime/org.a.Sdk.Locale/x86_64/stable"
        runtimes = {first, second}
        def remove(apps, runtimes, candidates):
            ref = sorted(candidates)[0]
            runtimes.remove(ref)
            candidates.remove(ref)
            return complete("Uninstall complete.\n")
        _, commands = self.cleanup_state(runtimes, {first, second}, remove)
        with patch("builtins.input", side_effect=["y", "y"]) as consent:
            self.assertTrue(self.fp.remove_unused("system"))
        self.assertEqual(consent.call_count, 2)
        self.assertEqual(len(commands), 2)
        self.assertEqual(runtimes, set())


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
