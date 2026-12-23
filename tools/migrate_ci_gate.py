#!/usr/bin/env python3
"""migrate_ci_gate.py: bring ONE repo's .github/workflows/ci.yml to the aggregate-gate shape.

Idempotent. Run from the template against a service checkout:
    python3 tools/migrate_ci_gate.py --repo <path> [--workflow REL] [--dry-run]
        [--keep-guide-lint-advisory] [--exclude JOB ...] [--no-scheduled-split]

What it changes in the workflow (everything else stays byte-identical):

  1. ci-gate     one aggregate job: `if: always()`, `needs:` every job that guards a merge, one `::error::`
                 line per red job. The publish jobs (any job whose `if:` names refs/heads/main) are not in
                 it; the ones that had `needs:` on checks now need `[ci-gate]` instead, so a new sensor is
                 added to the gate once and the publish gate follows. A PR-only job skipped on a push
                 counts as passed. Re-running regenerates the job from the current job list.
  1b. status     every job downstream of an `if: always()` gate gets an explicit status function:
                 `if: ${{ !cancelled() && needs.<need>.result == 'success' && <its old condition> }}`. A bare
                 `if:` carries GitHub's implicit success(), which is false when ANY ancestor was skipped, so the
                 PR-only jobs the gate needs (skipped on a push) silently skipped docker-publish and release on
                 every push to main (2026-12-20). `--guard-only` applies just this step to a workflow.
  2. scheduled   the `mutation` and `drift` jobs (when they carry no `needs:` and are not PR-only) move to
                 .github/workflows/scheduled.yml with the weekly cron and workflow_dispatch; ci.yml loses its
                 `schedule:` trigger and their `if: ... 'schedule'` guard. Needs a manual run to prove them.
                 A job whose `if:` names `pull_request` (a frontend's StrykerJS PR gate is also called
                 `mutation`) is a merge sensor, not a weekly one: it stays in ci.yml and joins the gate, since
                 scheduled.yml never triggers on pull_request and the job would be skipped on every run.
  3. guide-lint  `continue-on-error: true` is dropped (blocking) unless --keep-guide-lint-advisory; when the
                 repo has scripts/harness/test_pinned_consumers.py the job also runs it.
  4. comments    classification banner first, then the description, then the job.

--exclude keeps a job out of the gate (a job that is red on develop today must not newly block a publish).
Exit: 0 done or unchanged; 3 the workflow has a shape this tool does not rewrite (nothing written).
"""
import argparse
import difflib
import os
import re
import sys

JOB = re.compile(r"^  ([a-z][a-z0-9_-]*):\s*$")
SCHEDULED_IDS = ("mutation", "drift")
SCHEDULE_IF = "    if: github.event_name == 'workflow_dispatch' || github.event_name == 'schedule'"
ADVISORY_NOTE = [
    "  # ADVISORY (continue-on-error) until the guides are clean; then flip to blocking.",
]
BLOCKING_NOTE = [
    "  # BLOCKING: the guides, hooks and repo lint are what steer the coding agents, so a broken",
    "  # one has to fail the PR instead of degrading silently.",
]
GATE_COMMENT = """\
  # ============================================================
  # CLASSIFICATION: MERGE GATE (aggregate verdict)
  # ============================================================
  # One verdict over every job that guards a merge or a publish. The publish jobs depend on this
  # job alone, so a new sensor is added to `needs` here once and the publish gate follows.
  # A job that did not run by design (helm-lint, spec-breaking and trivy-scan are PR-only)
  # counts as passed; a failed or cancelled one fails the gate with a line naming it. `if:
  # always()` is what makes the gate report instead of being skipped when a sensor is red.
  # The scheduled jobs (scheduled.yml) are not part of it: they report through `harness:red`.
""".splitlines()
GATE_STEP = """\
    steps:
      - name: Every needed job passed or was skipped by design
        env:
          NEEDS: ${{ toJSON(needs) }}
        run: |
          set -euo pipefail
          bad=$(jq -r 'to_entries[] | select(.value.result != "success" and .value.result != "skipped") | "\\(.key)=\\(.value.result)"' <<<"$NEEDS")
          if [ -n "$bad" ]; then
            while IFS= read -r line; do
              echo "::error::${line%%=*} finished ${line#*=}: open that job's log; this gate only aggregates."
            done <<<"$bad"
            exit 1
          fi
          echo "All needed jobs passed or were skipped by design."
""".splitlines()
SCHEDULED_HEAD = """\
name: Scheduled

# The weekly sensors that never gate a PR. They moved out of ci.yml so that file has one trigger story
# (push and pull_request) and the Actions graph of a PR shows only what blocks it. A failing scheduled
# run opens or refreshes the `harness:red` issue (scripts/harness/red_issue.py).
on:
  schedule:
    - cron: "{cron}"   # weekly, Monday 6am UTC
  workflow_dispatch: {{}}

permissions:
  contents: read

concurrency:
  group: ${{{{ github.workflow }}}}-${{{{ github.ref }}}}
  cancel-in-progress: false

defaults:
  run:
    shell: bash

jobs:""".splitlines()


