# Reading the implementation

This folder explains how `warehouse-harness-template` works inside. [HARNESS.md](../../HARNESS.md) is the
reference (every guide and sensor, its cost and when it runs); these pages are the walkthrough.

## The repository in one minute

It is a template, not a service. It does three jobs:

1. **Starts a new service.** `scripts/new-service.sh` turns a clone into a repository with gates, hooks and guides.
2. **Keeps existing services in step.** `tools/migrate_v3.py` and `tools/migrate_v4.py` copy the managed files into them.
3. **Checks the work.** Hooks act while a coding agent edits; Python sensors and Go fitness tests act locally and in CI.

```mermaid
flowchart LR
    T[template repository] -->|new-service.sh| N[new service]
    T -->|migrate_v3 / migrate_v4| E[existing services]
    N --> G[hooks, sensors, fitness tests, CI]
    E --> G
    G -->|a failure that slipped through| I[INCIDENTS.md + new guard]
    I --> T
```

## Reading order

| Page | Read it to learn |
|---|---|
| [1. Scaffolding and gates](01-scaffolding-and-gates.md) | What `new-service.sh` does, the Makefile, git hooks and CI workflows |
| [2. Agent runtime and sensors](02-agent-runtime-and-sensors.md) | The agent hooks, the `.claude/` guides and the Python checks |
| [3. Architecture tests and reference code](03-architecture-tests-and-reference-code.md) | The Go fitness tests, `templates/` and the GS1 package |
| [4. Fleet tooling](04-fleet-tooling.md) | Migration, drift sync, harness evaluation and the incident loop |

## Where to find things

| Path | Contents |
|---|---|
| `scripts/` | Scaffolder, its self-test, fleet audit and health reports |
| `scripts/harness/` | Hooks and Python sensors, with their tests |
| `internal/architecture/` | Go fitness tests |
| `internal/domain/shared/gs1/` | The only domain code: an opt-in GS1 package |
| `templates/` | Files a service copies and adapts |
| `tools/`, `benchmarks/` | Template-only tooling; a new service does not receive it |
| `.claude/`, `.codex/`, `.opencode/` | Agent guides and hook adapters |

A new service does not receive this folder: `new-service.sh` removes it, and `scaffold-selftest.sh` checks that.
