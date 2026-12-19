#!/usr/bin/env python3
"""sync_managed.py: open ONE PR into a repo's develop that byte-copies the template-managed files it has drifted on.

    python3 tools/sync_managed.py <repo> [--org IQVO] [--repos-root ~/warehouse-systems] [--dry-run]

Drift = exactly what `scripts/harness-health.py` reports in its sync column (it imports `managed_drift`), so the two
cannot disagree. Writes through the GitHub contents API (no checkout is modified), on branch `harness/sync-managed`.
Never merges, never pushes develop/main. Prints `NOT PUSHED: <reason>` and exits 1 when it does nothing.
The weekly harness-health cron runs it one repo at a time for every repo with drift.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRANCH = "harness/sync-managed"


def sh(cmd: list[str], inp: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, input=inp, check=False)


def load_health():
    spec = importlib.util.spec_from_file_location("harness_health", HERE.parent / "scripts" / "harness-health.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["harness_health"] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--org", default="IQVO")
    ap.add_argument("--repos-root", default=str(Path.home() / "warehouse-systems"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    root = Path(a.repos_root) / a.repo
    if not (root / ".git").exists():
        print(f"NOT PUSHED: {root} is not a git checkout")
        return 1
    sh(["git", "-C", str(root), "fetch", "-q", "origin", "develop"])
    if sh(["git", "-C", str(root), "rev-parse", "-q", "--verify", "origin/develop"]).returncode:
        print(f"NOT PUSHED: {a.repo} has no origin/develop (main-based repos are synced by hand)")
        return 1
    h = load_health()
    files = set(sh(["git", "-C", str(root), "ls-tree", "-r", "--name-only", "origin/develop"]).stdout.splitlines())
    drift = [d.removesuffix(" (missing)") for d in h.managed_drift(root, files)]
    if not drift:
        print(f"NOT PUSHED: {a.repo} has no managed-file drift")
        return 1
    existing = sh(["gh", "pr", "list", "-R", f"{a.org}/{a.repo}", "--head", BRANCH, "--state", "open",
                   "--json", "number", "-q", ".[0].number"]).stdout.strip()
    if existing:
        print(f"NOT PUSHED: {a.repo} already has open PR #{existing} on {BRANCH}")
        return 1
    print(f"{a.repo}: {len(drift)} drifted: {', '.join(drift)}")
    if a.dry_run:
        return 0
    sha = sh(["gh", "api", f"repos/{a.org}/{a.repo}/git/ref/heads/develop", "-q", ".object.sha"]).stdout.strip()
    r = sh(["gh", "api", f"repos/{a.org}/{a.repo}/git/refs", "-f", f"ref=refs/heads/{BRANCH}", "-f", f"sha={sha}"])
    if r.returncode and "already exists" in r.stderr:
        # A merged earlier sync leaves the branch behind (no open PR, or we would have stopped above). Stacking new
        # commits on that old tip makes the PR conflict with develop (INCIDENTS.md, ci.yml...): restart it at develop.
        r = sh(["gh", "api", "-X", "PATCH", f"repos/{a.org}/{a.repo}/git/refs/heads/{BRANCH}",
                "-f", f"sha={sha}", "-F", "force=true"])
    if r.returncode:
        print(f"NOT PUSHED: cannot create or reset {BRANCH}: {r.stderr.strip()[:160]}")
        return 1
    for rel in drift:
        content = (HERE.parent / rel).read_bytes()
        cur = sh(["gh", "api", f"repos/{a.org}/{a.repo}/contents/{rel}?ref={BRANCH}", "-q", ".sha"]).stdout.strip()
        body = {"message": f"chore(harness): sync managed file {rel} from the template",
                "content": base64.b64encode(content).decode(), "branch": BRANCH}
        if cur:
            body["sha"] = cur
        r = sh(["gh", "api", "-X", "PUT", f"repos/{a.org}/{a.repo}/contents/{rel}", "--input", "-"], json.dumps(body))
        if r.returncode:
            print(f"NOT PUSHED: {rel}: {r.stderr.strip()[:160]}")
            return 1
    pr = sh(["gh", "pr", "create", "-R", f"{a.org}/{a.repo}", "--base", "develop", "--head", BRANCH,
             "--title", "chore(harness): sync template-managed files",
             "--body", "Byte copies of the template's managed files (drift as reported by harness-health):\n\n"
                       + "\n".join(f"- `{d}`" for d in drift) + "\n\nOpened by tools/sync_managed.py; CI decides the merge."])
    print(pr.stdout.strip() or f"NOT PUSHED: PR create failed: {pr.stderr.strip()[:160]}")
    return 0 if pr.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
