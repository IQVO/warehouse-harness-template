# ADR 0004: New services start with the fleet observability standard v2

## Status

Accepted, 2026-12-25.

## Context

The template shipped no telemetry, so a new service started blind and added it later, each in its own shape. The fleet
standard v2 (base: order-management) covers every deployable: OTLP traces and metrics, trace-correlated JSON logs, one
HTTP chain, traced Postgres and HTTP clients, Kafka producer and consumer spans, MCP/A2A spans and business counters.

## Decision

The template ships the parts that do not depend on a service's domain as Go packages under `internal/adapters/`, a
`cmd/api` wiring template, and the fitness test `TestObservability`. `scripts/new-service.sh` keeps them and sets their
module path. The guide is `docs/observability.md`.

- The Kafka span helpers import no Kafka client. Importing one would make the CloudEvents and writer-acks sensors
  fail on a scaffold that has no publisher yet.
- A request that matches no route is logged as `unmatched`, never with its raw path.
- The pgx tracer redacts error text, keeping SQLSTATE.
- The fitness test is not template-MANAGED: existing services adopt the standard in their own PRs, and a synced sensor
  would turn them red before that.

## Consequences

A binary without telemetry fails `make arch-test`. MCP/A2A spans, business counters and chart values depend on what a
service builds, so they stay on its checklist. A fix to these packages does not reach existing services by sync.
