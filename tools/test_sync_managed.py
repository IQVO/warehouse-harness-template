"""sync_managed.py refuses (NOT PUSHED, exit 1) instead of inventing drift; harness-health --all discovers develop repos."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYNC = HERE / "sync_managed.py"
HEALTH = HERE.parent / "scripts" / "harness-health.py"


def git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


class SyncManaged(unittest.TestCase):
    def test_missing_checkout_is_not_pushed(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(SYNC), "ghost", "--repos-root", d, "--dry-run"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("NOT PUSHED", r.stdout)

    def test_repo_without_origin_develop_is_not_pushed(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "r").mkdir()
            git("init", "-q", cwd=Path(d) / "r")
            r = subprocess.run([sys.executable, str(SYNC), "r", "--repos-root", d, "--dry-run"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("no origin/develop", r.stdout)

    def test_discover_repos_keeps_only_develop_repos(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("hh", HEALTH)
        hh = importlib.util.module_from_spec(spec)
        sys.modules["hh"] = hh
        spec.loader.exec_module(hh)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for n, develop in (("a", True), ("b", False), (".hidden", True)):
                (root / n).mkdir()
                git("init", "-q", cwd=root / n)
                git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x", cwd=root / n)
                if develop:
                    git("update-ref", "refs/remotes/origin/develop", "HEAD", cwd=root / n)
            (root / "plain").mkdir()
            self.assertEqual(hh.discover_repos(root), ["a"])


if __name__ == "__main__":
    unittest.main()
