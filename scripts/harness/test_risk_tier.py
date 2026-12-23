#!/usr/bin/env python3
"""Tests for risk_tier.py (ADR 0002 decisions 1, 2, 4). Run: python3 scripts/harness/test_risk_tier.py

Each rule has a red case and a green case; the CLI is driven end to end in a real git repo with a template checkout.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import risk_tier as rt  # noqa: E402

CFG = rt.parse_config("")


def f(path, added=1, removed=0):
    return {"path": path, "added": added, "removed": removed}


def tier(files, **kw):
    return rt.classify(files, CFG, **kw)["tier"]


class Tiers(unittest.TestCase):
    def test_gate_and_state_paths_are_high(self):
        for p in (".github/workflows/ci.yml", "scripts/harness/hook.py", ".claude/settings.json", "lefthook.yml",
                  ".golangci.yml", "Makefile", "migrations/0005_x.sql", "terraform/20-apps/main.tf",
                  ".gremlins.yaml", "internal/architecture/fitness_test.go"):
            self.assertEqual(tier([f(p)]), "high", p)

    def test_docs_guides_and_test_only_are_low(self):
        for p in ("README.md", "docs/docs/x.mdx", ".claude/rules/rest-api.md", "internal/domain/x_test.go",
                  "features/stow.feature", "contracts/pinned.json", "system/v1.2.0/openapi.yaml"):
            self.assertEqual(tier([f(p)]), "low", p)

    def test_everything_else_is_medium(self):
        for p in ("internal/domain/stock/stock.go", "internal/adapters/outbound/kafka/relay.go", "go.mod",
                  "charts/x/values.yaml", "apis/openapi.yaml"):
            self.assertEqual(tier([f(p)]), "medium", p)

    def test_the_highest_file_sets_the_tier(self):
        self.assertEqual(tier([f("README.md"), f("internal/domain/x.go"), f("Makefile")]), "high")
        self.assertEqual(tier([f("README.md"), f("internal/domain/x.go")]), "medium")

    def test_size_over_the_limit_is_high_but_generated_files_do_not_count(self):
        self.assertEqual(tier([f("internal/domain/x.go", 900, 200)]), "high")
        self.assertEqual(tier([f("internal/domain/x.go", 100), f("docs/docs/api/big.api.mdx", 5000),
                               f("go.sum", 3000)]), "medium")

    def test_breaking_contract_is_high_only_when_spec_breaking_says_so(self):
        spec = [f("apis/asyncapi.yaml", 3, 3)]
        self.assertEqual(tier(spec, spec_breaking="fail"), "high")
        self.assertEqual(tier(spec, spec_breaking="pass"), "medium")
        self.assertEqual(tier(spec, spec_breaking="unknown"), "medium")

    def test_sync_downgrade_needs_byte_identity_with_the_template(self):
        files = [f("scripts/harness/hook.py")]
        same = rt.classify(files, CFG, {"scripts/harness/hook.py": b"x"}, {"scripts/harness/hook.py": b"x"})
        self.assertEqual(same["tier"], "low")
        edited = rt.classify(files, CFG, {"scripts/harness/hook.py": b"x"}, {"scripts/harness/hook.py": b"x+weaker"})
        self.assertEqual(edited["tier"], "high")
        absent = rt.classify(files, CFG, {}, {"scripts/harness/hook.py": b"x"})
        self.assertEqual(absent["tier"], "high")

    def test_empty_diff_is_low(self):
        self.assertEqual(tier([]), "low")


class Config(unittest.TestCase):
    def test_overrides_and_defaults(self):
        cfg = rt.parse_config('# c\nhigh:\n  - "billing/**"   # money\nmax_changed_lines: 50\nenforce_approval: true\n'
                              'approvers:\n  - alice\n')
        self.assertEqual(cfg["high"], ["billing/**"])
        self.assertEqual(cfg["max_changed_lines"], 50)
        self.assertIs(cfg["enforce_approval"], True)
        self.assertEqual(cfg["approvers"], ["alice"])
        self.assertIn("**/*.md", cfg["low"])  # untouched keys keep their defaults
        self.assertEqual(rt.classify([f("billing/x.go")], cfg)["tier"], "high")

    def test_glob_semantics(self):
        self.assertTrue(rt.matches("a/b/c.md", ["**/*.md"]))
        self.assertTrue(rt.matches("c.md", ["**/*.md"]))
        self.assertFalse(rt.matches("a/c.mdx", ["**/*.md"]))
        self.assertTrue(rt.matches(".github/workflows/x/y.yml", [".github/workflows/**"]))
        self.assertFalse(rt.matches("src/Makefile.bak", ["Makefile"]))


GOOD = """## Intent
Reservations expire after the configured TTL, proven by `TestReservationExpires`.
## Ruled out
- a cron sweep: needs a second writer to the table
## Gates run
- `make check-all` exit 0
- `make integration` exit 0
## Test changes
tests added: 2
assertions changed: 0
## Tier
risk:medium
"""


class Packet(unittest.TestCase):
    def test_complete_packet_is_clean(self):
        self.assertEqual(rt.check_packet(GOOD), [])

    def test_empty_body_has_four_findings(self):
        self.assertEqual(len(rt.check_packet("")), 4)

    def test_intent_must_name_a_test(self):
        body = GOOD.replace("proven by `TestReservationExpires`", "and it works")
        self.assertTrue(any("names no test" in m for m in rt.check_packet(body)))
        self.assertEqual(rt.check_packet(GOOD.replace("`TestReservationExpires`", "`features/reservation_expiry.feature`")), [])
        self.assertEqual(rt.check_packet(GOOD.replace("`TestReservationExpires`", "`scripts/harness/test_risk_tier.py`")), [])

    def test_a_failing_gate_is_a_finding(self):
        body = GOOD.replace("`make integration` exit 0", "`make integration` exit 2")
        self.assertTrue(any("non-zero" in m for m in rt.check_packet(body)))

    def test_html_comment_placeholders_do_not_count_as_content(self):
        body = GOOD.replace("- a cron sweep: needs a second writer to the table", "<!-- list the options you dropped -->")
        self.assertTrue(any("Ruled out" in m for m in rt.check_packet(body)))

    def test_test_changes_needs_both_numbers(self):
        body = GOOD.replace("assertions changed: 0\n", "")
        self.assertTrue(any("Test changes" in m for m in rt.check_packet(body)))

    def test_exemptions(self):
        self.assertFalse(rt.packet_required("low", "claudioed", "develop"))
        self.assertFalse(rt.packet_required("high", "dependabot[bot]", "develop"))
        self.assertFalse(rt.packet_required("high", "claudioed", "main"))
        self.assertTrue(rt.packet_required("medium", "claudioed", "develop"))


def review(user, state, sha, at):
    return {"user": {"login": user}, "state": state, "commit_id": sha, "submitted_at": at}


class Approval(unittest.TestCase):
    def test_approval_on_the_current_head(self):
        self.assertEqual(rt.approval([review("claudioed", "APPROVED", "abc", "1")], "abc", ["claudioed"]), "claudioed")

    def test_approval_on_an_older_head_does_not_count(self):
        self.assertIsNone(rt.approval([review("claudioed", "APPROVED", "old", "1")], "new", ["claudioed"]))

    def test_someone_else_does_not_count(self):
        self.assertIsNone(rt.approval([review("agent-bot", "APPROVED", "abc", "1")], "abc", ["claudioed"]))

    def test_a_later_changes_requested_cancels_it(self):
        rs = [review("claudioed", "APPROVED", "abc", "1"), review("claudioed", "CHANGES_REQUESTED", "abc", "2")]
        self.assertIsNone(rt.approval(rs, "abc", ["claudioed"]))

    def test_comments_do_not_cancel_an_approval(self):
        rs = [review("claudioed", "APPROVED", "abc", "1"), review("claudioed", "COMMENTED", "abc", "2")]
        self.assertEqual(rt.approval(rs, "abc", ["claudioed"]), "claudioed")


def git(d, *a):
    subprocess.run(["git", "-C", d, "-c", "user.email=t@t", "-c", "user.name=t", *a], check=True, capture_output=True)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="risk-")
        self.t = tempfile.mkdtemp(prefix="risk-tpl-")
        git(self.d, "init", "-q", "-b", "develop")
        os.makedirs(os.path.join(self.d, "scripts/harness"))
        os.makedirs(os.path.join(self.t, "scripts/harness"))
        self.w("scripts/harness/hook.py", "v1")
        git(self.d, "add", ".")
        git(self.d, "commit", "-q", "-m", "base")
        git(self.d, "switch", "-q", "-c", "feature/x")

    def w(self, rel, text, root=None):
        with open(os.path.join(root or self.d, rel), "w") as fh:
            fh.write(text)

    def run_cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(HERE, "risk_tier.py"), "--base", "develop", "--json", *args],
                           cwd=self.d, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def commit(self):
        git(self.d, "add", ".")
        git(self.d, "commit", "-q", "-m", "change")

    def test_a_sync_pr_is_low_and_a_hand_edit_of_the_same_file_is_high(self):
        self.w("scripts/harness/hook.py", "v2")
        self.w("scripts/harness/hook.py", "v2", root=self.t)
        self.commit()
        self.assertEqual(self.run_cli("--template", self.t)["tier"], "low")
        self.w("scripts/harness/hook.py", "v2 and weaker")
        self.commit()
        self.assertEqual(self.run_cli("--template", self.t)["tier"], "high")

    def test_medium_pr_without_a_packet_has_findings_with_one_it_has_none(self):
        self.w("internal.go", "package x\n")
        self.commit()
        r = self.run_cli("--author", "claudioed")
        self.assertEqual(r["tier"], "medium")
        self.assertEqual(len(r["findings"]), 4)
        body = os.path.join(self.t, "body.md")
        self.w("body.md", GOOD, root=self.t)
        self.assertEqual(self.run_cli("--author", "claudioed", "--body-file", body)["findings"], [])

    def test_high_pr_approval_is_advisory_until_enforced(self):
        self.w("Makefile", "all:\n")
        self.commit()
        head = subprocess.run(["git", "-C", self.d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        body = os.path.join(self.t, "body.md")
        self.w("body.md", GOOD, root=self.t)
        r = self.run_cli("--author", "claudioed", "--body-file", body, "--head-sha", head)
        self.assertEqual((r["tier"], r["findings"]), ("high", []))
        self.assertTrue(any("advisory" in x for x in r["reasons"]))
        cfg = os.path.join(self.t, "cfg.yml")
        self.w("cfg.yml", "enforce_approval: true\n", root=self.t)
        r = self.run_cli("--author", "claudioed", "--body-file", body, "--head-sha", head, "--config", cfg)
        self.assertTrue(any("APPROVED review" in x for x in r["findings"]))
        rev = os.path.join(self.t, "rev.json")
        self.w("rev.json", json.dumps([review("claudioed", "APPROVED", head, "1")]), root=self.t)
        r = self.run_cli("--author", "claudioed", "--body-file", body, "--head-sha", head, "--config", cfg,
                         "--reviews-json", rev)
        self.assertEqual((r["findings"], r["approver"]), ([], "claudioed"))


if __name__ == "__main__":
    unittest.main()
