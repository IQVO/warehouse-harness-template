# Agent runtime and sensors

This page explains how the agent hooks and the script sensors work. [HARNESS.md](../../HARNESS.md) is the reference for the whole harness.

A **guide** is text an agent reads before it acts. A **sensor** is a program that checks what was done. Sensors here are plain Python or bash, with no model call. Most error messages say WHAT is wrong, WHY it matters and how to FIX it, because the reader is often an agent.

## 1. Agent hooks

All hook logic is in one stdlib script, [hook.py](../../scripts/harness/hook.py). Three small adapters connect it to the agent runtimes.

```mermaid
flowchart LR
  C[".claude/settings.json"] --> H["hook.py pre / post / stop"]
  X[".codex/hooks.json"] --> H
  O[".opencode/plugins/harness.ts"] --> H
  H -->|exit 0| A[allow]
  H -->|"exit 2 + stderr"| B[block, or feed back to the model]
  H -->|stop| D[diff_guard.py, then make check-fast]
```

**Input:** a JSON payload on stdin (tool name and tool input). `normalise()` extracts the tool name, the shell command and the touched paths, including paths inside a Codex patch body.

**Output:** exit 0 allows. Exit 2 blocks or reports, with the message on stderr. An internal error exits 0, so a broken guard cannot freeze the agent. CI and git hooks remain the backstop.

### `pre`: before a tool call

For shell commands, `check_shell()` splits the line on `&&`, `||`, `;`, `|` and newlines, then tokenises each segment. It blocks:

- `--no-verify`, force push, and push to `develop` or `main`;
- `git reset --hard`, `git clean -f`, `git checkout -- .`;
- `rm -rf` outside scratch directories;
- approving a PR, setting the `human-approved` label, and merging a `risk:high` PR (`check_gh()` asks `gh pr view` for the labels; see [ADR 0002](../adr/0002-risk-tiered-review-gate.md)).

For edits, `check_paths()` blocks generated files (`GENERATED_GLOBS`, plus an optional `scripts/harness/protected-paths.txt`). With `HARNESS_PROTECT_THRESHOLDS=1` it also blocks edits to the gates themselves (`THRESHOLD_GLOBS`).

This is a guard against mistakes, not a sandbox. It looks past git global options (`-C`, `-c`) and into `bash -c` / `sh -c` scripts, but it only reads the command text, so a script file or an alias is not seen.

### `post`: after an edit

Runs `gofmt -l` and then `go vet` on the packages of the edited Go files. For `web/**/*.ts(x)` it runs ESLint if it is installed. A finding returns exit 2, and the model fixes it in the same turn.

### `stop`: before the agent says "done"

1. Returns at once if `HARNESS_SKIP_STOP=1`, if the host says the hook already fired (`stop_hook_active`), or if `git status` shows no changed file with a code or config extension.
2. Runs `diff_guard.py` (below).
3. Runs `make check-fast` if there is a Makefile: `fmt-check`, `vet`, `arch-test`, and tests of the changed packages (listed by `hook.py changed-pkgs`).

The extension list in step 1 has no `Makefile` or `.feature`. A change to only those files skips the whole gate. So does work that is already committed.

`HARNESS_OFF=1` disables everything. The other overrides (`HARNESS_ALLOW_*`, `HARNESS_SKIP_*`) are listed in the script's docstring.

### The adapters

| Adapter | How it calls `hook.py` |
|---|---|
| [.claude/settings.json](../../.claude/settings.json) | `PreToolUse`, `PostToolUse`, `Stop` command hooks. Also pre-approves read-only and gate commands. |
| [.codex/hooks.json](../../.codex/hooks.json) | Same three events. Edits arrive as `apply_patch`. |
| [harness.ts](../../.opencode/plugins/harness.ts) | Translates OpenCode 2.x and 1.x events. Throwing or denying blocks a call; post findings are appended to the tool result. OpenCode cannot veto "idle", so the plugin sends the stop message as a new prompt. |

In the OpenCode adapter, the second idle event passes `stop_hook_active: true`, so a session is re-prompted only once after a failure, although `MAX_STOP_RETRIES` is 2.

