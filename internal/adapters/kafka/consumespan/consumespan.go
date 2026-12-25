// Package consumespan is the consumer span of every Kafka consumer: it extracts
// the producer's W3C context from the headers and records the handler's error.
// The span status carries err.Error(): never return an error that quotes the
// payload (CloudEvents DataAs, json and time.Parse errors do).
//
// It imports no Kafka client: Header matches kafka-go's Header, so msg.Headers
// is passed as it is, and a service with no consumer yet carries no broker code.
package consumespan

import (
	"context"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	semconv "go.opentelemetry.io/otel/semconv/v1.43.0"
	"go.opentelemetry.io/otel/trace"
)

// Header is any message header shaped like kafka-go's.
type Header interface {
	~struct {
		Key   string
		Value []byte
	}
}

// Process runs handle for a message of topic inside a "kafka.consume <topic>"
// consumer span whose remote parent is the producer context in headers, and
// records handle's error on it.
//
// live is false while a consumer is replaying a topic's history: those messages
// get no span (every boot would otherwise append thousands of spans to
// long-finished traces), except one that fails. Every other consumer passes true.
//
// The returned context carries the span (when there is one), so the caller's
// log line about the message gets its trace_id and span_id.
func Process[H Header](ctx context.Context, tracerName, topic string, headers []H, live bool, handle func(context.Context) error) (context.Context, error) {
	if !live {
		err := handle(ctx)
		if err == nil {
			return ctx, nil
		}
		spanCtx, span := start(ctx, tracerName, topic, headers)
		fail(span, err)
		span.End()
		return spanCtx, err
	}

	spanCtx, span := start(ctx, tracerName, topic, headers)
	defer span.End()
	err := handle(spanCtx)
	if err != nil {
		fail(span, err)
	}
	return spanCtx, err
}

func start[H Header](ctx context.Context, tracerName, topic string, headers []H) (context.Context, trace.Span) {
	carrier := propagation.MapCarrier{}
	for _, h := range headers {
		header := struct {
			Key   string
			Value []byte
		}(h)
		carrier[header.Key] = string(header.Value)
	}
	return otel.Tracer(tracerName).Start(otel.GetTextMapPropagator().Extract(ctx, carrier),
		"kafka.consume "+topic,
		trace.WithSpanKind(trace.SpanKindConsumer),
		trace.WithAttributes(
			semconv.MessagingSystemKafka,
			semconv.MessagingDestinationName(topic),
			semconv.MessagingOperationName("process"),
		),
	)
}

func fail(span trace.Span, err error) {
	span.RecordError(err)
	span.SetStatus(codes.Error, err.Error())
}
