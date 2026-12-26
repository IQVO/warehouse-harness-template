package producespan

import (
	"context"
	"errors"
	"testing"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
	"go.opentelemetry.io/otel/trace"
	"go.opentelemetry.io/otel/trace/noop"
)

// testHeader has the shape of kafka-go's Header.
type testHeader struct {
	Key   string
	Value []byte
}

func TestStart_RelayedMessageStaysInTheWriterTrace(t *testing.T) {
	rec := tracetest.NewSpanRecorder()
	otel.SetTracerProvider(sdktrace.NewTracerProvider(sdktrace.WithSpanProcessor(rec)))
	otel.SetTextMapPropagator(propagation.TraceContext{})
	t.Cleanup(func() {
		otel.SetTracerProvider(noop.NewTracerProvider())
		otel.SetTextMapPropagator(propagation.NewCompositeTextMapPropagator())
	})

	writeCtx, write := otel.Tracer("test").Start(context.Background(), "write")
	stored := Headers[testHeader](writeCtx)
	write.End()
	ctx, sent, end := Start(context.Background(), "test", "t", stored)
	end(errors.New("broker down"))

	span := rec.Ended()[1]
	if span.Name() != "kafka.publish t" || span.SpanKind() != trace.SpanKindProducer {
		t.Errorf("span = %s %v", span.Name(), span.SpanKind())
	}
	if span.Parent().SpanID() != write.SpanContext().SpanID() {
		t.Error("producer span is not a child of the context stored in the outbox")
	}
	if span.Status().Code != codes.Error {
		t.Errorf("status = %v, want error", span.Status())
	}
	if len(sent) != 1 {
		t.Fatalf("headers = %v, want one traceparent", sent)
	}
	got := trace.SpanContextFromContext(propagation.TraceContext{}.Extract(context.Background(),
		propagation.MapCarrier{"traceparent": string(sent[0].Value)}))
	if got.SpanID() != trace.SpanContextFromContext(ctx).SpanID() {
		t.Error("the message does not carry the producer span's context")
	}
	if string(stored[0].Value) == string(sent[0].Value) {
		t.Error("the stored headers were overwritten")
	}
}
