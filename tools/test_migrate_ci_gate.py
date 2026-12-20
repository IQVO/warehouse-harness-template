#!/usr/bin/env python3
"""Tests for tools/migrate_ci_gate.py. Run: python3 tools/test_migrate_ci_gate.py"""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import migrate_ci_gate as m  # noqa: E402

CI = textwrap.dedent("""\
    name: CI
    on:
      push:
        branches: [main, develop]
      pull_request:
        branches: [main, develop]
      schedule:
        - cron: "0 6 * * 1"   # weekly
      workflow_dispatch: {}

    permissions:
      contents: read

    jobs:
      # ============================================================
      # CLASSIFICATION: LINTERS
      # ============================================================
      lint:
        runs-on: ubuntu-latest
        steps:
          - run: true

      # Agent-guide sensor.
      # ADVISORY (continue-on-error) until the guides are clean; then flip to blocking.
      guide-lint:
        runs-on: ubuntu-latest
        continue-on-error: true
        steps:
          - run: python3 scripts/harness/test_red_issue.py

      # The complexity gate.
      # ============================================================
      # CLASSIFICATION: LINTERS (complexity)
      # ============================================================
      complexity:
        runs-on: ubuntu-latest
        steps:
          - run: true

      helm-lint:
        runs-on: ubuntu-latest
        if: github.event_name == 'pull_request'
        steps:
          - run: true

      mutation:
        runs-on: ubuntu-latest
        if: github.event_name == 'workflow_dispatch' || github.event_name == 'schedule'
        steps:
          - run: gremlins unleash ./internal/domain

      drift:
        runs-on: ubuntu-latest
        if: github.event_name == 'workflow_dispatch' || github.event_name == 'schedule'
        steps:
          - run: true

      docker-publish:
        runs-on: ubuntu-latest
        needs: [lint, complexity]
        if: github.event_name == 'push' && github.ref == 'refs/heads/main'
        steps:
          - run: true

      release:
        runs-on: ubuntu-latest
        needs:
          - docker-publish
        if: github.event_name == 'push' && github.ref == 'refs/heads/main'
        steps:
          - run: true
    """)


def ids(text):
    return [j for j, _ in m.split(text)[1]]