Tests: [test_hook.py](../../scripts/harness/test_hook.py). Put new rules in `hook.py`, not in an adapter.

## 2. Guides under `.claude/`

| Path | What it is | When it is read |
|---|---|---|
| [rules/](../../.claude/rules) | `domain-model.md`, `rest-api.md`, `integration-events.md`: skeletons a service fills in | With `paths:` frontmatter, when matching files are touched; otherwise always |
| [rules/fleet/](../../.claude/rules/fleet) | Fleet-wide rules, copied from `IQVO/warehouse-docs`. Do not edit here | Path-scoped |
| [skills/](../../.claude/skills) | `<name>/SKILL.md` with `name` and `description`: how-to guides, three reviews, `system-assets-release` | On task match; reviews only when invoked |
| [agents/](../../.claude/agents) | Subagents for code, architecture and domain review, each applying the matching skill in a fresh context | On demand |
| [memory/MEMORY.md](../../.claude/memory/MEMORY.md) | Durable lessons that are not incidents | Read when useful; no script loads it |

Codex and OpenCode do not scope rules by path, so [CLAUDE.md](../../CLAUDE.md) carries a table telling them which rule to read. `AGENTS.md` is a symlink to `CLAUDE.md`, and `.agents/skills` is a symlink to `.claude/skills`.

## 3. Sensors in `scripts/harness/`

Each has a `test_<name>.py` next to it.

### [diff_guard.py](../../scripts/harness/diff_guard.py): tests and gates cannot change silently

- **Runs:** in the `stop` hook; `--stats` by hand for the PR body.
- **Input:** `git diff -U0` of the working tree against the merge-base with `origin/develop` (else `origin/main`, else `HEAD`).
- **Algorithm:** flags removed or changed assertion lines in existing `*_test.go` and `.feature` files, lowered gremlins or coverage thresholds, `t.Skip` added to a fitness test, and removed fitness tests. A `changed because:` line added to the same file clears the finding.
- **Output:** exit 2 with the findings, or counts with `--stats`.

### [risk_tier.py](../../scripts/harness/risk_tier.py): how much review a PR needs

- **Runs:** in [risk-tier.yml](../../.github/workflows/risk-tier.yml). The classifier comes from the template and [risk-tiers.yml](../../.github/risk-tiers.yml) from the base branch, so a PR cannot loosen its own tier.
- **Input:** `git diff --numstat`, the PR body, reviews, and the `spec-breaking` result.
- **Algorithm:** each file gets low, medium or high from globs; the PR takes the highest. More than 1000 non-generated lines is high. A high file identical to the template's copy counts as low. Medium and high PRs need the sections `Intent`, `Ruled out`, `Gates run` and `Test changes`. A high PR needs an approval on the current head, advisory unless `enforce_approval: true`. Bot PRs and PRs into `main` are exempt from both.
- **Output:** tier, reasons and findings (JSON); the workflow labels the PR and fails on findings.

### [repo_lint.py](../../scripts/harness/repo_lint.py): configuration mistakes

- **Runs:** in the CI `guide-lint` job and in the self-test.
- **Input:** workflows, Dependabot config, charts, Makefile, guide files, test files.
- **Algorithm:** 17 independent static checks, each from a real incident (numbered R1 to R17 in the docstring). They cover workflow paths and `needs`, Dependabot coverage, stale owners, leftover placeholders, unrun chart tests, unmounted ConfigMaps, coverage scope drift, harness files, unpinned actions and tools, property and fuzz tests, and the `ci-gate` job graph.
- **Output:** findings and exit 1. `repo-lint: ignore` suppresses a line.

### [guide_lint.py](../../scripts/harness/guide_lint.py): guides that rot

- **Runs:** CI `guide-lint` job and `make guide-lint`.
- **Input:** `CLAUDE.md`, `.claude/rules/`, `.claude/skills/`.
- **Algorithm:** checks that skills can load (folder layout and frontmatter), that backticked paths, `make` targets and ADR numbers exist, and that always-loaded context stays within 150 lines for `CLAUDE.md` and 450 in total. The budget only warns unless `--strict-budget`. In this template repo, paths of the future service are skipped. It does not check `agents/` or `memory/`.
- **Output:** warnings and errors; exit 1 on errors.

