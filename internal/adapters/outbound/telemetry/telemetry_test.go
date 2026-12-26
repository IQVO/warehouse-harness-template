package telemetry

import (
	"context"
	"testing"
	"time"

	"go.opentelemetry.io/otel"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace/noop"
)

func TestNewResource_IdentifiesTheService(t *testing.T) {
	t.Setenv("ENVIRONMENT", "staging")

	res, err := newResource("svc-mcp", "1.2.3")
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]string{}
	for _, kv := range res.Attributes() {
		got[string(kv.Key)] = kv.Value.AsString()
	}
	for key, want := range map[string]string{
		"service.name":                "svc-mcp",
		"service.version":             "1.2.3",
		"deployment.environment.name": "staging",
	} {
		if got[key] != want {
			t.Errorf("%s = %q, want %q", key, got[key], want)
		}
	}
}

func TestNormalizeEndpoint(t *testing.T) {
	for in, want := range map[string]string{
		"":                       "http://" + DefaultEndpoint,
		"collector:4317":         "http://collector:4317",
		"https://collector:4317": "https://collector:4317",
	} {
		if got := normalizeEndpoint(in); got != want {
			t.Errorf("normalizeEndpoint(%q) = %q, want %q", in, got, want)
		}
	}
}

// A collector that is down must not stop the service from starting.
func TestSetup_InstallsProvidersWithoutACollector(t *testing.T) {
	t.Cleanup(func() { otel.SetTracerProvider(noop.NewTracerProvider()) })

	shutdown, err := Setup(context.Background(), "svc", "", "127.0.0.1:1")
	if err != nil {
		t.Fatalf("Setup: %v", err)
	}
	if _, ok := otel.GetTracerProvider().(*sdktrace.TracerProvider); !ok {
		t.Errorf("tracer provider = %T, want the SDK one", otel.GetTracerProvider())
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	_ = shutdown(ctx) // the flush fails: nothing listens on the endpoint.
}
