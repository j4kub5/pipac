import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


class ZipappTests(unittest.TestCase):
    def test_build_and_run(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            source = temp / "project"
            shutil.copytree(root / "src", source / "src")
            shutil.copyfile(root / "build.py", source / "build.py")
            cache = source / "src" / "__pycache__"
            cache.mkdir(exist_ok=True)
            (cache / "stale.pyc").write_bytes(b"stale")
            (source / "src" / ".secret").write_text("not shipped")
            archive = temp / "pipac"
            env = {**os.environ, "XDG_CONFIG_HOME": str(temp / "config"), "HOME": str(temp)}
            build = subprocess.run([sys.executable, str(source / "build.py"), str(archive)],
                                   cwd=temp, env=env, capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            self.assertTrue(os.access(archive, os.X_OK))
            for command in ([sys.executable, str(archive)], [str(archive)]):
                result = subprocess.run(command + ["--version"], cwd=temp, env=env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "pipac 0.3.0\n")
            help_result = subprocess.run([str(archive), "--help"], cwd=temp, env=env,
                                         capture_output=True, text=True)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            self.assertIn("--backend", help_result.stdout)
            self.assertFalse((temp / "config").exists())
            with zipfile.ZipFile(archive) as packed:
                members = set(packed.namelist())
                self.assertTrue({"__main__.py", "cli.py", "config.py", "lists.py",
                                 "backends/pac.py", "backends/fp.py", "backends/uv.py"} <= members)
                self.assertFalse(any("__pycache__" in name or ".secret" in name or name.endswith(".pyc")
                                     for name in members))
