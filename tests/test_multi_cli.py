import io
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

import cli
import lists
from backends import fp, uv


def ref(name):
    return f"app/{name}/x86_64/stable"


class MultiCliTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}, clear=False))
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))
        self.errors = stack.enter_context(redirect_stderr(io.StringIO()))
        stack.enter_context(patch("subprocess.run", side_effect=AssertionError("unexpected command")))
        self.which = stack.enter_context(patch("shutil.which", side_effect=lambda name: "/bin/" + name))
        self.manager = stack.enter_context(patch.object(cli, "get_package_manager", return_value="yay"))
        self.explicit, self.deps = {"a", "b"}, {"c"}
        self.apps = {"org.a.B": {ref("org.a.B")}, "org.a.C": {ref("org.a.C")}}
        self.tools = {"ruff", "httpie"}
        self.actions = []
        self.pac_inventory = stack.enter_context(patch.object(
            cli, "get_installed_packages", side_effect=lambda pm: (self.explicit.copy(), self.deps.copy())))
        self.orphan_names = stack.enter_context(patch.object(cli, "orphan_names",
                                                            side_effect=lambda: self.deps.copy()))
        self.mark_reason = stack.enter_context(patch.object(cli, "mark_install_reason", side_effect=self.mark_reason_action))
        self.pac_cleanup = stack.enter_context(patch.object(cli, "remove_orphans", side_effect=self.cleanup))
        self.pac_install = stack.enter_context(patch.object(cli, "install_packages", side_effect=self.install_pac))
        self.fp_inventory = stack.enter_context(patch.object(fp, "inventory", side_effect=self.app_inventory))
        self.resolve = stack.enter_context(patch.object(fp, "resolve_missing", side_effect=self.resolve_refs))
        self.runtime_refs = stack.enter_context(patch.object(fp, "runtime_refs", return_value=set()))
        self.unused_refs = stack.enter_context(patch.object(fp, "unused_refs", create=True, return_value=set()))
        self.fp_uninstall = stack.enter_context(patch.object(fp, "uninstall", side_effect=self.uninstall_apps))
        self.fp_cleanup = stack.enter_context(patch.object(fp, "remove_unused", side_effect=self.cleanup_fp))
        self.fp_install = stack.enter_context(patch.object(fp, "install", side_effect=self.install_apps))
        self.uv_inventory = stack.enter_context(patch.object(uv, "inventory", side_effect=lambda: self.tools.copy()))
        self.uv_uninstall = stack.enter_context(patch.object(uv, "uninstall", side_effect=self.uninstall_tool))
        self.uv_install = stack.enter_context(patch.object(uv, "install", side_effect=self.install_tool))
        self.confirm = stack.enter_context(patch("builtins.input", return_value="yes"))

    def app_inventory(self, scope):
        return {name: refs.copy() for name, refs in self.apps.items()}

    def resolve_refs(self, scope, remote, names):
        self.actions.append(("resolve", sorted(names)))
        return {name: ref(name) for name in names}

    def mark_reason_action(self, pm, names, *, explicit, expected_state):
        if explicit:
            self.mark_e(pm, names)
        else:
            self.mark_d(pm, names)

    def mark_e(self, pm, names):
        self.actions.append(("explicit", sorted(names)))
        self.deps -= names
        self.explicit |= names

    def mark_d(self, pm, names):
        self.actions.append(("deps", sorted(names)))
        self.explicit -= names
        self.deps |= names

    def cleanup(self, pm, protected):
        self.actions.append(("pac cleanup", pm))
        self.deps.intersection_update(protected)
        return True

    def install_pac(self, pm, names, as_deps=False):
        self.actions.append(("pac install deps" if as_deps else "pac install", sorted(names)))
        (self.deps if as_deps else self.explicit).update(names)

    def uninstall_apps(self, scope, refs):
        self.actions.append(("fp remove", sorted(refs)))
        self.apps = {n: values - refs for n, values in self.apps.items() if values - refs}
        return self.app_inventory(scope)

    def cleanup_fp(self, scope):
        self.actions.append(("fp cleanup", scope))
        return True

    def install_apps(self, scope, remote, refs):
        self.actions.append(("fp install", sorted(refs)))
        for value in refs:
            self.apps.setdefault(value.split("/")[1], set()).add(value)
        return self.app_inventory(scope)

    def uninstall_tool(self, name):
        self.actions.append(("uv remove", name))
        self.tools.remove(name)
        return self.tools.copy()

    def install_tool(self, name):
        self.actions.append(("uv install", name))
        self.tools.add(name)
        return self.tools.copy()

    def invoke(self, flags, content=None):
        args = flags.split()
        if content is not None:
            path = self.root / "custom.txt"
            path.write_text(content, encoding="utf-8")
            args.append(str(path))
        try:
            return cli.main(args) or 0
        except SystemExit as exc:
            return exc.code

    def test_auto_prune_fp_only(self):
        self.assertEqual(self.invoke("-p", "fp:org.a.B"), 0)
        self.pac_inventory.assert_not_called()
        self.assertEqual(self.actions, [])
        self.assertIn("org.a.C", self.errors.getvalue() + self.output.getvalue())

    def test_full_mixed_phases(self):
        self.assertEqual(self.invoke("-poi", "a d &c fp:org.a.B fp:org.a.D uv:ruff uv:black"), 0)
        self.assertEqual([x[0] for x in self.actions],
                         ["resolve", "deps", "pac cleanup", "fp remove", "fp cleanup",
                          "uv remove", "pac install", "fp install", "uv install"])
        self.assertEqual(self.explicit, {"a", "d"})
        self.assertEqual(self.deps, {"c"})
        self.assertEqual(set(self.apps), {"org.a.B", "org.a.D"})
        self.assertEqual(self.tools, {"ruff", "black"})

    def test_missing_explicit_new_backend_reports_error_without_partial_output(self):
        self.which.side_effect = lambda name: None if name == "uv" else "/bin/" + name
        self.assertEqual(self.invoke("-n --backend pac,uv", "a"), 1)
        self.assertEqual(self.output.getvalue(), "")
        self.assertIn("uv", self.errors.getvalue().lower())

    def test_flatpak_runtime_preflight_failure_stops_arch_mutations(self):
        self.runtime_refs.side_effect = RuntimeError("runtime query failed")
        self.assertEqual(self.invoke("-po", "a fp:org.a.B"), 1)
        self.assertEqual(self.actions, [])
        self.assertIn("runtime query failed", self.errors.getvalue())

    def test_flatpak_unused_preflight_failure_stops_arch_mutations(self):
        self.unused_refs.side_effect = RuntimeError("libflatpak unavailable")
        self.assertEqual(self.invoke("-poi", "a d fp:org.a.B"), 1)
        self.assertEqual([x for x in self.actions if x[0] != "resolve"], [])
        self.assertIn("libflatpak unavailable", self.errors.getvalue())

    def test_unused_api_not_needed_without_flatpak_cleanup(self):
        self.unused_refs.side_effect = RuntimeError("libflatpak unavailable")
        self.assertEqual(self.invoke("-po --backend pac", "a b"), 0)
        self.unused_refs.assert_not_called()
        self.assertEqual(self.invoke("-i --backend fp", "fp:org.a.B"), 0)
        self.unused_refs.assert_not_called()

    def test_arch_final_check_keeps_previously_present_optional(self):
        def install(pm, names, as_deps=False):
            self.install_pac(pm, names, as_deps)
            if as_deps:
                self.explicit.discard("b")
        self.pac_install.side_effect = install
        self.assertEqual(self.invoke("-i --backend pac", "a &b &d"), 1)
        self.assertIn("verify", self.errors.getvalue().lower())

    def test_uv_final_check_keeps_previously_present_tool(self):
        def install(name):
            self.install_tool(name)
            self.tools.discard("ruff")
            return self.tools.copy()
        self.uv_install.side_effect = install
        self.assertEqual(self.invoke("-i --backend uv", "uv:ruff uv:black"), 1)
        self.assertIn("verify", self.errors.getvalue().lower())

    def test_prune_does_not_demote_explicit_optional_duplicate(self):
        self.assertEqual(self.invoke("-p --backend pac", "&a a b"), 0)
        self.assertEqual(self.explicit, {"a", "b"})
        self.assertEqual(self.deps, {"c"})
        self.assertEqual(self.actions, [])

    def test_duplicate_declaration_does_not_report_installed_package_as_new(self):
        self.assertEqual(self.invoke("-n --backend pac", "a &pac:a"), 1)
        self.assertEqual(self.output.getvalue(), "b\n")
        self.assertEqual(self.errors.getvalue(), "")
        self.assertEqual(self.actions, [])

    def test_missing_manager_preflight(self):
        self.which.side_effect = lambda name: None if name == "uv" else "/bin/" + name
        self.assertEqual(self.invoke("-po", "a uv:ruff"), 1)
        self.assertEqual(self.actions, [])

    def test_missing_remote_preflight(self):
        self.resolve.side_effect = RuntimeError("no remote")
        self.assertEqual(self.invoke("-poi", "a fp:org.a.D"), 1)
        self.assertEqual(self.actions, [])

    def test_ambiguous_fp_before_mutation(self):
        self.apps["org.a.C"].add("app/org.a.C/x86_64/beta")
        self.assertEqual(self.invoke("-po", "a fp:org.a.B"), 1)
        self.assertEqual(self.actions, [])

    def test_no_reinstall_different_origin(self):
        self.assertEqual(self.invoke("-i --backend fp", "fp:org.a.B"), 0)
        self.assertEqual(self.actions, [])

    def test_new_precedence_and_optional(self):
        self.assertEqual(self.invoke("-ni", "&a fp:org.a.B uv:ruff"), 1)
        self.assertEqual(self.output.getvalue(), "b\nfp:org.a.C\nuv:httpie\n")
        self.assertEqual(self.actions, [])

    def test_no_new_no_blank_line(self):
        self.assertEqual(self.invoke("-n", "a b fp:org.a.B fp:org.a.C uv:ruff uv:httpie"), 1)
        self.assertEqual(self.output.getvalue(), "")

    def test_requery_after_prune_and_no_double_mark(self):
        self.assertEqual(self.invoke("-poi --backend pac", "a c &b"), 0)
        self.assertEqual(self.actions, [("explicit", ["c"]), ("deps", ["b"]),
                                       ("pac cleanup", "yay")])
        self.assertEqual(self.explicit, {"a", "c"})
        self.assertEqual(self.deps, {"b"})

    def test_arch_refusal_continues_mixed_install(self):
        self.pac_cleanup.side_effect = lambda pm, protected: False
        self.assertEqual(self.invoke("-poi", "a d &c fp:org.a.B uv:ruff uv:black"), 0)
        self.assertEqual(self.explicit, {"a", "d"})
        self.assertEqual(self.deps, {"b", "c"})
        self.assertEqual(set(self.apps), {"org.a.B"})
        self.assertEqual(self.tools, {"ruff", "black"})
        self.assertNotIn("Verified Arch orphan cleanup", self.errors.getvalue())

    def test_arch_cleanup_error_stops_mixed(self):
        self.pac_cleanup.side_effect = RuntimeError("cleanup failed")
        self.assertEqual(self.invoke("-poi", "a b d fp:org.a.B uv:ruff uv:black"), 1)
        self.assertEqual(self.actions, [])

    def test_install_present_optional_no_write(self):
        self.assertEqual(self.invoke("-i --backend pac", "a &b &c"), 0)
        self.assertEqual(self.actions, [])

    def test_native_cancel_zero(self):
        self.mark_reason.side_effect = lambda pm, names, *, explicit, expected_state: None
        self.assertEqual(self.invoke("-poi --backend pac", "a d"), 1)
        self.assertEqual(self.actions, [])

    def test_postcondition_query_failure(self):
        def mark(pm, names, *, explicit, expected_state):
            self.mark_reason_action(pm, names, explicit=explicit, expected_state=expected_state)
            self.pac_inventory.side_effect = RuntimeError("query failed")
        self.mark_reason.side_effect = mark
        self.assertEqual(self.invoke("-poi --backend pac", "a d"), 1)
        self.assertEqual(self.actions, [("deps", ["b"])])

    def test_drift_before_delete(self):
        original = self.app_inventory("system")
        changed = dict(original, **{"org.a.D": {ref("org.a.D")}})
        self.fp_inventory.side_effect = [original, changed]
        self.assertEqual(self.invoke("-po --backend fp", "fp:org.a.B"), 1)
        self.fp_uninstall.assert_not_called()

    def test_fp_verified_snapshot_must_match_planned_removal(self):
        def remove(scope, refs):
            self.uninstall_apps(scope, refs)
            return {"org.a.D": {ref("org.a.D")}}
        self.fp_uninstall.side_effect = remove
        self.assertEqual(self.invoke("-po --backend fp", "fp:org.a.B"), 1)
        self.fp_cleanup.assert_not_called()

    def test_uv_verified_snapshot_must_match_planned_removal(self):
        def remove(name):
            self.uninstall_tool(name)
            return {"unexpected"}
        self.uv_uninstall.side_effect = remove
        self.assertEqual(self.invoke("-poi --backend uv", "uv:ruff uv:black"), 1)
        self.uv_install.assert_not_called()

    def test_fp_drift_after_confirmation(self):
        original = self.app_inventory("system")
        changed = dict(original, **{"org.a.D": {ref("org.a.D")}})
        self.fp_inventory.side_effect = [original, original, changed]
        self.assertEqual(self.invoke("-po --backend fp", "fp:org.a.B"), 1)
        self.fp_uninstall.assert_not_called()

    def test_uv_drift_after_confirmation(self):
        original = self.tools.copy()
        self.uv_inventory.side_effect = [original, original, original | {"new"}]
        self.assertEqual(self.invoke("-po --backend uv", "uv:ruff"), 1)
        self.uv_uninstall.assert_not_called()

    def test_unused_refusal_continues(self):
        self.fp_cleanup.side_effect = lambda scope: False
        self.assertEqual(self.invoke("-poi", "a b fp:org.a.B fp:org.a.C uv:ruff uv:black"), 0)
        self.assertEqual(self.tools, {"ruff", "black"})
        self.assertIn(("uv remove", "httpie"), self.actions)
        self.assertIn(("uv install", "black"), self.actions)
        self.assertNotIn("Verified Flatpak unused cleanup", self.errors.getvalue())

    def test_decline_fp_apps_still_offers_runtime_cleanup_and_uv(self):
        self.confirm.side_effect = ["n", "y"]
        self.assertEqual(self.invoke("-po --backend fp,uv", "fp:org.a.B uv:ruff"), 0)
        self.assertEqual(set(self.apps), {"org.a.B", "org.a.C"})
        self.assertEqual(self.tools, {"ruff"})
        self.assertEqual(self.actions, [("fp cleanup", "system"), ("uv remove", "httpie")])
        self.assertNotIn("Verified Flatpak app removal", self.errors.getvalue())

    def test_decline_uv_removal_continues_install(self):
        self.confirm.return_value = "n"
        self.assertEqual(self.invoke("-poi --backend uv", "uv:ruff uv:black"), 0)
        self.assertEqual(self.tools, {"ruff", "httpie", "black"})
        self.assertEqual(self.actions, [("uv install", "black")])

    def test_all_removal_refusals_exit_zero(self):
        self.pac_cleanup.side_effect = lambda pm, protected: False
        self.fp_cleanup.side_effect = lambda scope: False
        self.confirm.return_value = "n"
        self.assertEqual(self.invoke("-po", "a b fp:org.a.B uv:ruff"), 0)
        self.assertEqual(self.actions, [])
        self.assertEqual(self.deps, {"c"})
        self.assertEqual(set(self.apps), {"org.a.B", "org.a.C"})
        self.assertEqual(self.tools, {"ruff", "httpie"})
        self.assertNotIn("Verified", self.errors.getvalue())

    def test_mixed_decline_then_failure_returns_one(self):
        self.confirm.side_effect = ["n", "y"]
        self.uv_uninstall.side_effect = RuntimeError("uninstall failed")
        self.assertEqual(self.invoke("-poi --backend fp,uv", "fp:org.a.B uv:ruff uv:black"), 1)
        self.assertEqual(self.actions, [("fp cleanup", "system")])
        self.assertIn("uninstall failed", self.errors.getvalue())

    def test_removal_confirmation_eof_stops(self):
        self.confirm.side_effect = EOFError
        self.assertEqual(self.invoke("-poi --backend fp,uv", "fp:org.a.B uv:ruff uv:black"), 1)
        self.assertEqual(self.actions, [])

    def test_init_filtered(self):
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True):
            self.assertEqual(self.invoke("-n --backend uv"), 0)
        self.assertEqual((self.root / "pipac" / "packages.txt").read_text(), "uv:httpie\nuv:ruff\n")
        self.assertEqual(self.actions, [])

    def test_init_all(self):
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True):
            self.assertEqual(self.invoke("-n"), 0)
        self.assertEqual((self.root / "pipac" / "packages.txt").read_text(),
                         "a\nb\nfp:org.a.B\nfp:org.a.C\nuv:httpie\nuv:ruff\n")


    def test_unreadable_config_stops(self):
        directory = self.root / "pipac"
        directory.mkdir()
        (directory / "pipac.ini").mkdir()
        self.assertEqual(self.invoke("-po", "a fp:org.a.B"), 1)
        self.manager.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_broken_config_symlink_stops(self):
        directory = self.root / "pipac"
        directory.mkdir()
        (directory / "pipac.ini").symlink_to(directory / "missing.ini")
        self.assertEqual(self.invoke("-po", "a fp:org.a.B"), 1)
        self.manager.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_inaccessible_default_list_stops(self):
        directory = self.root / "pipac"
        directory.mkdir()
        inaccessible = directory / "packages.txt"
        inaccessible.write_text("b\n")
        (directory / "packages.org").write_text("a\n")
        stat = os.stat
        lstat = os.lstat

        def guard(operation, path, *args, **kwargs):
            if os.fspath(path) == str(inaccessible):
                raise PermissionError("inaccessible list")
            return operation(path, *args, **kwargs)

        with patch("config.os.stat", side_effect=lambda *a, **k: guard(stat, *a, **k)), \
                patch("config.os.lstat", side_effect=lambda *a, **k: guard(lstat, *a, **k)):
            self.assertEqual(self.invoke("-po"), 1)
        self.manager.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_broken_default_list_symlink_stops(self):
        directory = self.root / "pipac"
        directory.mkdir()
        (directory / "packages.txt").symlink_to(directory / "missing.txt")
        (directory / "packages.org").write_text("a\n")
        self.assertEqual(self.invoke("-po"), 1)
        self.manager.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_missing_configured_list_stops(self):
        directory = self.root / "pipac"
        directory.mkdir()
        (directory / "packages.org").write_text("a\n")
        (directory / "pipac.ini").write_text("[lists]\nmissing=" + str(directory / "missing.txt") + "\n")
        self.assertEqual(self.invoke("-po"), 1)
        self.manager.assert_not_called()
        self.assertEqual(self.actions, [])

class AtomicListTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "packages.txt"
        mock = patch("builtins.input", return_value="yes")
        mock.start()
        self.addCleanup(mock.stop)

    def test_concurrent_creation(self):
        def race(source, target):
            Path(target).write_text("KEEP\n")
            raise FileExistsError(target)
        with patch("lists.os.link", side_effect=race), self.assertRaises(FileExistsError):
            lists.initialize_package_list(str(self.target), ["a", "uv:ruff"])
        self.assertEqual(self.target.read_text(), "KEEP\n")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_write_failure(self):
        with patch("lists.os.fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            lists.initialize_package_list(str(self.target), ["a"])
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_publish_failure(self):
        with patch("lists.os.link", side_effect=OSError("link unsupported")), self.assertRaises(OSError):
            lists.initialize_package_list(str(self.target), ["a"])
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.target.parent.iterdir()), [])
