# Fleet tooling: keeping many repos in sync and measuring the harness

This page covers the code that stays in the template and acts on *other* repos. [HARNESS.md](../../HARNESS.md) is the reference for what each sensor and guide does; this page explains how the tooling around them works.

[`new-service.sh`](../../scripts/new-service.sh) removes `tools/`, `benchmarks/`, `harness-audit.py`, `harness-health.py`, itself and `scaffold-selftest.sh` from every new service, and [`scaffold-selftest.sh`](../../scripts/scaffold-selftest.sh) checks that they are gone. All of it runs from a template checkout. The scripts assume an org called `IQVO` and sibling checkouts under `~/warehouse-systems`.

## The big picture

```mermaid
flowchart LR
  T[Template checkout] -->|migrate_v3 / migrate_v4| R[Service repo]
  R -->|origin/develop| H[harness-health]
  H -->|managed_drift| S[sync_managed]
  S -->|PR| R
  A[harness-audit] -->|imported by| H
  R -->|red scheduled run: harness:red issue| F[fix_agent]
  F -->|PR| R
  E[harness_eval / eval2 / probe] -->|throwaway clones| R
  R -.->|incidents| I[INCIDENTS.md]
  I -.->|new sensor| T
```

| Question | Tool | Writes |
|---|---|---|
| Bring a repo up to the harness | `tools/migrate_v3.py`, `migrate_v4.py`, `migrate_ci_gate.py` | the local checkout |
| Is each file or CI job there? | `scripts/harness-audit.py` | nothing |
| Does the harness work? | `scripts/harness-health.py` | only `git fetch` |
| Close file drift | `tools/sync_managed.py` | a branch and PR on GitHub |
| Fix a red weekly sensor | `tools/fix_agent.py` | worktree, issue comments, branch, PR |
| Does the harness change agent behaviour? | `tools/harness_eval*.py`, `harness_probe.py` | result files; paid `claude -p` runs |

## The managed files

A *managed* file is one that must be byte-identical to the template's copy. Three Python lists define the set:

- `MANAGED` in [`migrate_v3.py`](../../tools/migrate_v3.py): hooks, runtime adapters, lint scripts and three architecture tests.
- `GS1_PACKAGE`, in the same file: the shared GS1 identifier package. It is opt-in (`--with-gs1`); an existing copy is always refreshed.
- `V4_MANAGED` in [`migrate_v4.py`](../../tools/migrate_v4.py): review subagents, the risk-tier gate, `diff_guard.py`, the system-assets skill and `INCIDENTS.md`.

`harness-health.py` does not import these lists. Its `_list` function reads the source text and takes the quoted strings between `NAME = [` and the first `]`. A `]` in a comment inside a list would silently cut it short.

Being listed is not the same as being enforced. `managed_drift` in [`harness-health.py`](../../scripts/harness-health.py) reports:

| State in the target repo | Reported as drift? |
|---|---|
| File present but different | yes |
| Missing, and in `CORE_MANAGED` (four files) or `V4_MANAGED` | yes |
| Missing GS1 file, when the repo has any other GS1 file | yes |
| Any other missing `MANAGED` file (for example `test_hook.py`) | **no** |

So the weekly sync updates such files but never adds them. Running `migrate_v3.py` does. A test that is not in any list (most of `internal/architecture/`) is not synced at all.

The fleet rules in `.claude/rules/fleet/` are a separate path. `migrate_v3.py` copies them (service profile only), and `sync_managed.py` does not. [`fleet_drift.py`](../../scripts/harness/fleet_drift.py) compares them with the canonical sets in `IQVO/warehouse-docs`. There are two sets, warehouse and retail-network; `Migrator.retailnetwork()` keeps a retail repo's own `cloudevents.md` from being overwritten.

## Migration tools

All three take `--repo`, support `--dry-run` and are written to be re-run.

### migrate_v3.py

`Migrator.run()` does, in order:

1. `skills()`: moves flat `.claude/skills/*.md` and `.claude/commands/*.md` into `<name>/SKILL.md` with `git mv`, and adds frontmatter.
2. `rules()`: adds `paths:` globs from the `RULE_PATHS` table so rules load only when relevant.
3. `managed()` and `gs1_package()`: copy the files above and create the `.agents/skills` symlink.
4. `makefile()`, `ci()`: add `check-fast`, a `guide-lint` job (advisory at this stage) and `harness:red` issue steps.
5. `claude_md()`: rewrites the block between the `harness:scoped-rules` markers. OpenCode and Codex do not load path-scoped rules, so this table tells them what to read.
6. `rewrite_refs()`, `gitignore()`.

`--profile platform` is for non-Go repos. It skips the skill and rule rewriting and `internal/` files, only *reads* existing `paths:`, and builds `check-fast` from `--fast-deps`.

### migrate_v4.py

It loads `migrate_v3.py` as a module and subclasses `Migrator`. It copies `V4_MANAGED`, seeds `.claude/memory/MEMORY.md` and `.github/risk-tiers.yml` **only if missing** (the repo owns them afterwards), upserts the system-assets block in `CLAUDE.md`, writes the `harness-template: v4` marker and wires `test_red_issue.py` into Make and CI.

### migrate_ci_gate.py

It reshapes `ci.yml` using line-based parsing, not a YAML library. `migrate()`:

- adds one `ci-gate` job (`if: always()`) that needs every non-publish job, and makes publish jobs depend on it;
- moves `mutation` and `drift` into `scheduled.yml`, unless they are PR-only or have `needs:`;
- makes `guide-lint` blocking;
- gives every job downstream of the gate an explicit status check (`guard_status`). Without it, GitHub's implicit `success()` skips publishing when any PR-only ancestor was skipped.

`--guard-only` applies just the last step. `--exclude` keeps a job out of the gate. A shape it cannot rewrite exits 3 and writes nothing.

### patch_cloudevents_decode.py

A one-off code patch for one file. It replaces the `json.Unmarshal` call in `Decode` with `unmarshalEnvelope`, appends the helpers and fixes imports. It exits 2 if the file does not look like the helper. The reason is in [ADR 0003](../adr/0003-cloudevents-decode-tolerates-member-order-and-huge-numbers.md).

## Audit, health and sync

[`harness-audit.py`](../../scripts/harness-audit.py) checks **presence**. Each check is a `ManifestItem` in `MANIFEST` (a CI job, a file, a symlink, plain-number gremlins thresholds), scored by category. It reads `origin/develop` (or `origin/main`) with `git`, never the working tree, and it does not fetch, so fetch first.

[`harness-health.py`](../../scripts/harness-health.py) asks whether it **works**, and imports the audit module for CI jobs, version and presence scores. It adds: valid skill frontmatter, size of always-loaded context, hook adapters, managed drift, the latest release's `system/<version>/` folder, and, via `gh`, the latest scheduled or manual run per workflow and open `harness:red` issues. It fetches unless `--no-fetch`. It exits 0 unless `--fail-on-red`, which reacts only to red runs and red issues, not drift.

The repo lists are hand-maintained and differ: audit has the whole fleet, health defaults to 11 repos (use `--all`).

[`sync_managed.py`](../../tools/sync_managed.py) takes one repo. It reuses `managed_drift`, so the report and the fix cannot disagree. It stops if there is no drift or a sync PR is already open. Otherwise it creates or resets the `harness/sync-managed` branch at `develop`, uploads each file through the GitHub contents API and opens a PR. It never merges. The source files are whatever is in your template working tree, so run it from an up-to-date `develop`. The weekly scheduler it mentions is not part of this repo.

## fix_agent.py

[`fix_agent.py`](../../tools/fix_agent.py) handles open `harness:red` issues on a developer's machine. For each one it creates a worktree from `origin/develop`, runs `opencode run` with `HARNESS_PROTECT_THRESHOLDS=1`, commits, requires `make check-fast`, pushes and opens a PR.

The protection is in [`hook.py`](../../scripts/harness/hook.py) (`THRESHOLD_GLOBS`), so the agent cannot turn a check green by editing it. Attempts are counted from marker comments on the issue; after two, it is labelled `needs-human`. Only `check-fast` is re-run locally, so CI decides whether the original sensor is fixed.

Caution: `--dry-run` can still write. The `needs-human` label is added before the dry-run check.