class Migrate(unittest.TestCase):
    def setUp(self):
        self.new, self.sched, self.notes = m.migrate(CI, pinned_test=True)

    def test_gate_needs_every_job_that_is_not_publish_or_scheduled(self):
        blk = dict(m.split(self.new)[1])["ci-gate"]
        self.assertEqual(m.needs_of(blk)[2], ["lint", "guide-lint", "complexity", "helm-lint"])

    def test_publish_jobs_wait_for_the_gate_and_release_rides_on_publish(self):
        jobs = dict(m.split(self.new)[1])
        self.assertEqual(m.needs_of(jobs["docker-publish"])[2], ["ci-gate"])
        self.assertEqual(m.needs_of(jobs["release"])[2], ["docker-publish"])

    def test_gate_sits_right_above_the_first_publish_job(self):
        order = ids(self.new)
        self.assertEqual(order[order.index("docker-publish") - 1], "ci-gate")

    def test_scheduled_jobs_move_with_cron_and_lose_their_schedule_guard(self):
        self.assertNotIn("mutation", ids(self.new))
        self.assertNotIn("drift", ids(self.new))
        self.assertNotIn("schedule:", self.new)
        self.assertIn('cron: "0 6 * * 1"', self.sched)
        self.assertIn("workflow_dispatch", self.sched)
        self.assertIn("gremlins unleash", self.sched)
        self.assertNotIn("github.event_name == 'schedule'", self.sched.split("jobs:")[1])

    def test_guide_lint_turns_blocking_and_runs_the_pinned_consumers_test(self):
        blk = "\n".join(dict(m.split(self.new)[1])["guide-lint"])
        self.assertNotIn("continue-on-error", blk)
        self.assertIn("BLOCKING", blk)
        self.assertIn("test_pinned_consumers.py", blk)

    def test_keep_advisory_is_honoured(self):
        new, _, _ = m.migrate(CI, guide_blocking=False)
        self.assertIn("continue-on-error: true", new)

    def test_banner_comes_before_its_description(self):
        blk = dict(m.split(self.new)[1])["complexity"]
        self.assertEqual(blk[0].strip(), "# " + "=" * 60)
        self.assertEqual(blk[3].strip(), "# The complexity gate.")

    def test_idempotent(self):
        again, sched2, _ = m.migrate(self.new, pinned_test=True)
        self.assertEqual(again, self.new)
        self.assertIsNone(sched2)

    def test_exclude_keeps_a_red_job_out_of_the_gate(self):
        new, _, _ = m.migrate(CI, ci_gate_exclude=("complexity",))
        self.assertNotIn("complexity", m.needs_of(dict(m.split(new)[1])["ci-gate"])[2])

    def test_a_scheduled_job_with_needs_stays_put(self):
        text = CI.replace("  drift:\n    runs-on: ubuntu-latest\n", "  drift:\n    runs-on: ubuntu-latest\n    needs: [lint]\n")
        self.assertNotEqual(text, CI)
        new, sched, notes = m.migrate(text)
        self.assertIn("drift", ids(new))
        self.assertTrue(any("drift" in n and "stays" in n for n in notes))

    def test_a_pr_only_mutation_job_stays_in_ci_and_joins_the_gate(self):
        # warehouse-console: its StrykerJS PR gate is named `mutation`; moved to scheduled.yml (no pull_request
        # trigger) it was skipped on every run and no PR was mutation-gated.
        pr_if = "    if: github.event_name == 'pull_request'"
        text = CI.replace("  mutation:\n    runs-on: ubuntu-latest\n" + m.SCHEDULE_IF + "\n",
                          "  mutation:\n    runs-on: ubuntu-latest\n" + pr_if + "\n")
        self.assertNotEqual(text, CI)
        new, sched, notes = m.migrate(text)
        self.assertIn("mutation", ids(new))
        self.assertIn("mutation", m.needs_of(dict(m.split(new)[1])["ci-gate"])[2])
        self.assertNotIn("  mutation:", sched or "")
        self.assertIn("  drift:", sched)
        self.assertTrue(any("mutation" in n and "PR-only" in n for n in notes))

    def test_no_scheduled_split(self):
        new, sched, _ = m.migrate(CI, scheduled_split=False)
        self.assertIn("mutation", ids(new))
        self.assertIsNone(sched)

    def test_publish_jobs_get_an_explicit_status_function(self):
        # 2026-12-20 (customer-returns v0.1.14): ci-gate needs PR-only jobs that are skipped on a push; a bare
        # `if:` on docker-publish carries the implicit success(), which saw the skipped ancestor and skipped the
        # publish, the release and the deploy on every push to main.
        jobs = dict(m.split(self.new)[1])
        main = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
        self.assertIn(f"    if: ${{{{ !cancelled() && needs.ci-gate.result == 'success' && {main} }}}}",
                      jobs["docker-publish"])
        self.assertIn(f"    if: ${{{{ !cancelled() && needs.docker-publish.result == 'success' && {main} }}}}",
                      jobs["release"])

    def test_guard_text_touches_only_the_downstream_ifs(self):
        before = self.new.replace(
            "${{ !cancelled() && needs.ci-gate.result == 'success' && ", "").replace(
            "${{ !cancelled() && needs.docker-publish.result == 'success' && ", "").replace(
            "refs/heads/main' }}", "refs/heads/main'")
        self.assertNotEqual(before, self.new)
        self.assertEqual(m.guard_text(before), self.new)
        self.assertEqual(m.guard_text(self.new), self.new)   # idempotent

    def test_guard_keeps_an_or_condition_grouped_and_adds_a_missing_if(self):
        jobs = [["ci-gate", ["  ci-gate:", "    if: always()", "    steps: []"]],
                ["pub", ["  pub:", "    needs: [ci-gate]", "    if: github.ref == 'a' || github.ref == 'b'"]],
                ["deploy", ["  deploy:", "    needs: [pub]", "    steps: []"]],
                ["notify", ["  notify:", "    needs: [pub]", "    if: failure()"]]]
        out = dict(m.guard_jobs(jobs))
        self.assertEqual(out["pub"][2], "    if: ${{ !cancelled() && needs.ci-gate.result == 'success' && "
                                        "(github.ref == 'a' || github.ref == 'b') }}")
        self.assertEqual(out["deploy"][2], "    if: ${{ !cancelled() && needs.pub.result == 'success' }}")
        self.assertEqual(out["notify"][2], "    if: failure()")

    def test_multi_line_if_is_a_shape_error(self):
        with self.assertRaises(m.ShapeError):
            m.guard_text("jobs:\n  g:\n    if: always()\n  p:\n    needs: [g]\n    if: >-\n      true\n")

    def test_no_jobs_is_a_shape_error(self):
        with self.assertRaises(m.ShapeError):
            m.migrate("name: CI\non: push\n")


class Cli(unittest.TestCase):
    def test_writes_both_files_and_a_second_run_reports_current(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".github", "workflows"))
            with open(os.path.join(d, ".github", "workflows", "ci.yml"), "w") as f:
                f.write(CI)
            run = lambda *a: subprocess.run([sys.executable, os.path.join(HERE, "migrate_ci_gate.py"), "--repo", d, *a],
                                            capture_output=True, text=True)
            first = run()
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("changed", first.stdout)
            self.assertTrue(os.path.isfile(os.path.join(d, ".github", "workflows", "scheduled.yml")))
            second = run()
            self.assertIn("already current", second.stdout)

    def test_guard_only_rewrites_just_the_status_functions(self):
        new, _, _ = m.migrate(CI)
        bare = new.replace("${{ !cancelled() && needs.ci-gate.result == 'success' && ", "").replace(
            "${{ !cancelled() && needs.docker-publish.result == 'success' && ", "").replace(
            "refs/heads/main' }}", "refs/heads/main'")
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".github", "workflows"))
            path = os.path.join(d, ".github", "workflows", "ci.yml")
            with open(path, "w") as f:
                f.write(bare)
            run = lambda: subprocess.run([sys.executable, os.path.join(HERE, "migrate_ci_gate.py"), "--repo", d,
                                          "--guard-only"], capture_output=True, text=True)
            first = run()
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("changed", first.stdout)
            with open(path) as f:
                self.assertEqual(f.read(), new)
            self.assertFalse(os.path.exists(os.path.join(d, ".github", "workflows", "scheduled.yml")))
            self.assertIn("already current", run().stdout)

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".github", "workflows"))
            path = os.path.join(d, ".github", "workflows", "ci.yml")
            with open(path, "w") as f:
                f.write(CI)
            r = subprocess.run([sys.executable, os.path.join(HERE, "migrate_ci_gate.py"), "--repo", d, "--dry-run"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(path) as f:
                self.assertEqual(f.read(), CI)
            self.assertFalse(os.path.exists(os.path.join(d, ".github", "workflows", "scheduled.yml")))


if __name__ == "__main__":
    unittest.main()
