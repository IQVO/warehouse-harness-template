#!/usr/bin/env python3
"""risk_tier: classify a pull request as risk:low | risk:medium | risk:high, and check its evidence packet.

ADR 0002 (docs/adr/0002-risk-tiered-review-gate.md), decisions 1, 2 and 4. Computational: no model call, no drift.
The change sets the tier, not the author. How much human attention a PR gets follows its blast radius.

  high    anything that can weaken a gate or change production state irreversibly: workflows, the harness scripts and
          hook config, lefthook, golangci, the Makefile, migrations, terraform, a breaking contract change (as the
          `spec-breaking` job reports it), or a diff over `max_changed_lines` once generated files are excluded.
  low     only docs, guides, test-only files, pinned-contract refreshes, regenerated API docs.
  medium  everything else.
  sync downgrade: a high-tier file byte-identical to the same path in the template checkout counts as low. The
          template PR got the review once; the ~50 sync PRs do not need it again.

Evidence packet (medium and high PRs): the PR body carries sections `## Intent` (one line naming the test that proves
it), `## Ruled out` (the approaches considered and dropped), `## Gates run` (each command with `exit N`, all 0) and
`## Test changes` (`tests added: N`, `assertions changed: N`, from `diff_guard.py --stats`). A missing or empty section
is a finding. Low-tier PRs, Dependabot, and PRs into main (release PRs) are exempt.

Approval (decision 4): in a repo whose `.github/risk-tiers.yml` has `enforce_approval: true`, a high PR needs an APPROVED
review by one of `approvers` on the CURRENT head commit. Until then the missing approval is only reported.

Usage (CI runs it from the TEMPLATE checkout, config from the BASE branch, so a PR cannot loosen its own tier):
  risk_tier.py --config .base/.github/risk-tiers.yml --base origin/develop [--head HEAD] [--template .template]
               [--spec-breaking pass|fail|unknown] [--body-file FILE] [--author LOGIN] [--base-ref develop]
               [--reviews-json FILE] [--json]
Exit 0 always, except exit 1 when `--enforce` is given and a finding exists (CI flips this from advisory later).
stdlib only; classify() / check_packet() / approval() are pure so test_risk_tier.py drives them with fixtures.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys

TIERS = ("low", "medium", "high")

DEFAULT_CONFIG = {
    "high": [
        ".github/workflows/**", "scripts/harness/**", ".claude/settings.json", ".codex/**", ".opencode/**",
        "lefthook.yml", ".golangci*", ".gremlins.yaml", "Makefile", "migrations/**", "**/migrations/**",
        "terraform/**", ".github/risk-tiers.yml", "internal/architecture/**",
    ],
    "low": [
        "**/*.md", "docs/**", ".claude/rules/**", ".claude/skills/**", ".claude/agents/**", ".claude/memory/**",
        "**/*_test.go", "features/**", "contracts/pinned*.json", "**/*.api.mdx", "system/**", "LICENSE",
    ],
    "generated": ["docs/docs/api/**", "docs/static/asyncapi/**", "**/*.pb.go", "**/*_gen.go", "**/zz_generated*",
                  "**/go.sum", "**/package-lock.json"],
    "contracts": ["apis/openapi*.yaml", "apis/asyncapi*.yaml", "apis/openapi/**", "apis/mcp/**"],
    "approvers": ["claudioed"],
    "max_changed_lines": 1000,
    "enforce_approval": False,
}


# ------------------------------------------------------------------------------------------------ config
def parse_config(text: str) -> dict:
    """The tiny YAML subset .github/risk-tiers.yml uses: `key:` + `- item` lists, `key: scalar`, `#` comments."""
    cfg = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_CONFIG.items()}
    key = None
    seen: set[str] = set()
    for raw in text.splitlines():
        line = "" if raw.lstrip().startswith("#") else re.split(r"\s#", raw, maxsplit=1)[0].rstrip()
        if not line.strip():
            continue
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if m and not line.startswith((" ", "-")):
            key, val = m.group(1), m.group(2).strip()
            if val == "":
                cfg[key] = []
                seen.add(key)
            else:
                cfg[key] = _scalar(val)
            continue
        m = re.match(r"^\s*-\s+(.*)$", line)
        if m and key is not None and isinstance(cfg.get(key), list):
            cfg[key].append(_scalar(m.group(1).strip()))
    return cfg


def _scalar(v: str):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if re.fullmatch(r"\d+", v):
        return int(v)
    return v


def glob_rx(pat: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pat.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile("^" + out + "$")


def matches(path: str, pats: list[str]) -> bool:
    return any(glob_rx(p).match(path) for p in pats)


# ------------------------------------------------------------------------------------------ classification
def classify(files: list[dict], cfg: dict, template_files: dict[str, bytes] | None = None,
             head_files: dict[str, bytes] | None = None, spec_breaking: str = "unknown") -> dict:
    """files: [{path, added, removed}]. -> {tier, reasons, files:{path:tier}, changed_lines}."""
    template_files = template_files or {}
    head_files = head_files or {}
    per_file: dict[str, str] = {}
    reasons: list[str] = []
    lines = 0
    for f in files:
        p = f["path"]
        if matches(p, cfg["generated"]):
            per_file[p] = "low"
            continue
        lines += f.get("added", 0) + f.get("removed", 0)
        if matches(p, cfg["high"]):
            if p in template_files and p in head_files and template_files[p] == head_files[p]:
                per_file[p] = "low"
                reasons.append(f"{p}: byte-identical to the template, counted low (sync downgrade)")
            else:
                per_file[p] = "high"
                reasons.append(f"{p}: can weaken a gate or change production state")
        elif matches(p, cfg["low"]):
            per_file[p] = "low"
        else:
            per_file[p] = "medium"
        if matches(p, cfg["contracts"]):
            if spec_breaking == "fail":
                per_file[p] = "high"
                reasons.append(f"{p}: spec-breaking reports a breaking contract change")
            elif spec_breaking == "unknown" and f.get("removed", 0) and per_file[p] != "high":
                reasons.append(f"{p}: contract lines removed and spec-breaking has not reported; counted medium")
                per_file[p] = max(per_file[p], "medium", key=TIERS.index)
    tier = max(per_file.values(), key=TIERS.index, default="low")
    if lines > int(cfg["max_changed_lines"]):
        tier = "high"
        reasons.append(f"{lines} changed lines (excluding generated files) exceed {cfg['max_changed_lines']}")
    return {"tier": tier, "reasons": reasons, "files": per_file, "changed_lines": lines}


# ---------------------------------------------------------------------------------------- evidence packet
SECTION_RX = re.compile(r"^##\s+(.+?)\s*$", re.M)
TEST_NAME_RX = re.compile(
    r"`([^`]*(?:\bTest\w+|\bFuzz\w+|\bBenchmark\w+|\.feature(?::\d+)?|_test\.go|\btest_\w+\.py|\.test\.[jt]sx?)[^`]*)`")
EXIT_RX = re.compile(r"\bexit(?:\s*code)?\s*[:=]?\s*(\d+)", re.I)


def sections(body: str) -> dict[str, str]:
    marks = list(SECTION_RX.finditer(body or ""))
    out = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        text = re.sub(r"<!--.*?-->", "", body[m.end():end], flags=re.S).strip()
        out[m.group(1).strip().lower()] = text
    return out


def check_packet(body: str) -> list[str]:
    """-> findings (each: what is missing and how to fix it). Empty list = the packet is complete."""
    s = sections(body)
    out = []
    intent = s.get("intent", "")
    if not intent:
        out.append("`## Intent` is empty: one line saying what the change does, naming the test that proves it "
                   "(`TestX`, `FuzzX`, `features/x.feature` or `test_x.py`)")
    elif not TEST_NAME_RX.search(intent):
        out.append("`## Intent` names no test: end the line with the test that proves it in backticks, e.g. `TestReserveStock`")
    if len(s.get("ruled out", "")) < 10:
        out.append("`## Ruled out` is empty: list the approaches you considered and dropped, and why (or `none: <why "
                   "there was only one way>`)")
    gates = s.get("gates run", "")
    exits = EXIT_RX.findall(gates)
    if not exits:
        out.append("`## Gates run` has no command with its exit code: paste each gate you ran on the final tree, "
                   "e.g. `make check-all` exit 0")
    elif any(int(e) != 0 for e in exits):
        out.append("`## Gates run` lists a gate with a non-zero exit: do not open the PR until it is green")
    tc = s.get("test changes", "")
    if not (re.search(r"tests? added\s*[:=]\s*\d+", tc, re.I) and re.search(r"assertions? changed\s*[:=]\s*\d+", tc, re.I)):
        out.append("`## Test changes` lacks `tests added: N` and `assertions changed: N`: run "
                   "`python3 scripts/harness/diff_guard.py --stats` and copy the numbers (each changed assertion needs "
                   "its `changed because:` line in the code)")
    return out


def packet_required(tier: str, author: str, base_ref: str) -> bool:
    if tier == "low" or author.endswith("[bot]") or base_ref == "main":
        return False
    return True


# ----------------------------------------------------------------------------------------------- approval
def approval(reviews: list[dict], head_sha: str, approvers: list[str]) -> str | None:
    """-> the approver's login when the CURRENT head has an APPROVED review by one of `approvers`, else None.
    A later non-approved review by the same person (changes requested, dismissed) cancels the earlier approval."""
    latest: dict[str, dict] = {}
    for r in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        user = (r.get("user") or {}).get("login", "")
        if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[user] = r
    for user, r in latest.items():
        if user in approvers and r.get("state") == "APPROVED" and r.get("commit_id") == head_sha:
            return user
    return None


# ---------------------------------------------------------------------------------------------------- CLI
def sh(cmd: list[str], cwd: str | None = None) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return p.returncode, p.stdout


def changed_files(base: str, head: str) -> list[dict]:
    code, out = sh(["git", "diff", "--numstat", "--no-renames", f"{base}...{head}"])
    files = []
    for line in out.splitlines():
        a, r, p = line.split("\t", 2)
        files.append({"path": p, "added": int(a) if a.isdigit() else 0, "removed": int(r) if r.isdigit() else 0})
    return files


def read_blob(rev: str, path: str) -> bytes | None:
    p = subprocess.run(["git", "show", f"{rev}:{path}"], capture_output=True)
    return p.stdout if p.returncode == 0 else None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--base", default="origin/develop")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--template")
    ap.add_argument("--spec-breaking", default="unknown", choices=["pass", "fail", "unknown"])
    ap.add_argument("--body-file")
    ap.add_argument("--author", default="")
    ap.add_argument("--base-ref", default="develop")
    ap.add_argument("--head-sha", default="")
    ap.add_argument("--reviews-json")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--enforce", action="store_true")
    a = ap.parse_args(argv)

    cfg = parse_config(open(a.config, encoding="utf8").read()) if a.config and os.path.isfile(a.config) else \
        parse_config("")
    files = changed_files(a.base, a.head)
    template_files, head_files = {}, {}
    if a.template:
        for f in files:
            tp = os.path.join(a.template, f["path"])
            if os.path.isfile(tp) and matches(f["path"], cfg["high"]):
                template_files[f["path"]] = open(tp, "rb").read()
                blob = read_blob(a.head, f["path"])
                if blob is not None:
                    head_files[f["path"]] = blob
    res = classify(files, cfg, template_files, head_files, a.spec_breaking)
    findings: list[str] = []
    body = open(a.body_file, encoding="utf8").read() if a.body_file and os.path.isfile(a.body_file) else ""
    if packet_required(res["tier"], a.author, a.base_ref):
        findings += [f"evidence packet: {m}" for m in check_packet(body)]
    needs_approval = res["tier"] == "high" and a.base_ref != "main" and not a.author.endswith("[bot]")
    approver = None
    if needs_approval and a.reviews_json and os.path.isfile(a.reviews_json):
        approver = approval(json.load(open(a.reviews_json)), a.head_sha, cfg["approvers"])
    if needs_approval and approver is None:
        msg = (f"high tier: needs an APPROVED review by {', '.join(cfg['approvers'])} on the current head commit "
               f"({a.head_sha[:8] or 'unknown'}); a new push dismisses an earlier approval")
        if cfg["enforce_approval"]:
            findings.append(msg)
        else:
            res["reasons"].append(msg + " [advisory until `enforce_approval: true`]")
    res.update(findings=findings, approver=approver, packet_required=packet_required(res["tier"], a.author, a.base_ref))
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"risk:{res['tier']}  ({res['changed_lines']} changed lines, {len(files)} files)")
        for r in res["reasons"]:
            print(f"  - {r}")
        for f in findings:
            print(f"FINDING: {f}")
    return 1 if (a.enforce and findings) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