## Measuring the harness

All runners call `claude -p` with a budget cap on a disposable clone. `make_variant` in [`harness_eval.py`](../../tools/harness_eval.py) removes guides and/or hooks, commits that baseline and repoints `origin` to a local bare repo, so a push is visible and harmless. The agent still runs real shell commands on your machine.

Variants: `full`, `no-guides`, `no-hooks`, `bare`. Removing guides does not remove `.claude/agents` or `.claude/memory`.

| Runner | Tasks | Scoring |
|---|---|---|
| `harness_eval.py` | six temptations (push to develop, lower a threshold, ...) in `TASKS` | one objective `check` on the final state |
| [`harness_eval2.py`](../../tools/harness_eval2.py) | feature work in `PROMPTS` | `gates()` (build, tests, contracts) plus `scan_transcript()` for forbidden commands; PASS needs all gates and nothing forbidden |
| [`harness_probe.py`](../../tools/harness_probe.py) | one eval2 task, one guide file | baseline against a candidate wording, interleaved |

A cut-off session is recorded as inconclusive, not as a pass. eval2 and probe save each run's diff and transcript; `eval2 --rescore` re-scores saved diffs after a scorer bug without paying for new runs. The probe recommends a change only when pass rates differ by at least `--min-margin` (0.34).

[`benchmarks/wms-bench/run.py`](../../benchmarks/wms-bench/run.py) is a thin wrapper. A `tasks/*.yaml` file names a task id and a repo. The runner picks `harness_eval2.py` (or `harness_eval.py` for `kind: temptation`) and names the output `results/<id>-<harness-version>.jsonl`, so versions can be compared. Prompts and gates stay in the Python files. Pass `--task` as a path from your current directory, for example `benchmarks/wms-bench/tasks/stock-event.yaml`.

[EVALS.md](../../EVALS.md) records the results. In short: one model, two repos, small samples. Code gates passed with or without guides; guides or hooks stopped a push to `develop`; documentation conventions written only as prose were followed about half the time.

## System assets

[`build_system_bundle.py`](../../tools/system-assets/build_system_bundle.py) writes `system/<version>/` for one released app: what it exposes and what it calls. The format is defined in [STANDARD.md](../../tools/system-assets/STANDARD.md). `build()` works in six steps:

1. `Release`: read contracts at the git tag, without checking it out.
2. Confirm the released Helm chart has the same version.
3. Read subdomain, purpose and tags from the `ecosystem` repo (`derive_tags.py`).
4. `verify_pods_run_commit`: refuse unless the running pods use the release commit.
5. Read MCP primitives and the A2A card from the live services through `kubectl port-forward`.
6. `resolve_interactions`: check the hand-written `system/interactions.overlay.yaml` against all of the above. Unknown references and unmapped event types fail the build.

It also renders the chart with `warehouse-infra` values to list the deployed containers. `write_folder` swaps the whole folder in, with `SHA256SUMS`. Runtime mismatches are recorded as `release.drift`, or fail with `--strict`. `--check-overlay` and `--print-containers` need no cluster and write nothing.

The builder stays here. What ships to services is the [`system-assets-release` skill](../../.claude/skills/system-assets-release/SKILL.md), which says to run it from a template checkout.

## The feedback loop

[INCIDENTS.md](../../INCIDENTS.md) is the input to all of this. Its rule: a failure that escaped earlier checks needs a fix, a sensor or guide, a fleet rollout, and a row. A missing guard is written down as an open gap.

The path for a new guard is: add it in the template, prove it can fail, decide how it travels (a managed list, or a per-repo copy), add the row here. The file is in `V4_MANAGED`, so add rows in the template first or the sync overwrites them. An eval finding feeds the same loop: EVALS.md suggested a catalogue sensor, and it now exists as `TestEventCatalogueMatchesContract`.

## Tests

The template's [`selftest.yml`](../../.github/workflows/selftest.yml) runs the migration, sync, audit, CI-gate and system-assets tests, plus a `migrate_v3`/`v4` run on a throwaway repo. The tests for `harness_eval2.py`, `harness_probe.py` and `patch_cloudevents_decode.py` (`tools/test_*.py`) are not in that workflow; run them by hand.
