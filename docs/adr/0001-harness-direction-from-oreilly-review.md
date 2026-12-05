# ADR 0001: Harness direction after the O'Reilly review

## Status

Accepted for decisions 1 and 2 (implemented in the PR that adds this file and in warehouse-infra PR 321).
Proposed for decisions 3 to 5: each has a tracking issue and needs the owner's go before any code.
Dated 2026-12-05.

## Context

On 2026-12-05 the owner asked for the O'Reilly Learning catalogue to be checked for improvements to the harness and
the software development lifecycle. Sources read (tables of contents and public previews only, not full text):
*Harness Patterns for Agentic AI with Claude Code and Hermes Agent* (Huang), *Evals for AI Engineers* (Shankar,
Husain), *Contract Testing in Action* (Prescott, Cruz), *Building Evolutionary Architectures* 2nd ed. (Ford,
Parsons), *Continuous Delivery* (Humble, Farley), *Observability Engineering* 2nd ed. (Majors, Fong-Jones).

Two findings from our own repos were measured the same day and are the evidence, not the books:

- The advisory `AI Review` workflow exists in 57 repos and has never reviewed anything: the `Architecture review`
  step is skipped because no `ANTHROPIC_API_KEY` is visible to the repo, and in 6 repos the path filter matches no file.
- The incident log shows the same bug class returning across repos (kafka-go `RequiredAcks`, `CommitInterval`,
  Topic on Writer and Message), and two standing rules (kind is banned, deploy only published images) that existed
  only as prose.

The consumer half of contract testing already exists (`docs/contract-testing.md`, `pinned_contract_gate.py`).

## Decision

1. **Guard the class (accepted).** Incident protocol step 5 in `INCIDENTS.md` (template-managed, so fleet-wide): when the
   root cause is a code or config pattern, the guard is a fleet fitness test for the whole pattern, or the row says why not.
2. **Standing rules get a check at the point of action (accepted).** warehouse-infra `scripts/tf.sh` refuses plan or apply
   when a pinned image has no manifest in ghcr. Whether a Terraform platform apply must come from a release tag is
   the owner's decision and is only reported.
3. **Provider-side contract verification (proposed).** Providers verify the contracts their consumers publish in their own CI,
   and `publish-images` runs a `can-i-deploy` style check before a release. Covers REST, CloudEvents and MCP tool schemas.
   Replaces the weekly cross-repo e2e as the first detector of a tightened contract (open gap 2026-09-28).
4. **Remove the AI Review workflow (accepted 2026-12-05, owner), then evaluate the harness (proposed).** Treat `INCIDENTS.md` rows and agent transcripts as the trace set, code failure
   modes into a taxonomy, measure each guide's pass rate, and calibrate any LLM reviewer against human labels before
   it may block. The owner chose to remove `ai-review.yml` from the template and every repo (a dormant sensor that reports green is worse than none); the `code-review`, `architecture-review` and `domain-review` subagents stay as local, on-demand guides.
5. **Agent runtime trace and lifecycle SLOs (proposed).** `hook.py` writes a JSONL audit log of tool calls and blocks,
   shipped to Loki; Grafana shows time-to-green on develop, red-sensor time-to-repair and incidents per month by class.

## Consequences

- Decisions 1 and 2 change behaviour now: every repo's `INCIDENTS.md` changes on the next sync, and infra plans make
  80 registry calls (a transient timeout only warns).
- Decisions 3 to 5 are not scheduled work until the owner says so; the issues carry the scope.
- A sensor that reports success while doing nothing is an incident class: any future inferential CI sensor needs a "did it act" signal before it is added.