class ShapeError(Exception):
    pass


def split(text):
    """-> (head, jobs, tail): head ends with `jobs:`; jobs = [[id, lines]]; tail = lines after the last job."""
    lines = text.split("\n")
    at = [i for i, ln in enumerate(lines) if ln.rstrip() == "jobs:"]
    if len(at) != 1:
        raise ShapeError("expected exactly one top-level `jobs:`")
    first = at[0] + 1
    heads = [i for i in range(first, len(lines)) if JOB.match(lines[i])]
    if not heads:
        raise ShapeError("no jobs found")
    starts = []
    for h in heads:
        s = h
        while s > first and lines[s - 1].startswith("  #"):
            s -= 1
        starts.append(s)
    jobs = []
    for n, h in enumerate(heads):
        end = starts[n + 1] if n + 1 < len(heads) else len(lines)
        jobs.append([JOB.match(lines[h]).group(1), lines[starts[n]:end]])
    return lines[:starts[0]], jobs, []


def join(head, jobs):
    out = list(head)
    for _, blk in jobs:
        out.extend(blk)
    return "\n".join(out)


def header_index(block):
    return next(i for i, ln in enumerate(block) if JOB.match(ln))


def reorder_banner(block):
    h = header_index(block)
    c = block[:h]
    for k in range(len(c) - 2):
        if (c[k].strip().startswith("# ====") and c[k + 1].strip().startswith("# CLASSIFICATION")
                and c[k + 2].strip().startswith("# ====")):
            if k > 0:
                c = c[k:k + 3] + c[:k] + c[k + 3:]
            break
    return c + block[h:]


def body_lines(block):
    return block[header_index(block) + 1:]


def is_publish(block):
    return any(re.match(r"^    if:.*refs/heads/main", ln) for ln in body_lines(block))


def needs_of(block):
    body = body_lines(block)
    for i, ln in enumerate(body):
        m = re.match(r"^    needs:\s*(.*)$", ln)
        if not m:
            continue
        inline = m.group(1).strip()
        if inline.startswith("["):
            return i, i + 1, [n.strip().strip("\"'") for n in inline.strip("[]").split(",") if n.strip()]
        if inline:
            return i, i + 1, [inline.strip("\"'")]
        names, j = [], i + 1
        while j < len(body) and re.match(r"^      - (\S+)", body[j]):
            names.append(re.match(r"^      - (\S+)", body[j]).group(1).strip("\"'"))
            j += 1
        return i, j, names
    return None


def set_needs(block, names):
    h = header_index(block)
    found = needs_of(block)
    line = f"    needs: [{', '.join(names)}]"
    if found:
        i, j, _ = found
        return block[:h + 1 + i] + [line] + block[h + 1 + j:]
    at = h + 1
    while at < len(block) and re.match(r"^    (runs-on|timeout-minutes):", block[at]):
        at += 1
    return block[:at] + [line] + block[at:]


def is_pr_only(block):
    return any(re.match(r"^    if:.*event_name\s*==\s*'pull_request'", ln) for ln in body_lines(block))


