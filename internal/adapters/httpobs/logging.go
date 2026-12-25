// Package httpobs is the standard HTTP observability chain shared by every
// HTTP composition root (REST, reports, MCP, A2A).
package httpobs

import (
	"log/slog"
	"net/http"
	"strings"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/go-chi/chi/v5/middleware"
)

// sanitizeForLog strips CR/LF from an attacker-controlled value before it is
// written to a log line, so it cannot forge a second entry (CWE-117).
func sanitizeForLog(s string) string {
	return strings.NewReplacer("\n", "", "\r", "").Replace(s)
}

// RequestLogger emits one structured line per request: method, route
// pattern, status, byte count and duration, plus the RequestID middleware's
// id so a client-reported failure can be found in the logs.
//
// The route PATTERN is logged rather than the raw path, so an id in the
// path never becomes a log dimension.
func RequestLogger(logger *slog.Logger) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			start := time.Now()
			ww := middleware.NewWrapResponseWriter(w, r.ProtoMajor)

			next.ServeHTTP(ww, r)

			route := chiRoutePattern(r)
			logger.InfoContext(r.Context(), "http request",
				"method", sanitizeForLog(r.Method),
				"route", route,
				"status", ww.Status(),
				"bytes", ww.BytesWritten(),
				"duration_ms", time.Since(start).Milliseconds(),
				"request_id", sanitizeForLog(middleware.GetReqID(r.Context())),
			)
		})
	}
}

// chiRoutePattern returns the matched route pattern. A request that matched no
// route is logged as "unmatched": its raw path is attacker-controlled and may
// carry personal data.
func chiRoutePattern(r *http.Request) string {
	if rctx := chi.RouteContext(r.Context()); rctx != nil {
		if pattern := rctx.RoutePattern(); pattern != "" {
			return pattern
		}
	}
	return "unmatched"
}
