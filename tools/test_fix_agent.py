#!/usr/bin/env python3
"""Self-test of tools/fix_agent.py: --dry-run writes nothing to GitHub or git. Run from the template root:
  python3 tools/test_fix_agent.py
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import fix_agent

ISSUE = {"number": 7, "title": "weekly `mutation` failed", "labels": [{"name": "harness:red"}]}
READ_ONLY = (["gh", "issue", "view"],)


def run_fix(dry: bool, attempts: int) -> tuple[dict, list[list[str]]]:
    """Runs fix() with every subprocess recorded instead of executed."""
    calls: list[list[str]] = []

    def fake_sh(cmd, *_, **__):
        calls.append(cmd)
        out = ""
        if cmd[:3] == ["gh", "issue", "view"]:
            out = '{"comments": [%s]}' % ",".join(['{"body": "%s"}' % fix_agent.MARK] * attempts)
        return subprocess.CompletedProcess(cmd, 0, out, "")

    with mock.patch.object(fix_agent, "sh", fake_sh):
        result = fix_agent.fix("demo", ISSUE, "model", dry, 2)
    return result, calls


class DryRun(unittest.TestCase):
    def test_exhausted_issue_is_reported_but_not_labelled(self):
        result, calls = run_fix(dry=True, attempts=2)
        self.assertEqual([c for c in calls if c[:3] not in READ_ONLY], [])
        self.assertEqual((result["status"], result["would_label"]), ("dry-run", "needs-human"))

    def test_fresh_issue_only_reads(self):
        result, calls = run_fix(dry=True, attempts=0)
        self.assertEqual([c for c in calls if c[:3] not in READ_ONLY], [])
        self.assertEqual(result["status"], "dry-run")
        self.assertIn("would_use", result)

    def test_real_run_still_labels_an_exhausted_issue(self):
        result, calls = run_fix(dry=False, attempts=2)
        self.assertIn(["gh", "issue", "edit", "7", "-R", f"{fix_agent.ORG}/demo", "--add-label", "needs-human"], calls)
        self.assertEqual(result["status"], "needs-human")


if __name__ == "__main__":
    unittest.main()
