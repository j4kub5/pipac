import subprocess
import sys
import unittest
from pathlib import Path


class EntrypointTests(unittest.TestCase):
    def test_module_entrypoint(self):
        root = Path(__file__).resolve().parent
        result = subprocess.run([sys.executable, str(root / "src"), "--version"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "pipac 0.2.5\n")
