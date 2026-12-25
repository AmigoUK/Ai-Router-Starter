import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from routing import load_config


class Configuration(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        self.data = {"providers": {"a": {"left": 80, "elapsed": 70},
                                   "b": {"left": 60, "elapsed": 50}},
                     "roles": {"code": ["a"], "review": ["a", "b"], "design": ["b"]}}

    def run_cli(self, *args):
        self.path.write_text(json.dumps(self.data))
        return subprocess.run([sys.executable, "-B", "routing.py", "--config", str(self.path), *args],
                              text=True, capture_output=True)

    def test_custom_role(self):
        result = self.run_cli("--role", "design")
        self.assertEqual(result.returncode, 0)
        self.assertIn("'b'", result.stdout)

    def test_no_self_review(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0)
        self.assertIn("'author'", result.stdout)
        self.assertEqual(self.run_cli("--author", "b").returncode, 1)

    def test_limits(self):
        self.data["providers"]["b"]["minimum"] = {"review": 61}
        self.assertEqual(self.run_cli().returncode, 1)
        self.data["providers"]["b"]["minimum"]["review"] = 60
        self.assertEqual(self.run_cli().returncode, 0)

    def test_invalid(self):
        for value in [110, -1, False, None, float("nan")]:
            self.data["providers"]["a"]["left"] = value
            self.assertEqual(self.run_cli().returncode, 2)

    def test_blocked(self):
        self.data["blocked"] = ["a"]
        self.assertEqual(self.run_cli().returncode, 1)
        self.data["blocked"] = ["unknown"]
        self.assertEqual(self.run_cli().returncode, 2)

    def test_duplicate(self):
        self.path.write_text('{"a":1,"a":2}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            load_config(self.path)

    def test_default(self):
        result = subprocess.check_output([sys.executable, "-B", "routing.py"], text=True)
        self.assertIn("('zai', 41.0, 'selected')", result)
        self.assertIn("('gemini', 35.6, 'selected')", result)
