# Runbook: a separate GitHub identity for agents (ADR 0002 decision 4)

Why: agents and the owner push, open PRs and merge as the same GitHub user (`claudioed`). GitHub forbids approving your own PR,
so a required human review cannot work, and any marker the owner can set (a label, an environment approval) the agents can set
with the same token. Until agents act as their own identity, the only enforcement is the point-of-action guard in
`scripts/harness/hook.py pre` (no `gh pr review --approve`, no `human-approved` label, no merge of a `risk:high` PR). It holds
inside a hooked session only.

This needs the owner's login to GitHub; nothing here can be done by an agent.

## 1. Create the App (owner, once)

1. GitHub, organisation IQVO, Settings, Developer settings, GitHub Apps, New GitHub App.
2. Name `iqvo-agents`. Webhook off. Permissions (repository): Contents read and write, Pull requests read and write,
   Issues read and write, Checks read, Metadata read. Nothing at organisation level. No "administration".
3. Install it on all repositories of the organisation. Generate a private key and store it in the owner's password manager.
4. The App must NOT be in any branch-protection bypass list. It must not be able to approve: an App's review does not count
   toward the human approval because `approvers` in `.github/risk-tiers.yml` lists only `claudioed`.

## 2. Switch the agent runtimes (owner, per machine)

Mint an installation token per session (`gh auth login --with-token` with the token, or `GH_TOKEN`) for Claude Code, Codex and
OpenCode sessions. The owner's own `gh auth` stays for approving and for merging high-tier PRs. Agent commits keep the
owner's git author as today; only the API identity changes (`iqvo-agents[bot]` opens PRs and pushes branches).

## 3. Make the check required (owner, after one advisory sync cycle)

1. Read the `risk-tier` job summaries on a week of PRs. If the high share is acceptable, continue.
2. Branch protection on `develop` in every repo: add the status context `risk-tier` as required.
3. In each repo's `.github/risk-tiers.yml` set `enforce_approval: true`. A high PR then fails the job until an APPROVED review
   by an `approvers` login exists on the CURRENT head commit (`dismiss_stale_reviews` is already on, so an agent push after the
   approval needs a fresh one). Low and medium keep merging on green under the standing grant.
4. Known limit, worth closing with an organisation ruleset "required workflows": on a `pull_request_review` event GitHub runs the
   workflow definition from the PR head, so a PR that edits `risk-tier.yml` could change how the approval re-check runs. The
   file is high tier itself and the first run on `pull_request_target` uses the base definition, so the exposure is the re-run only.

## 4. Check it works

Open a throwaway PR as the App that edits `Makefile`: expect `risk:high`, a red `risk-tier` job, and a refused merge until the
owner approves on the head commit. Push once more: expect the approval to be dismissed and the job red again.
