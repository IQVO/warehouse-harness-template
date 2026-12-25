# Observability (fleet standard v2)

Applies to every deployable: each long-running binary and job under `cmd/`. Why: `docs/adr/0004-observability-standard-v2.md`.

## What ships with a new service

| Package | Gives |
|---|---|
| `internal/adapters/outbound/telemetry` | `Setup` (OTLP/gRPC traces and metrics, W3C context, Go runtime metrics, flush on shutdown) and `WithTraceContext` (`trace_id`/`span_id` on log lines) |
| `internal/adapters/httpobs` | `UseObservability`: RequestID, span, duration and active requests, request log, recoverer; `/healthz` and `/readyz` excluded |
| `internal/adapters/outbound/pgtrace` | `Instrument`: opens a pgxpool traced by otelpgx, with pool stats and with error text kept off spans |
| `internal/adapters/kafka/producespan` | `Headers` (stored in the outbox row) and `Start` (producer span per published message) |
| `internal/adapters/kafka/consumespan` | `Process` (consumer span per message, errors recorded) |

## Wiring a binary

Start `cmd/api` from `templates/observability/cmd_api_main.go.tmpl` (replace `{{SERVICE_REPO}}`). Every other binary
does the same first three steps: JSON logger wrapped in `telemetry.WithTraceContext`, `LOG_LEVEL`, then
`telemetry.Setup` before any pool or client, with its own `OTEL_SERVICE_NAME`.

```go
// Postgres
config, err := pgxpool.ParseConfig(os.Getenv("DATABASE_URL"))
pool, err := pgtrace.Instrument(ctx, config)

// Outgoing HTTP
client := &http.Client{Transport: otelhttp.NewTransport(http.DefaultTransport)}

// Kafka: store at write time, then publish (kafka-go headers fit as they are)
stored := producespan.Headers[kafka.Header](ctx)
ctx, msg.Headers, end := producespan.Start(ctx, tracerName, msg.Topic, stored)
end(writer.WriteMessages(ctx, msg))

// Kafka: consume
ctx, err = consumespan.Process(ctx, tracerName, msg.Topic, msg.Headers, true, handle)
```

## Still yours to write

- One span per MCP tool call and per A2A skill, errors recorded; a client-chosen name or text never reaches a span.
- Business counters `<context>.<noun>.<verb>` with `outcome`/`reason`, behind a port in `internal/application/ports`.
- Chart: `otel.{enabled,endpoint,serviceName}` rendering `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME`,
  `SERVICE_VERSION` and `ENVIRONMENT` for every component (`docs/before-first-release.md`).
- Use the `*Context` slog calls on request and message paths.

## Data hygiene

No bodies, secrets or personal data in logs or spans. Decode, validation and database errors quote the offending
value: log and record a fixed reason. `url.full` carries the query string of outgoing calls, and the server span
carries the raw request path: keep personal data out of both, or redact it.

## Sensor

`TestObservability` (`internal/architecture/observability_fitness_test.go`) fails on a binary that does not call
`telemetry.Setup` and `telemetry.WithTraceContext`, a JSON handler without the wrapper, an untraced pgxpool, or an
HTTP client without `otelhttp`.
