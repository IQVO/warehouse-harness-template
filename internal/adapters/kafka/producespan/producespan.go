// Package producespan is the producer side of Kafka trace propagation: the
// outbox stores Headers(ctx) with each event, and whatever writes a message
// wraps the write in Start. Like consumespan it imports no Kafka client: its
// headers are any type shaped like kafka-go's Header.
package producespan

import (
	"context"
	"slices"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	semconv "go.opentelemetry.io/otel/semconv/v1.43.0"
	"go.opentelemetry.io/otel/trace"
)

type header = struct {
	Key   string
	Value []byte
}

// Header is any message header shaped like kafka-go's.
type Header interface {
	~struct {
		Key   string
		Value []byte
	}
}

// Headers returns the W3C context of ctx as message headers, to be stored in
// the outbox row written in the same transaction as the aggregate:
// producespan.Headers[kafka.Header](ctx).
func Headers[H Header](ctx context.Context) []H {
	carrier := propagation.MapCarrier{}
	otel.GetTextMapPropagator().Inject(ctx, carrier)
	headers := make([]H, 0, len(carrier))
	for key, value := range carrier {
		headers = append(headers, H(header{Key: key, Value: []byte(value)}))
	}
	return headers
}

// Start opens the "kafka.publish <topic>" producer span of one message and
// returns the headers to send, carrying its context. The parent is the context
// already stored in headers (an outbox relay), otherwise ctx (a direct
// publish). A dead-letter writer drops the inbound traceparent first, so the
// span is parented to the failed consume span. headers is not modified. Call the
// returned function with the write's error; its text goes on the span, so it
// must not quote the message.
func Start[H Header](ctx context.Context, tracerName, topic string, headers []H) (context.Context, []H, func(error)) {
	carrier := propagation.MapCarrier{}
	for _, h := range headers {
		carrier[header(h).Key] = string(header(h).Value)
	}
	spanCtx, span := otel.Tracer(tracerName).Start(otel.GetTextMapPropagator().Extract(ctx, carrier),
		"kafka.publish "+topic,
		trace.WithSpanKind(trace.SpanKindProducer),
		trace.WithAttributes(
			semconv.MessagingSystemKafka,
			semconv.MessagingDestinationName(topic),
			semconv.MessagingOperationName("publish"),
		),
	)
	// Clone first: the caller's slice may be shared with the outbox row.
	sent := slices.Clone(headers)
	for _, h := range Headers[H](spanCtx) {
		sent = slices.DeleteFunc(sent, func(old H) bool { return header(old).Key == header(h).Key })
		sent = append(sent, h)
	}
	return spanCtx, sent, func(err error) {
		if err != nil {
			span.RecordError(err)
			span.SetStatus(codes.Error, err.Error())
		}
		span.End()
	}
}