STATUS_FN = re.compile(r"\b(?:always|cancelled|failure)\(\)")


def if_of(block):
    """-> (index in block, value) of the job-level `if:`, or None. A block scalar (`if: >-`) is a ShapeError."""
    h = header_index(block)
    for n in range(h + 1, len(block)):
        m = re.match(r"^    if:\s*(.*)$", block[n])
        if m:
            v = m.group(1).strip()
            if v[:1] in ("|", ">"):
                raise ShapeError(f"multi-line job `if:` at `{block[h].strip()}` is not rewritten; fix it by hand")
            return n, v
    return None


def downstream_of_always(jobs):
    """Ids of the jobs that need, directly or transitively, a job whose `if:` is `always()`."""
    gates = {jid for jid, b in jobs if (if_of(b) or (0, ""))[1] in ("always()", "${{ always() }}")}
    down, grew = set(), True
    while grew:
        grew = False
        for jid, b in jobs:
            found = needs_of(b)
            if jid not in down and found and set(found[2]) & (gates | down):
                down.add(jid)
                grew = True
    return down


def guard_status(block):
    """Give one downstream job an explicit status function (see 1b). Idempotent; keeps its old condition."""
    found = needs_of(block)
    names = found[2] if found else []
    checks = " && ".join(f"needs.{n}.result == 'success'" for n in names)
    cur = if_of(block)
    if cur and STATUS_FN.search(cur[1]):
        return block
    if cur is None:
        h = header_index(block)
        at = h + 1 + (found[1] if found else 0)
        return block[:at] + [f"    if: ${{{{ !cancelled() && {checks} }}}}"] + block[at:]
    n, expr = cur
    m = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", expr)
    expr = m.group(1) if m else expr
    if "||" in expr:
        expr = f"({expr})"
    out = list(block)
    out[n] = f"    if: ${{{{ !cancelled() && {checks} && {expr} }}}}"
    return out


def guard_jobs(jobs):
    down = downstream_of_always(jobs)
    for pair in jobs:
        if pair[0] in down:
            pair[1] = guard_status(pair[1])
    return jobs


def guard_text(text):
    """Step 1b alone: every other byte of the workflow stays as it is."""
    head, jobs, _ = split(text)
    return join(head, guard_jobs(jobs))


def gate_block(needs):
    return (GATE_COMMENT + ["  ci-gate:", "    runs-on: ubuntu-latest", "    timeout-minutes: 5", "    if: always()",
                            "    needs:"] + [f"      - {n}" for n in needs] + GATE_STEP + [""])


