package architecture

import (
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

// Observability standard v2 (docs/observability.md): every binary under cmd/
// calls telemetry.Setup, every JSON log handler carries trace ids, every
// pgxpool is traced and every outbound HTTP client propagates context.
var (
	jsonHandler    = regexp.MustCompile(`slog\.NewJSONHandler\(`)
	wrappedHandler = regexp.MustCompile(`telemetry\.WithTraceContext\(\s*slog\.NewJSONHandler\(`)
	httpClient     = regexp.MustCompile(`\bhttp\.(Client\{|DefaultClient\b)`)
)

// sourceViolations returns what one production Go file breaks.
func sourceViolations(src string) []string {
	var out []string
	if len(jsonHandler.FindAllString(src, -1)) > len(wrappedHandler.FindAllString(src, -1)) {
		out = append(out, "WHAT: slog JSON handler without trace ids. WHY: log lines cannot be joined to traces. "+
			"FIX: wrap it in telemetry.WithTraceContext(...)")
	}
	untraced := strings.Contains(src, "pgxpool.NewWithConfig(") && !strings.Contains(src, "otelpgx.NewTracer()")
	if untraced || strings.Contains(src, "pgxpool.New(") {
		out = append(out, "WHAT: pgxpool without a tracer. WHY: queries are invisible in traces. "+
			"FIX: open the pool with pgtrace.Instrument")
	}
	if httpClient.MatchString(src) && !strings.Contains(src, "otelhttp.NewTransport(") {
		out = append(out, "WHAT: HTTP client without otelhttp. WHY: the trace stops at this call. "+
			"FIX: set Transport to otelhttp.NewTransport(...)")
	}
	return out
}

// binaryViolations returns what one cmd/<name> package (all its source) lacks.
func binaryViolations(src string) []string {
	var out []string
	for _, call := range []string{"telemetry.Setup(", "telemetry.WithTraceContext("} {
		if !strings.Contains(src, call) {
			out = append(out, "WHAT: binary never calls "+call+"...). WHY: it starts without observability. "+
				"FIX: wire it as docs/observability.md shows")
		}
	}
	return out
}

// productionSources maps every non-test .go file under root to its content; a
// missing root (a scaffold with no cmd/ yet) is empty.
func productionSources(t *testing.T, root string) map[string]string {
	t.Helper()
	sources := map[string]string{}
	err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return err
		}
		b, err := os.ReadFile(path)
		sources[path] = string(b)
		return err
	})
	if err != nil && !os.IsNotExist(err) {
		t.Fatal(err)
	}
	return sources
}

func TestObservability(t *testing.T) {
	cmd := productionSources(t, "../../cmd")
	binaries := map[string]string{}
	for path, src := range cmd {
		binaries[filepath.Dir(path)] += src
	}
	for dir, src := range binaries {
		for _, v := range binaryViolations(src) {
			t.Errorf("%s: %s", dir, v)
		}
	}
	for _, sources := range []map[string]string{cmd, productionSources(t, "..")} {
		for path, src := range sources {
			for _, v := range sourceViolations(src) {
				t.Errorf("%s: %s", path, v)
			}
		}
	}
}

func TestObservabilitySensorBites(t *testing.T) {
	for _, bad := range []string{
		`slog.New(slog.NewJSONHandler(os.Stdout, nil))`,
		`pgxpool.New(ctx, url)`,
		`pgxpool.NewWithConfig(ctx, cfg)`,
		`&http.Client{Timeout: time.Second}`,
		`http.DefaultClient.Do(req)`,
	} {
		if len(sourceViolations(bad)) != 1 {
			t.Errorf("%q passed", bad)
		}
	}
	wired := `telemetry.Setup(ctx); slog.New(telemetry.WithTraceContext(slog.NewJSONHandler(os.Stdout, nil)))`
	if v := slices.Concat(binaryViolations(wired), sourceViolations(wired)); len(v) != 0 {
		t.Errorf("a wired binary failed: %v", v)
	}
	if len(binaryViolations(`func main() {}`)) != 2 {
		t.Error("an unwired binary passed")
	}
}
