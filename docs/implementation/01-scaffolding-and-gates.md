# Scaffolding and quality gates

This page explains how this repository turns into a Go service, and what then stops bad changes. It is a
walkthrough of the code. [HARNESS.md](../../HARNESS.md) is the reference for each sensor's purpose and cost.

## The idea

You do not import this template. You copy it, run one script inside the copy, and the copy becomes your
service. From then on the same checks run at several distances from your keyboard:

| Layer | File | When it runs |
|---|---|---|
| Agent hooks | [`scripts/harness/hook.py`](../../scripts/harness/hook.py) | While a coding agent works |
| Git hooks | [`lefthook.yml`](../../lefthook.yml) | On commit and push |
| Make targets | [`Makefile`](../../Makefile) | When you call them (hooks and CI call some) |
| CI | [`ci.yml.template`](../../.github/workflows/ci.yml.template) | On push and pull request |
| Scheduled | `scheduled.yml`, `fuzz-nightly.yml`, `codeql.yml` | Weekly or nightly |

## From template to service

```bash
git clone https://github.com/IQVO/warehouse-harness-template my-service
cd my-service && rm -rf .git && git init
bash scripts/new-service.sh inventory stock                          # no Kafka
bash scripts/new-service.sh inventory stock wms inventory-storage    # with Kafka
```

The arguments are the service name, the richest domain aggregate package (the mutation testing target) and,
for Kafka services, the event subdomain, context and optional namespace. The repository name is not an
argument: [`new-service.sh`](../../scripts/new-service.sh) takes it from the current directory name.

```mermaid
flowchart TD
    A[Check arguments and namespace] --> B[Activate .template workflows]
    B --> C[Delete template-only files]
    C --> D{Event args given?}
    D -- yes --> E[Generate CloudEvents helper]
    D -- no --> F[Render CLAUDE.md, link AGENTS.md]
    E --> F
    F --> G[Copy Dockerfile, .dockerignore, release checklist]
    G --> H[Substitute placeholders]
    H --> I[Print leftover placeholders]
```

Step by step:

1. **Validate.** The script takes 2, 4 or 5 arguments. For `warehouse` (default) the subdomain must be `wms`
   or `wes`. For `retailnetwork` it must be `commerce`, `logistics`, `partner` or `storefront`. It exits before
   changing anything if this fails.
2. **Activate workflows.** `ci.yml.template`, `fuzz-nightly.yml.template` and `scheduled.yml.template` lose
   their suffix. They carry it so GitHub does not run them in the template, which has no service code.
3. **Delete template-only files:** `selftest.yml`, `tools/`, `benchmarks/`, `scripts/harness-audit.py`,
   `scripts/harness-health.py`, the self-test and the scaffolder itself.
4. **GS1 package.** `internal/domain/shared/gs1` is removed unless you set `WITH_GS1=1`.
5. **CloudEvents helper.** With event arguments, `sed` renders
   [`templates/cloudevents/`](../../templates/cloudevents/) into `internal/adapters/kafka/cloudevents/`. The
   namespace decides whether `source` and `dataschema` use the repository name (`warehouse`) or the context
   (`retailnetwork`).
