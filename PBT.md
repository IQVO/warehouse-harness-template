# Property-based and fuzz tests

> Fleet rule: `.claude/rules/fleet/property-and-fuzz-testing.md`. Run: `make prop`, `make fuzz-smoke`.

## Fuzz targets (Go native fuzzing)

| Target | Package | Input | Contract |
|---|---|---|---|
| `FuzzXxx` | `internal/...` | what it decodes | never panics, typed error |

## Properties (pgregory.net/rapid)

| Test | Package | Property |
|---|---|---|
| `TestXxxProp` | `internal/domain/...` | the invariant it holds for every command sequence |

## Not covered, and why

- (list decoders and aggregates without a target yet, with the reason)

## Findings

- (real bugs these tests found: what, fixed in which PR, regression seed path)