def migrate(text, ci_gate_exclude=(), scheduled_split=True, guide_blocking=True, pinned_test=False):
    """-> (new ci.yml text, scheduled.yml text or None, notes)."""
    head, jobs, _ = split(text)
    notes = []
    jobs = [[i, reorder_banner(b)] for i, b in jobs]

    sched_jobs, cron = [], "0 6 * * 1"
    if scheduled_split:
        kept = []
        for jid, blk in jobs:
            pr_only = is_pr_only(blk)
            moves = jid in SCHEDULED_IDS and needs_of(blk) is None and not pr_only
            if jid in SCHEDULED_IDS and pr_only:
                notes.append(f"`{jid}` is PR-only (a merge sensor) and stays in ci.yml")
            elif jid in SCHEDULED_IDS and not moves:
                notes.append(f"`{jid}` has needs: and stays in ci.yml")
            if moves:
                sched_jobs.append([jid, [ln for ln in blk if ln != SCHEDULE_IF]])
                notes.append(f"`{jid}` moved to scheduled.yml")
            else:
                kept.append([jid, blk])
        jobs = kept
        if sched_jobs:
            joined = "\n".join(head)
            m = re.search(r'cron:\s*"([^"]+)"', joined)
            cron = m.group(1) if m else cron
            head2, skip = [], 0
            for n, ln in enumerate(head):
                if skip:
                    skip -= 1
                    continue
                if ln.rstrip() == "  schedule:":
                    skip = 1  # the `- cron:` line
                    continue
                head2.append(ln)
            head = head2

    for jid, blk in jobs:
        if jid == "mutation-fast":
            for n, ln in enumerate(blk):
                blk[n] = ln.replace("the scheduled `mutation` job below", "the scheduled `mutation` job (scheduled.yml)")

    if guide_blocking:
        for pair in jobs:
            if pair[0] != "guide-lint":
                continue
            blk = [ln for ln in pair[1] if ln != "    continue-on-error: true"]
            out, n = [], 0
            while n < len(blk):
                if blk[n:n + len(ADVISORY_NOTE)] == ADVISORY_NOTE:
                    out.extend(BLOCKING_NOTE)
                    n += len(ADVISORY_NOTE)
                else:
                    out.append(blk[n]); n += 1
            if pinned_test and not any("test_pinned_consumers.py" in ln for ln in out):
                for n, ln in enumerate(out):
                    if ln.strip() == "- run: python3 scripts/harness/test_red_issue.py":
                        out.insert(n + 1, "      - run: python3 scripts/harness/test_pinned_consumers.py")
                        break
            pair[1] = out

    publish = [jid for jid, b in jobs if is_publish(b)]
    jobs = [p for p in jobs if p[0] != "ci-gate"]
    gated = [jid for jid, b in jobs if not is_publish(b) and jid not in ci_gate_exclude]
    for pair in jobs:
        if pair[0] not in publish:
            continue
        found = needs_of(pair[1])
        have = found[2] if found else []
        upstream = [n for n in have if n in publish]
        pair[1] = set_needs(pair[1], upstream or ["ci-gate"])  # a later publish job rides on the first one
    gate = ["ci-gate", gate_block(gated)]
    at = next((n for n, (jid, _) in enumerate(jobs) if jid in publish), len(jobs))
    jobs.insert(at, gate)
    new = join(head, guard_jobs(jobs))

    sched = None
    if sched_jobs:
        sched = "\n".join(SCHEDULED_HEAD).format(cron=cron) + "\n" + "\n".join(
            ln for _, blk in sched_jobs for ln in blk).rstrip("\n") + "\n"
    return new, sched, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--workflow", default=os.path.join(".github", "workflows", "ci.yml"))
    ap.add_argument("--scheduled", default=os.path.join(".github", "workflows", "scheduled.yml"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-guide-lint-advisory", action="store_true")
    ap.add_argument("--no-scheduled-split", action="store_true")
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--guard-only", action="store_true",
                    help="only step 1b: explicit status functions on the jobs downstream of an always() gate")
    a = ap.parse_args()
    path = os.path.join(a.repo, a.workflow)
    spath = os.path.join(a.repo, a.scheduled)
    old = open(path).read()
    if a.guard_only:
        try:
            new = guard_text(old)
        except ShapeError as e:
            print(f"migrate_ci_gate: {e}", file=sys.stderr)
            return 3
        if a.dry_run:
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "ci.yml", "ci.yml"))
            return 0
        if new != old:
            open(path, "w").write(new)
        print("changed" if new != old else "already current")
        return 0
    has_pinned = os.path.exists(os.path.join(a.repo, "scripts", "harness", "test_pinned_consumers.py"))
    try:
        new, sched, notes = migrate(old, a.exclude, not a.no_scheduled_split,
                                    not a.keep_guide_lint_advisory, has_pinned)
    except ShapeError as e:
        print(f"migrate_ci_gate: {e}", file=sys.stderr)
        return 3
    for n in notes:
        print("note:", n)
    changed = new != old
    if sched is not None and os.path.exists(spath) and open(spath).read() != sched:
        changed = True
    elif sched is not None and not os.path.exists(spath):
        changed = True
    if a.dry_run:
        sys.stdout.writelines(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "ci.yml", "ci.yml"))
        print(f"scheduled.yml: {'would write' if sched else 'none'}")
        return 0
    if new != old:
        open(path, "w").write(new)
    if sched is not None:
        open(spath, "w").write(sched)
    print("changed" if changed else "already current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
