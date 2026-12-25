# Architecture tests and reference code

This page walks through the Go in this repository. For the reason behind each rule (the incidents), read
[HARNESS.md, fitness functions](../../HARNESS.md#fitness-functions-and-the-incidents-that-motivated-them).

The template is not a service: it has no `cmd/`, and its only adapters are the observability packages. It ships Go
that services receive.

| Path | What it is | Compiled here? |
|---|---|---|
| [`internal/architecture/`](../../internal/architecture/) | Fitness tests: `go test` files that inspect the source tree | yes |
| [`internal/domain/shared/gs1/`](../../internal/domain/shared/gs1/) | The one piece of shared domain code | yes |
| [`internal/adapters/`](../../internal/adapters/) | Observability packages every scaffold keeps ([guide](../observability.md)) | yes |
| [`templates/`](../../templates/) | `*.tmpl` files a service renders or copies | only via self-tests |

[`go.mod`](../../go.mod) carries `arch-go` (import rules), `pgregory.net/rapid` (property tests) and what the
observability packages need (OpenTelemetry, chi, pgx). Code that needs a Kafka client or the CloudEvents SDK exists
only in templates and fixtures.

## Three ways a test checks the code

```mermaid
flowchart LR
  S[Service source] --> A["arch-go<br/>package import graph"]
  S --> B["go/parser + go/ast<br/>syntax trees"]
  S --> C["line or regex scan<br/>literal text"]
  A --> T[go test ./internal/architecture/...]
  B --> T
  C --> T
```

All paths are relative to `internal/architecture/` (`".."` is `internal/`, `"../.."` is the module root).
None of the sensors needs a running server, a database or a broker.

### 1. arch-go: who may import whom

[`architecture_test.go`](../../internal/architecture/architecture_test.go) loads the module and declares one rule per
subtest. `.` is the path separator in patterns.

```go
rule := &configuration.DependenciesRule{
    Package: "**.internal.domain.**",
    ShouldOnlyDependsOn: &configuration.Dependencies{
        Internal: []string{"**.internal.domain.**"},
    },
}
```

`TestHexagonalArchitecture` has six rules: domain imports only domain; application only domain and application;
inbound and outbound adapters never import each other (two rules); nothing under `internal/` imports `cmd/`; and
`application/ports` contains only interfaces. `TestMCPAdapterDependencyRule` in
[`fitness_test.go`](../../internal/architecture/fitness_test.go) adds: the MCP adapter imports only itself,
application and domain, and nothing under `internal/` imports it.

> **`modulePath` must match `go.mod`.** arch-go finds no packages under a wrong module path and **passes**.
> [`new-service.sh`](../../scripts/new-service.sh) sets both to `github.com/claudioed/<directory name>`, and
> `TestModulePathMatchesGoMod` fails when they differ. In the template itself the placeholder stays and the test skips.

### 2. Syntax trees and text scans

arch-go only sees imports. The other rules parse files with `go/parser` or read them line by line. Most skip
`_test.go` files (the integration-test sensors read them on purpose).

**Text scans** ([`fitness_test.go`](../../internal/architecture/fitness_test.go))

| Test | Fails when |
|---|---|
| `TestNoAuthMiddlewareReintroduced` | a non-comment line under `adapters/inbound` contains `"Bearer ` or a known JWT library path |
| `TestKafkaConsumerGroupNeverHardcodedInline` | a line under `internal/` matches `GroupID: "literal"` |
| `TestKafkaIntegrationTestsUseTestcontainers` | a Kafka `_integration_test.go` reads `KAFKA_BROKERS`, hardcodes `localhost:9092`, or does not import the testcontainers Kafka module |
| `TestPostgresIntegrationTestsUseTestcontainers` | an integration test reads `DATABASE_URL` or `ANALYTICS_DATABASE_URL`, skips on it, or uses pgx or `database/sql` with no testcontainers Postgres import in the package |
| `TestNoEventEnvelopeToggleOrFlatEnvelope` | code names `EVENT_ENVELOPE_MODE` / `EnvelopeMode`, or one file has both `event_id` and `event_type` JSON tags |

**Events, outbox and Kafka**

| File / test | What it detects, and how |
|---|---|
| [`events_fitness_test.go`](../../internal/architecture/events_fitness_test.go) `TestCloudEventsOnly` | kafka-go is imported but no file imports `cloudevents/sdk-go`; or the envelope toggle returns |
| same file, `TestReplayConsumersSetCommitInterval` | a `ReaderConfig` whose `GroupID` is a `...Unique...Group()` call lacks `CommitInterval` |
| [`catalogue_fitness_test.go`](../../internal/architecture/catalogue_fitness_test.go) | an event type this service declares in `apis/asyncapi.yaml` is missing from its `*cloudevents*.md` ADR |
| [`kafka_writer_acks_fitness_test.go`](../../internal/architecture/kafka_writer_acks_fitness_test.go) | a `kafka.Writer{}` literal has no `RequiredAcks` (the default is no acknowledgement) |
| [`kafka_writer_topic_fitness_test.go`](../../internal/architecture/kafka_writer_topic_fitness_test.go) | a package sets `Topic` on both a Writer and a Message; `//kafka:fixed-topic-writer <reason>` exempts a writer unless such a message is provably written through it |
| [`kafka_dlq_shutdown_fitness_test.go`](../../internal/architecture/kafka_dlq_shutdown_fitness_test.go) | a consumer function dead-letters without checking `ctx.Err()` or `context.Canceled`; `//dlq:deterministic <reason>` exempts a call |
| [`outbox_relay_cap_fitness_test.go`](../../internal/architecture/outbox_relay_cap_fitness_test.go) | `cmd/` calls `NewOutboxRelay` without `WithMaxAttempts` |

**Layout, runtime and agent surfaces**

| File | What it detects |
|---|---|
| [`no_go_files_at_root_fitness_test.go`](../../internal/architecture/no_go_files_at_root_fitness_test.go) | any `.go` file at the repository root |
| [`runtime_no_memory_fitness_test.go`](../../internal/architecture/runtime_no_memory_fitness_test.go) | `cmd/` imports `adapters/outbound/memory` (test doubles only) |
| [`mcp_authority_fitness_test.go`](../../internal/architecture/mcp_authority_fitness_test.go) | an MCP tool or A2A skill without an authority level L1 to L4; a non-read-only tool below L3; L4 without an `//authority:L4 <adr>` comment; an MCP server without a resource and a prompt |
| [`mcp_optional_inputs_test.go`](../../internal/architecture/mcp_optional_inputs_test.go) | an input field described as "optional" without `omitempty` (the SDK then marks it required) |

A declared level must be readable statically. This is the accepted shape:

```go
func authorityMeta(level string) mcp.Meta { return mcp.Meta{authorityMetaKey: level} }
// ...
&mcp.Tool{Name: "get_x", Annotations: &mcp.ToolAnnotations{ReadOnlyHint: true},
    Meta: authorityMeta(authorityL1)}
```

[`violation_test.go`](../../internal/architecture/violation_test.go) formats failures as RULE / DETAILS / WHY / FIX.
Only the events and catalogue tests call it; the arch-go rules print the raw arch-go result.

### Skips are part of the design

A sensor with nothing to check calls `t.Skip` (no `cmd/`, no consumers, no MCP adapter). Several then refuse to
pass on an empty result: the dead-letter, MCP and outbox tests fail if the directory exists but the scan finds
nothing. In this repository many of these tests skip or have nothing to scan, so `go test -v` shows which rules actually ran.

## The "SensorBites" pattern

A test that never fails looks the same as a test that passes. So a sensor is split into a pure detector and two
callers: one runs it over the real tree, the other over deliberately bad and good inputs.

```go
func TestNoGoFilesAtRepoRoot(t *testing.T)            { /* goFilesAtRoot("../..") must be empty */ }
func TestNoGoFilesAtRepoRootSensorBites(t *testing.T) { /* temp trees: "main.go" must be reported */ }
```

The inputs come in three forms:

1. **Source strings** parsed in memory (runtime and Kafka writer sensors). They include traps that must pass, such
   as a comment naming the forbidden package.
2. **Fixture trees** written with `t.TempDir()` (root layout, Postgres, MCP authority).
3. **A whole scratch module** that is rendered, vetted and tested with `go test` (the template self-tests below).

Not every rule has one. The arch-go rules, the no-auth, consumer-group, Kafka testcontainers and envelope scans,
and both tests in `events_fitness_test.go` have no self-test. Add one when you change them.

## `testdata/` and the template self-tests

`testdata/` holds `*.go.txt` files, so the Go tool does not compile them as part of this module. Two tests render
templates with them. Both skip in a scaffolded service (no `ci.yml.template`).

| Self-test | Fixtures | Proves |
|---|---|---|
| [`idempotency_template_test.go`](../../internal/architecture/idempotency_template_test.go) | [`testdata/idempotency/`](../../internal/architecture/testdata/idempotency/): a toy middleware; `TOY_MUTATION` breaks it, `TOY_SHAPE` picks a fix | the template is green on a correct toy, red on each mutation, and names no database driver |
| [`agent_readonly_template_test.go`](../../internal/architecture/agent_readonly_template_test.go) | [`testdata/agentreadonly/`](../../internal/architecture/testdata/agentreadonly/): a toy MCP + A2A service | planted write paths turn the sensor red, and weakening the sensor turns its bite tests red |

## Reference templates

### [`templates/cloudevents/`](../../templates/cloudevents/)

The single home for the event envelope. `new-service.sh` renders it into `internal/adapters/kafka/cloudevents/`
when you give it event arguments. The API is `New(Spec)`, `Decode([]byte)` and `ContentTypeHeader()`; every
`Decode` failure wraps `ErrNotCloudEvent`, which a consumer must dead-letter or skip, not retry.
When the CloudEvents SDK fails on a number too large for `float64` inside `data`, `Decode` retries without `data`
and re-attaches the raw bytes ([ADR 0003](../adr/0003-cloudevents-decode-tolerates-member-order-and-huge-numbers.md)).
The tests include round-trip properties and `FuzzDecode`.

### [`templates/idempotency/`](../../templates/idempotency/)

Each problem type declares a replay class: `FINAL` and `OUTCOME` answers are stored and replayed, `RETRYABLE`
ones release the key. `replay_classes_test.go.tmpl` is copied unchanged apart from three placeholders. You write
only the wiring file, which returns six closures (`replayOps`), so the test never names your store.
Guide: [idempotency-replay-classes.md](../idempotency-replay-classes.md).

### [`templates/architecture/`](../../templates/architecture/)

For MCP or A2A surfaces that must stay read-only. The authority test checks what a tool *declares*; this one checks
what its code can *reach*: an allowlist of identifiers, forbidden imports, no write-named methods, no raw database
driver, and an exact `Reads` interface. Copy two files unchanged and fill in the config file. See
[HARNESS.md, agent authority](../../HARNESS.md#agent-authority-declarations).

### [`templates/contracts/`](../../templates/contracts/)

Skeletons for consumer contract tests against a byte copy of a producer's spec: REST (R1 to R4) and events (E1 to
E4). [`pinned.example.json`](../../contracts/pinned.example.json) shows how a copy is registered so CI can detect
drift. These are **starting points, not working tests**: nothing here compiles them, helpers are left for you to
write, and the event tests decode with plain `json.Unmarshal` until you call your real decoder. Two known problems
in the REST skeleton: in `TestFieldsWeReadAreSpecified`, `name.Value` does not compile (`Required` is `[]string` in
kin-openapi), and `case &openapi3.Types{...}` compares pointers, so the type check never matches. Fix both when you
copy it. Guide: [contract-testing.md](../contract-testing.md).

## The GS1 package

Pure domain code (standard library only) for the product and carton identifiers every service must accept or reject
identically. Start with [`doc.go`](../../internal/domain/shared/gs1/doc.go).

| File | Content |
|---|---|
| `check.go` | `Mod10CheckDigit`, `ValidMod10` |
| `gtin.go`, `sscc.go`, `gln.go` | value objects with a private field, built only through validating parsers; `BuildSSCC` |
| `scan.go`, `scan_fields.go` | `ParseScan` / `ParseScanAt`: barcode input to a `Scan`, driven by the `aiTable` map |
| `errors.go` | sentinel errors; every scan error matches `ErrInvalidScan` |
| `checksum_test.go` | a SHA-256 over the other `.go` files, so a local edit in a service fails |

A scaffold drops the package unless you run it with `WITH_GS1=1`. Change it only here, then update `sourceDigest`
([HARNESS.md, GS1](../../HARNESS.md#shared-domain-code-the-gs1-identification-package)). Because a new file would
change the digest, the extra property and fuzz tests live outside it, in
[`tools/gs1pbt/`](../../tools/gs1pbt/PBT.md).

## Run it

```bash
go test ./internal/architecture/ -v        # includes the template self-tests; takes about a minute
go test ./internal/domain/shared/gs1/ ./tools/gs1pbt/
```

## Further reading

- Decisions: [ADR 0001](../adr/0001-harness-direction-from-oreilly-review.md),
  [ADR 0002](../adr/0002-risk-tiered-review-gate.md),
  [ADR 0003](../adr/0003-cloudevents-decode-tolerates-member-order-and-huge-numbers.md)
- Producer-side spec checks: [spec-breaking-kit.md](../spec-breaking-kit.md)
- Agent GitHub identity: [runbook-agent-identity.md](../runbook-agent-identity.md)
