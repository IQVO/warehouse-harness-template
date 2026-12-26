package pgtrace

import (
	"context"
	"fmt"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
)

// The query span keeps the SQLSTATE and nothing of the message, which quotes values.
func TestTraceQueryEnd_RedactsTheErrorOnTheSpan(t *testing.T) {
	const secret = "jane.doe"
	config, err := pgxpool.ParseConfig("postgres://u:p@127.0.0.1:1/db")
	if err != nil {
		t.Fatal(err)
	}
	pool, err := Instrument(context.Background(), config) // lazy: no server is needed.
	if err != nil {
		t.Fatalf("Instrument: %v", err)
	}
	defer pool.Close()
	tracer, ok := config.ConnConfig.Tracer.(Tracer)
	if !ok {
		t.Fatalf("pool tracer = %T, want pgtrace.Tracer", config.ConnConfig.Tracer)
	}

	rec := tracetest.NewSpanRecorder()
	provider := sdktrace.NewTracerProvider(sdktrace.WithSpanProcessor(rec))
	ctx, _ := provider.Tracer("test").Start(context.Background(), "query")
	cause := &pgconn.PgError{Code: "22P02", Message: `invalid input: "` + secret + `"`}
	tracer.TraceQueryEnd(ctx, nil, pgx.TraceQueryEndData{Err: fmt.Errorf("query: %w", cause)})

	spans := rec.Ended()
	if len(spans) != 1 {
		t.Fatalf("spans = %d, want 1", len(spans))
	}
	dump := fmt.Sprint(spans[0].Status(), spans[0].Events(), spans[0].Attributes())
	if strings.Contains(dump, secret) || !strings.Contains(dump, "22P02") {
		t.Errorf("span = %s", dump)
	}
}
