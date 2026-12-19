#!/usr/bin/env python3
"""Self-test of the sharded fuzz nightly: scripts/fuzz_split.py, scripts/fuzz-smoke.sh --list / FUZZ_TARGETS_FILE
and the shape of .github/workflows/fuzz-nightly.yml.template.

Proves:
  1. the split is deterministic, balanced (sizes differ by at most one), keeps every target exactly once, never
     exceeds --max-per-shard, and is sorted by package so one package's targets stay together;
  2. the GUARD bites: a target dropped from (or duplicated across) the shards, an empty shard, a shard over budget,
     malformed or empty input all exit 1 with `::error::`;
  3. --github-output writes `matrix=<json>` and `shards=<N>` for the plan job;
  4. fuzz-smoke.sh --list prints the `<package> <Target>` lines and fuzzes nothing; FUZZ_TARGETS_FILE runs exactly
     the lines of that file (a fake `go` records the calls);
  5. the workflow template keeps 5m per target, shards with a matrix from the plan job (fail-fast off), uploads the
     crashers per shard, and opens/closes the harness:red issue ONLY in the final `report` job.
Stdlib only. Run from the template root: python3 tools/test_fuzz_split.py
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fuzz_split  # noqa: E402

WF = ROOT / ".github/workflows/fuzz-nightly.yml.template"
SMOKE = ROOT / "scripts/fuzz-smoke.sh"


def targets(n: int, pkgs: int = 5) -> list[tuple[str, str]]:
    return [(f"example.com/svc/internal/p{i % pkgs}", f"FuzzT{i:02d}") for i in range(n)]


def run_main(stdin: str, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc = fuzz_split.main(list(args))
    finally:
        sys.stdin = old
    return rc, out.getvalue(), err.getvalue()


class Split(unittest.TestCase):
    def test_every_target_once_balanced_and_within_budget(self):
        for n in range(1, 60):
            for per in (1, 3, 6):
                ts = targets(n)
                shards = fuzz_split.split(ts, per)
                fuzz_split.check(ts, shards, per)
                flat = [t for c in shards for t in c]
                self.assertEqual(sorted(flat), sorted(ts))
                self.assertEqual(len(shards), -(-n // per))
                sizes = {len(c) for c in shards}
                self.assertLessEqual(max(sizes) - min(sizes), 1)
                self.assertLessEqual(max(sizes), per)

    def test_deterministic_and_grouped_by_package(self):
        ts = targets(26)
        a = fuzz_split.split(ts, 6)
        b = fuzz_split.split(list(reversed(ts)), 6)
        self.assertEqual(a, b)
        self.assertEqual([t for c in a for t in c], sorted(ts))

    def test_fixed_shard_count(self):
        shards = fuzz_split.split(targets(26), 6, shards=4)
        self.assertEqual([len(c) for c in shards], [7, 7, 6, 6])
        self.assertEqual(len(fuzz_split.split(targets(2), 6, shards=4)), 2)  # never an empty shard


class Guard(unittest.TestCase):
    def test_dropped_target_fails_loudly(self):
        ts = targets(13)
        shards = fuzz_split.split(ts, 6)
        dropped = shards[1].pop()
        with self.assertRaisesRegex(ValueError, "not assigned to any shard: " + re.escape(" ".join(dropped))):
            fuzz_split.check(ts, shards, 6)

    def test_duplicate_empty_over_budget_and_unknown_fail(self):
        ts = targets(8)
        shards = fuzz_split.split(ts, 6)
        with self.assertRaisesRegex(ValueError, "more than one shard"):
            fuzz_split.check(ts, [shards[0] + [shards[1][0]], shards[1]], 6)
        with self.assertRaisesRegex(ValueError, "shard 3 is empty"):
            fuzz_split.check(ts, shards + [[]], 6)
        with self.assertRaisesRegex(ValueError, "over the budget"):
            fuzz_split.check(ts, [ts], 6)
        with self.assertRaisesRegex(ValueError, "never listed"):
            fuzz_split.check(ts[:-1], shards, 6)

    def test_main_exits_1_when_the_split_loses_a_target(self):
        real = fuzz_split.split
        fuzz_split.split = lambda t, m, s=None: [c[:-1] if i == 0 else c for i, c in enumerate(real(t, m, s))]
        try:
            rc, _, err = run_main("\n".join(f"{p} {n}" for p, n in targets(9)), "--max-per-shard", "3")
        finally:
            fuzz_split.split = real
        self.assertEqual(rc, 1)
        self.assertIn("::error::fuzz_split: not assigned to any shard", err)

    def test_malformed_empty_and_duplicate_input(self):
        for stdin, want in (("", "no fuzz targets"), ("pkg TestNotFuzz\n", "want `<package> <FuzzTarget>`"),
                            ("pkg FuzzA extra\n", "want"), ("p FuzzA\np FuzzA\n", "listed twice")):
            rc, _, err = run_main(stdin)
            self.assertEqual(rc, 1, stdin)
            self.assertIn(want, err)


class GithubOutput(unittest.TestCase):
    def test_matrix_and_shard_count(self):
        with tempfile.TemporaryDirectory() as d:
            gho = Path(d) / "out"
            rc, out, _ = run_main("\n".join(f"{p} {n}" for p, n in targets(26)) + "\n", "--github-output", str(gho))
            self.assertEqual(rc, 0)
            lines = dict(line.split("=", 1) for line in gho.read_text().splitlines())
            m = json.loads(lines["matrix"])
            self.assertEqual(m, json.loads(out))
            self.assertEqual(lines["shards"], "5")
            self.assertEqual([s["shard"] for s in m["include"]], [1, 2, 3, 4, 5])
            self.assertTrue(all(s["of"] == 5 and s["count"] == len(s["targets"].splitlines()) for s in m["include"]))
            self.assertEqual(sum(s["count"] for s in m["include"]), 26)


FAKE_GO = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_GO_LOG"
if [[ "$1 $2" == "test -list" ]]; then
  printf 'FuzzA\\nFuzzB\\nok  \\texample.com/a\\t0.01s\\n?   \\texample.com/none\\t[no test files]\\nFuzzC\\nok  \\texample.com/c\\t0.01s\\n'
fi
"""