### [fleet_drift.py](../../scripts/harness/fleet_drift.py): fleet rules match their source

Compares `.claude/rules/fleet/*.md` with `agents/fleet` or `agents/retailnetwork` in `warehouse-docs`, read with `gh api`. The local `cloudevents.md` selects the set. Exit 1 means drift, 2 means the source could not be read. No workflow in this repository runs it (the self-test runs only its tests); run it by hand.

### Contract sensors

| Script | Runs | What it does | Result |
|---|---|---|---|
| [pinned_contract_gate.py](../../scripts/harness/pinned_contract_gate.py) | CI `pinned-contracts`, if `contracts/pinned.json` exists | Byte-compares each pinned spec copy with the producer's branch | 1 stale, 2 unreadable |
| [pinned_consumers.py](../../scripts/harness/pinned_consumers.py) | CI `spec-breaking` | Reads other org repos' `pinned.json` to name who pins this API | Writes `rest=` and `events=` to `$GITHUB_OUTPUT`; advice only |
| [asyncapi_breaking.py](../../scripts/harness/asyncapi_breaking.py) | CI `spec-breaking`, on PRs | Normalises AsyncAPI 2.6 and 3.0, resolves `$ref` and `allOf`, then finds removed channels or messages and narrowed payload schemas. Consumed contracts only warn | 1 breaking, 2 cannot judge |
| [spec_breaking_render.py](../../scripts/harness/spec_breaking_render.py) | By hand, when rolling out | Inserts or updates the `spec-breaking` job in a repo's `ci.yml`, reusing that file's SHA-pinned actions | Idempotent; 3 if it cannot do it safely |

See [contract-testing.md](../contract-testing.md) and [spec-breaking-kit.md](../spec-breaking-kit.md).

### [red_issue.py](../../scripts/harness/red_issue.py): red scheduled jobs get an owner

Takes a job name and a run URL. It opens, or comments on, one `harness:red` issue per job; `--close` closes it on recovery. Scheduled workflows call both. The manual `--draft <url>` mode creates a branch and a draft PR with an `INCIDENTS.md` row and a skipped test stub for a human to finish. It commits and pushes with `--no-verify`.

## 4. Other scripts

| Script | Input → output | When | Core idea |
|---|---|---|---|
| [coverage-quality.py](../../scripts/coverage-quality.py) | coverage profile + gremlins log → list of functions | Weekly `drift` job, advisory | Functions with at least 90% coverage that still have a surviving mutant: executed but not asserted |
| [prop.sh](../../scripts/prop.sh) | check count → test run | `make prop` | Finds packages that import `rapid` and runs tests matching `Prop` with more checks |
| [fuzz-smoke.sh](../../scripts/fuzz-smoke.sh) | fuzz time → pass or fail | `make fuzz-smoke`, PR and nightly | Lists `Fuzz*` targets and runs them one at a time; optional total budget `FUZZ_BUDGET` |
| [fuzz_split.py](../../scripts/fuzz_split.py) | target list → Actions matrix | Nightly `plan` job | Sorts and cuts targets into balanced shards (at most 6); fails if a target is lost |
| [harness-audit.py](../../scripts/harness-audit.py) | local clones → coverage report | By hand or cron, fleet-wide | Checks each repo's `origin/develop` against a manifest of files and CI jobs: is it **present**? |
| [harness-health.py](../../scripts/harness-health.py) | clones + GitHub → health report | By hand or cron, fleet-wide | Does it **work**? Skills load, managed files match, scheduled runs are green. `--fail-on-red` exits 1 |

The last two exist only in the template; `new-service.sh` removes them from a scaffold.

## 5. Try it

```bash
python3 scripts/harness/test_hook.py
python3 scripts/harness/repo_lint.py
python3 scripts/harness/guide_lint.py
echo '{"tool_name":"Bash","tool_input":{"command":"git push origin main"}}' \
  | python3 scripts/harness/hook.py pre; echo "exit $?"
```
