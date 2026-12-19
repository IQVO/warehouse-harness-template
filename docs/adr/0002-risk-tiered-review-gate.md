# ADR 0002: Risk-tiered review gate

## Status

Accepted (2026-12-18, by the owner), in two parts. Proposed 2026-12-17.

- **Decisions 1, 2 and 5** are accepted to build: they cost CPU only and ship through the normal template sync.
- **Decisions 3 and 4** reverse two earlier owner decisions (review stays local-only, HARNESS.md, 2026-09-13; the AI Review
  workflow is removed, ADR 0001 decision 4, 2026-12-05). The owner approved the ADR, but they cannot start without inputs
  only the owner can supply: a spend cap for the AI reviewer (decision 3) and a GitHub App in the IQVO org with every agent
  runtime switched to its installation token (decision 4). Until then they stay unbuilt.

Implementation state: see the end of this file.

## Context

The reference is *Quality Gates and Review* (Chapter 13, O'Reilly Early Release). Its claim: when agents write most
of the code, safety comes from layered gates. The gates are cheap and deterministic first, an independent
inferential reviewer next, and a human last. The human's attention goes where a change's blast radius sets it, not
to every line.

We measured the fleet on 2026-12-17:

- **Nothing reviews a diff before merge.** 100 of the last 100 merged develop PRs in inventory-storage,
  fulfillment-execution and order-management had zero GitHub reviews (93 of 93 in checkout). Develop protection has
  `required_approving_review_count: 0` and no repo has a CODEOWNERS file. 9-16% of those PRs changed 1,000 or more
  lines. The chapter cites 84% of reviews of PRs that size surfacing findings.
- **Agents and the owner share one GitHub identity.** All 22 non-Dependabot PRs among the last 30 merged in
  inventory-storage were authored and merged by `claudioed`. GitHub forbids approving your own PR, so a required
  human review cannot work as-is. Worse, anything the owner can do to mark "approved" (a label, an environment
  approval) the agents can also do with the same token.
- **The deterministic layers are strong.** Required checks are lint, test, bdd, integration, mutation-fast, vuln,
  api-lint, arch-test and file-length. Hooks (`scripts/harness/hook.py`) block gate edits, `--no-verify` and pushes to
  protected branches. A Stop gate runs `make check-fast`. This ADR adds layers above them. It does not replace them.
- **Earlier failure.** `ai-review.yml` sat in 57 repos and never reviewed anything. The API key was absent and the job
  reported success (INCIDENTS 2026-12-05). ADR 0001 sets the bar for any new inferential sensor: a "did it act"
  signal, and calibration against human labels before it may block.
- **Tier sizing**, from the last 60 first-parent merges in six service repos (about 5 weeks, 301 non-bot merges):
  - Broad "high" paths (specs, charts, Kafka adapters, outbox, go.mod as well as workflows and migrations): 39% high.
    That is too many for one human across about 50 repos.
  - Narrow high paths (workflows, migrations, harness scripts and hook config, lefthook, golangci, Makefile,
    terraform): 20% high, 33% medium, 47% low. Most of the high ones are byte-identical fleet syncs of template files.

## Decision

1. **A deterministic `risk-tier` check in every repo's CI** (template-managed `scripts/harness/risk_tier.py`). It
   reads the PR's changed files and diff size against a committed `.github/risk-tiers.yml` and writes the tier to the
   job summary and to a PR label (`risk:low|medium|high`). Tier rules:
   - **High.** Anything that can weaken a gate or change production state irreversibly:
     - `.github/workflows/**`, `scripts/harness/**`, `.claude/settings.json`, `lefthook.yml`, `.golangci*`, `Makefile`
     - `migrations/**`, `terraform/**` (warehouse-infra)
     - a breaking contract change as `spec-breaking` reports it (REST, AsyncAPI, MCP tool schemas)
     - a diff over 1,000 changed lines, excluding generated files
   - **Low.** Only docs, `*.md`, guides (`.claude/rules|skills|agents`), test-only files, pinned contract refreshes,
     regenerated `.api.mdx`. Dependabot patch and minor bumps.
   - **Medium.** Everything else: domain, application and adapter code, additive spec changes, charts, `go.mod`.
   - **Sync downgrade.** A high-tier file that is byte-identical to the same path on the template's `origin/develop`
     at a tagged harness version counts as low. The template PR got the review once, so the 50 sync PRs do not need
     it again.
   - The change sets the tier, not the author. The classifier is computational. It has no model call and no drift.

2. **An evidence packet is the intake bar** (template-managed PR template plus the `hook.py stop` gate). Every
   agent-opened PR body carries:
   - intent, one line ending in the name of the test that proves it
   - approaches ruled out (the decision log)
   - the gate commands that ran on the final tree, with their exit codes
   - test-diff stats: tests added, tests whose assertions changed, each changed assertion with its `// changed because:` reason
   - the tier

   The `risk-tier` job fails on a PR without the packet, so the agent fixes it before anyone looks.

3. **An independent AI reviewer as a CI job, shadow first** (reverses the 2026-12-05 removal; needs the owner's go
   and a spend cap):
   - Runs on medium and high PRs, read-only (no write tools, no push), on a different model from the author's default.
   - Review passes are split by axis: domain/architecture, contracts and events (CloudEvents, idempotency, outbox),
     security, and test quality.
   - Findings are posted as one review comment, each tagged Important, Nit or Pre-existing.
   - Fail-closed on configuration: a missing key or an API error is a red job, never a green skip. That is the
     2026-12-05 failure.
   - **Did-it-act signal.** Each run writes `review-metrics.json` (findings by severity, tokens, cost, wall time) as
     an artifact. harness-health gains a `review` column again: runs per week, findings per PR, share of PRs
     reviewed.
   - **Calibration before blocking.** A nightly eval replays the reviewer on past PRs linked from `INCIDENTS.md`
     rows (the known-bad set) and on an equal number of clean merged PRs. Recall and false-positive rate are
     tracked per prompt or model change, and a change stays only if the score holds or rises. The reviewer may block
     (an open Important finding fails the required `ai-review` context) only after the owner sees 4 weeks of shadow
     data and says so.
   - **Convergence limits** (from the chapter's 50-round incident): at most 3 review rounds per PR, re-review only the
     new diff after round 1, never repeat a posted finding, and flag the whole class when a finding repeats across
     files.

4. **Human approval for high tier through a separate agent identity** (reverses the 2026-09-13 local-only decision
   for that tier; needs the owner's go):
   - Agents push and open PRs as a GitHub App (`iqvo-agents[bot]`) with contents and pull-requests write, and never
     with the owner's token.
   - Develop protection then requires 1 approving review on high-tier PRs, via a required `risk-tier` context that is
     red until a review by `claudioed` exists on the current head. `dismiss_stale_reviews` is already on, so an agent
     push after the approval needs a fresh one.
   - Low and medium merge on green, as today. The standing merge grant covers them unchanged.
   - Until the App exists, `hook.py pre` blocks agents from approving, labelling `human-approved` or merging a
     high-tier PR. That is a point-of-action check (ADR 0001 decision 2), weaker than a separate identity, and named
     as such.

5. **Review metrics on the weekly page** (github-org-activity-page). These are the guardrail on the whole scheme:
   - human approvals per merged PR
   - review time for high-tier PRs
   - CI rounds per merged PR
   - reverts, and `INCIDENTS.md` rows per week by the layer that should have caught them
   - share of high-tier PRs

   If reverts or incidents rise after a tier downgrade, the downgrade is undone.

## Consequences

- Decisions 1, 2 and 5 cost CPU only and ship through the normal template sync. The `risk-tier` check starts
  advisory (not a required context) for one sync cycle so the false-tier rate can be read, then becomes required.
- Decision 3 costs money per PR. The owner sets the cap before it runs (fleet rule: spend is the owner's call). The
  chapter's reference point is $15-25 per large-PR review at enterprise depth. A shadow run limited to
  medium and high PRs, with a capped diff context, should cost a fraction of that. Measured cost is the first number
  the shadow phase reports.
- Decision 4 needs a GitHub App created in the IQVO org and every agent runtime's `gh` auth switched to its
  installation token. Until then the hook guard is the only enforcement, and an agent with the owner's token can
  still go around it outside a hooked session.
- The 2026-09-28 open gap (a producer tightening a contract shows up only in the weekly e2e run) is not closed here.
  ADR 0001 decision 3 (provider-side contract verification) remains its fix.

## Implementation state (2026-12-18)

- **Decision 1, the classifier: built.** `scripts/harness/risk_tier.py` computes the tier from the changed paths, the diff size,
  `--breaking` and the sync downgrade (`--template DIR`), with `test_risk_tier.py` (23 tests; each rule shown red under mutation) in
  `selftest` and `make harness-test`. **Not yet built:** the CI job that runs it in every repo and writes the `risk:*` label and job
  summary, adding it to `V4_MANAGED`, and the advisory period. Those are the fleet rollout and need the owner's go (a new managed
  sensor lands fleet-wide first, then the rule: CLAUDE.md "Adding or changing a sensor" step 5).
- **Decision 2, the evidence packet: partly there.** `diff_guard.py --stats` already prints tests added, assertions changed and gate
  weakenings. Not built: the PR template, the `hook.py stop` check that the packet is complete, and the `risk-tier` job that fails a
  PR without it.
- **Decision 3, the AI reviewer: not built.** Needs the owner's spend cap.
- **Decision 4, the GitHub App and the human approval for high tier: not built.** Needs the App.
- **Decision 5, review metrics on the weekly page: not built** (github-org-activity-page).