6. **Agent guide.** See the next section.
7. **Packaging.** See [Packaging](#packaging-and-ci-blocks).
8. **Placeholders.** `{{SERVICE}}`, `{{SERVICE_REPO}}` and `{{RICHEST_AGGREGATE}}` are replaced in `Makefile`,
   `ci.yml` and `internal/architecture/architecture_test.go`. The package name in `apis/tooling/` becomes
   `<repo>-api-lint-tooling`.

The script's final `grep '{{'` is noisy: it also lists GitHub `${{ ... }}` expressions, docs and Go test
literals. The line that needs action is in `.gremlins.yaml`.

### What you still have to do

- **Rename the Go module.** The template already has a `go.mod` named
  `github.com/claudioed/warehouse-harness-template`, and the script does not change it. Run
  `go mod edit -module github.com/IQVO/<repo>` (`go mod init` fails because the file exists). Until you do,
  `TestHexagonalArchitecture` looks for `github.com/IQVO/<repo>`, finds nothing and passes even when a layer
  rule is broken.
- Fill in the `FILL IN` markers in `CLAUDE.md` and the skeletons under `.claude/rules/`.
- Run `lefthook install`.
- Measure mutation scores and set the thresholds (see [Configuration](#configuration-files)).
- Work through `docs/before-first-release.md`.

## How CLAUDE.md is rendered

[`CLAUDE.md.template`](../../CLAUDE.md.template) is the guide every new service starts with. The script:

- drops the `TEMPLATE-HEADER` comment;
- keeps the `<!-- kafka:start -->` block (removing only the markers) for Kafka services, and deletes the whole
  block otherwise. The block holds the CloudEvents and outbox rules;
- substitutes the six name and event placeholders;
- deletes the template's own `CLAUDE.md`, writes the new one and makes `AGENTS.md` a symlink to it;
- deletes `CLAUDE.md.template`, so a second run cannot overwrite what you filled in.

## Proving the scaffold works

[`scripts/scaffold-selftest.sh`](../../scripts/scaffold-selftest.sh) copies the template into temporary
directories, scaffolds them and checks the result. A check that never fails proves nothing, so most sensor cases
plant a violation, expect red, fix it and expect green. It checks:

- template-only files are gone, workflows are activated, packaging files have no placeholders;
- `CLAUDE.md`, the `AGENTS.md` symlink, the API lint lockfile, and repo lint rules R12 (guide files) and R13
  (pinned CI);
- `guide_lint` turns red on a reference to a missing path;
- the sensors for in-memory adapters in `cmd/`, Go files at the root, and MCP/A2A authority declarations;
- `WITH_GS1=1`, both event namespaces and rejection of an invalid tier.

It does not run the hexagonal rules or the rendered CI workflow. That is why the two problems noted on this
page (module name, `pinned-contracts`) do not make it fail.

## Packaging and CI blocks

[`templates/packaging/`](../../templates/packaging/) holds what a service needs before its first release:

- `Dockerfile.tmpl` builds every directory under `cmd/` and runs `./api` as a non-root user.
- `dockerignore.tmpl` keeps docs, charts and agent tooling out of the image context.
- `before-first-release.md.tmpl` is the checklist written to `docs/`.
- [`charts/`](../../templates/packaging/charts/README.md) is an optional way to run MCP and A2A in one pod.

The first three are applied automatically and never overwrite an existing file. **No Helm chart is
generated.** You write `charts/<repo>/`, usually by copying a sibling service.

[`templates/ci/spec-breaking.job.yml`](../../templates/ci/spec-breaking.job.yml) is for *existing* services.
[`spec_breaking_render.py`](../../scripts/harness/spec_breaking_render.py) fills its two action tokens with the
SHAs the target already pins and inserts the job. New services already have the job in `ci.yml`.

## Make targets

The Makefile is the local definition of the gates. CI calls `make coverage`, `prop`, `fuzz-smoke` and
`mutation`; other CI jobs repeat the commands.

| Target | What it does |
|---|---|
| `build`, `vet`, `fmt`, `fmt-check`, `lint` | Go build, vet, gofmt and golangci-lint |
| `test` | `go test ./... -race` |
| `coverage` | Fails below 90% over `internal/domain` and `internal/application`. The only definition of that scope |
| `bdd`, `arch-test` | godog features (`TestFeatures`); the fitness tests in `internal/architecture` |
| `integration` | Tests tagged `integration` (needs Docker) |
| `mutation`, `mutation-full` | gremlins on the richest aggregate; on the whole domain |
| `vuln` | govulncheck |
| `prop`, `fuzz-smoke` | [`prop.sh`](../../scripts/prop.sh): rapid tests named `Prop` at 1000 checks. [`fuzz-smoke.sh`](../../scripts/fuzz-smoke.sh): each fuzz target for 10s. Both fail if they find none |
| `check-fast` | `fmt-check`, `vet`, `arch-test`, then tests of changed packages |
| `check`, `check-all` | `fmt-check vet build lint test`; plus `coverage arch-test bdd` |
| `guide-lint`, `harness-test` | Lint the agent guides; test the harness scripts |

`check-fast` is what the agent's Stop hook runs. The hooks are wired in `.claude/settings.json`,
`.codex/hooks.json` and `.opencode/plugins/harness.ts`. They also block dangerous commands and run gofmt and vet
after edits.

## Git hooks

[`lefthook.yml`](../../lefthook.yml) only calls Make. Pre-commit runs `fmt-check`, `vet` and `lint`. Pre-push
runs `make check`. Neither needs a database. Each clone must run `lefthook install` once.

## CI

`ci.yml` runs on pushes and pull requests to `main` and `develop`.

```mermaid
flowchart LR
    subgraph checks [Checks, in parallel]
      S[Static: lint, complexity, file-length, arch-test, guide-lint]
      T[Tests: test, bdd, integration, prop-fuzz, mutation-fast]
      C[Contracts and docs: api-lint, pinned-contracts, spec-breaking, docs-api-drift]
      D[Security and packaging: vuln, trivy-scan, helm-lint, chart-tests, web]
    end
    S --> G[ci-gate]
    T --> G
    C --> G
    D --> G
    G -- push to main --> P[docker-publish] --> R[release]
```

Things that are not obvious from the job names:

- `file-length` limits production Go files to 300 code lines. It blocks only for files touched by a PR into
  `develop`; elsewhere it reports.
- `helm-lint`, `spec-breaking` and `trivy-scan` run only on pull requests.
- `spec-breaking` diffs `apis/openapi*.yaml` with a checksum-verified `oasdiff`, and `apis/asyncapi.yaml` with
  [`asyncapi_breaking.py`](../../scripts/harness/asyncapi_breaking.py).
- **`ci-gate`** always runs, needs all 19 check jobs and fails if any is not `success` or `skipped`. Add a new
  check to its `needs` list.
- `docker-publish` and `release` state `!cancelled()` and check their need's result. A plain `if:` would skip
  them, because some jobs upstream of the gate are skipped on a push.
- `docker-publish` pushes to GHCR, signs the image and attaches an SBOM. `release` bumps the patch version,
  publishes the chart, tags and creates a GitHub release.

A fresh scaffold is red by design: `web`, `docs-api-drift`, the chart and the API specs do not exist yet. Add
the part, or delete the job **and its entry in `ci-gate`'s `needs`**.

**Known defect:** `pinned-contracts` has `if: hashFiles('contracts/pinned.json') != ''` at job level. GitHub
does not allow `hashFiles` there, and `actionlint` rejects the rendered file. GitHub rejects a workflow with
this kind of error as a whole. Move the existence test into a step before relying on this CI.

## The other workflows

| Workflow | Trigger | What it does |
|---|---|---|
| [`scheduled.yml`](../../.github/workflows/scheduled.yml.template) | Mondays 06:00 UTC | Full mutation run, and a `drift` job (dead code, `go mod tidy -diff`, knip, coverage quality). Failures open a `harness:red` issue. `drift` expects a `web/` directory |
| [`fuzz-nightly.yml`](../../.github/workflows/fuzz-nightly.yml.template) | Daily 03:30 UTC | Lists fuzz targets, splits them with [`fuzz_split.py`](../../scripts/fuzz_split.py) (at most 6 per shard), fuzzes 5m each, reports once |
| [`risk-tier.yml`](../../.github/workflows/risk-tier.yml) | PR events and reviews | Labels the PR `risk:low`, `medium` or `high` and checks the evidence sections in the PR body |
| [`codeql.yml`](../../.github/workflows/codeql.yml) | Push, PR, Mondays 07:00 UTC | CodeQL `security-extended` for Go. Skips docs and Markdown changes |
| [`selftest.yml`](../../.github/workflows/selftest.yml) | Push, PR | The template's own gate: harness script tests, fitness tests, the scaffold self-test, property and fuzz tests. Not copied |

`risk-tier` uses `pull_request_target` safely: the workflow and tier config come from the base branch, the
classifier from the template, and PR code is only read. A missing evidence section turns the job red.

## Configuration files

- [`.golangci.yml`](../../.golangci.yml): the standard linters plus `gosec`, `gocritic` and complexity limits
  (cyclomatic 15, cognitive 20, 80 lines or 50 statements per function, nesting 5). `revive` is configured for
  file length but enabled only by the `file-length` job.
- [`.gremlins.yaml`](../../.gremlins.yaml): one worker, generous timeout, and both thresholds at `0`. **The
  mutation gate therefore never fails until you set them.** Run `make mutation-full`, then set each value
  just below the measured one, as a plain number (a quoted string is read as 0).
- [`risk-tiers.yml`](../../.github/risk-tiers.yml): path globs for each tier. Workflows, harness scripts, the
  Makefile, linter config, migrations and fitness tests are `high`. Approval is reported but not enforced
  (`enforce_approval: false`).
- [`dependabot.yml`](../../.github/dependabot.yml): weekly updates for Go modules, GitHub Actions and
  `apis/tooling`. CodeQL actions are grouped so they move together.