class Smoke(unittest.TestCase):
    def _run(self, *args, env_extra=None):
        with tempfile.TemporaryDirectory() as d:
            go, log = Path(d) / "go", Path(d) / "log"
            go.write_text(FAKE_GO)
            go.chmod(0o755)
            env = {**os.environ, "GO": str(go), "FAKE_GO_LOG": str(log), **(env_extra or {})}
            if env_extra and "FUZZ_TARGETS_FILE" in env_extra:
                Path(env["FUZZ_TARGETS_FILE"]).write_text(env_extra["_lines"])
                env.pop("_lines")
            p = subprocess.run(["bash", str(SMOKE), *args], env=env, capture_output=True, text=True, check=False)
            return p, log.read_text().splitlines() if log.exists() else []

    def test_list_prints_targets_and_fuzzes_nothing(self):
        p, calls = self._run("--list")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines(), ["example.com/a FuzzA", "example.com/a FuzzB", "example.com/c FuzzC"])
        self.assertFalse([c for c in calls if "-fuzz" in c.split()])

    def test_targets_file_runs_exactly_its_lines(self):
        with tempfile.TemporaryDirectory() as d:
            f = str(Path(d) / "shard.txt")
            p, calls = self._run("5m", env_extra={"FUZZ_TARGETS_FILE": f, "_lines": "example.com/c FuzzC\n\n"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(calls, ["test example.com/c -run ^$ -fuzz ^FuzzC$ -fuzztime 5m"])
        self.assertIn("fuzz-smoke: 1 target(s), ok", p.stdout)

    def test_plain_run_is_unchanged(self):
        p, calls = self._run("3s")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len([c for c in calls if "-fuzz" in c.split()]), 3)


class Workflow(unittest.TestCase):
    def setUp(self):
        self.wf = WF.read_text()
        self.jobs = {}
        for m in re.finditer(r"^  ([a-z-]+):\n(.*?)(?=^  [a-z-]+:\n|\Z)", self.wf.split("\njobs:\n", 1)[1], re.M | re.S):
            self.jobs[m.group(1)] = m.group(2)

    def test_plan_shards_and_one_report(self):
        self.assertEqual(sorted(self.jobs), ["fuzz", "plan", "report"])
        self.assertIn("scripts/fuzz-smoke.sh --list", self.jobs["plan"])
        self.assertIn("python3 scripts/fuzz_split.py", self.jobs["plan"])
        self.assertIn("--github-output \"$GITHUB_OUTPUT\"", self.jobs["plan"])
        fz = self.jobs["fuzz"]
        self.assertIn("needs: plan", fz)
        self.assertIn("matrix: ${{ fromJSON(needs.plan.outputs.matrix) }}", fz)
        self.assertRegex(fz, r"fail-fast: false")
        self.assertIn("FUZZ_TARGETS_FILE=", fz)
        self.assertIn("make fuzz-smoke", fz)
        self.assertIn("name: fuzz-crashers-shard-${{ matrix.shard }}", fz)
        self.assertRegex(fz, r"timeout-minutes: (\d+)")
        self.assertNotIn("red_issue.py", fz)
        self.assertNotIn("issues: write", fz + self.jobs["plan"])

    def test_report_opens_once_on_any_failure_and_closes_on_green(self):
        rp = self.jobs["report"]
        self.assertIn("needs: [plan, fuzz]", rp)
        self.assertIn("if: always() && github.event_name == 'schedule'", rp)
        self.assertIn("issues: write", rp)
        self.assertIn("contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled')", rp)
        self.assertEqual(rp.count("red_issue.py fuzz \""), 1)
        self.assertIn("needs.plan.result == 'success' && needs.fuzz.result == 'success'", rp)
        self.assertIn("red_issue.py fuzz --close", rp)

    def test_five_minutes_per_target_and_shard_budget(self):
        self.assertIn("FUZZTIME: ${{ github.event.inputs.fuzztime || '5m' }}", self.jobs["fuzz"])
        # the nightly never shrinks the per-target time to fit (fuzz-smoke.sh's FUZZ_BUDGET is for ad-hoc runs)
        self.assertNotIn("FUZZ_BUDGET", self.wf)
        per = int(re.search(r"--max-per-shard (\d+)", self.jobs["plan"]).group(1))
        timeout = int(re.search(r"timeout-minutes: (\d+)", self.jobs["fuzz"]).group(1))
        # per targets x 5m plus ~1m build each must stay under 75% of the shard timeout
        self.assertLessEqual(per * 6, 0.75 * timeout)

    def test_actions_are_sha_pinned(self):
        for u in re.findall(r"uses: (\S+)", self.wf):
            self.assertRegex(u, r"@[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main(verbosity=1)
