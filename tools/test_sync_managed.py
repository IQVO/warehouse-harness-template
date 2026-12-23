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

    def test_stale_branch_from_a_merged_sync_is_reset_to_develop(self):
        """A merged sync leaves harness/sync-managed behind. Stacking new commits on that old tip made 40 sync PRs
        conflict with develop (2026-12-19): the branch must be force-reset to develop's tip first."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "r").mkdir()
            git("init", "-q", cwd=root / "r")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x", cwd=root / "r")
            git("update-ref", "refs/remotes/origin/develop", "HEAD", cwd=root / "r")
            log = root / "gh.log"
            fake = root / "bin"
            fake.mkdir()
            (fake / "gh").write_text(
                "#!/usr/bin/env bash\n"
                f'echo "$*" >> "{log}"\n'
                'case "$*" in\n'
                '  "pr list"*) exit 0;;\n'
                '  *"git/ref/heads/develop"*) echo DEVELOPSHA;;\n'
                '  *"-X PATCH"*) exit 0;;\n'
                '  *"git/refs"*) echo "Reference already exists" >&2; exit 1;;\n'
                '  *"-X PUT"*) cat > /dev/null;;\n'
                '  "pr create"*) echo https://github.com/IQVO/r/pull/1;;\n'
                'esac\n')
            (fake / "gh").chmod(0o755)
            env = {**__import__("os").environ, "PATH": f"{fake}:{__import__('os').environ['PATH']}"}
            r = subprocess.run([sys.executable, str(SYNC), "r", "--repos-root", d], capture_output=True, text=True, env=env)
            calls = log.read_text()
            self.assertIn("-X PATCH repos/IQVO/r/git/refs/heads/harness/sync-managed", calls, r.stdout + r.stderr)
            self.assertIn("sha=DEVELOPSHA", calls)
            self.assertIn("force=true", calls)
            self.assertLess(calls.index("-X PATCH"), calls.index("-X PUT"), "reset the branch BEFORE writing files")
            self.assertIn("pull/1", r.stdout)


if __name__ == "__main__":
    unittest.main()
