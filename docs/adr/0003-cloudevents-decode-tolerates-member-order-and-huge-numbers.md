# ADR 0003: CloudEvents Decode tolerates member order and numbers beyond float64

## Status

Accepted, 2026-12-19 (owner: "do it", choosing the template fix over per-repo oracle narrowing).

## Context

Every Kafka consumer in the fleet reads messages through the generated helper
`internal/adapters/kafka/cloudevents/cloudevents.go` (`Decode`), which wraps the CloudEvents Go SDK
(`json.Unmarshal` into `event.Event`, a jsoniter reader). The nightly fuzz runs of 2026-12-19 found that the SDK
mishandles a spec-valid event whose `data` holds a JSON number outside float64 (`1e700`, `1E1000`):

- With `data` before the other members (the order `encoding/json` gives a map: alphabetical), the SDK fails the whole
  envelope (`readNumberAsString: invalid number`), returns an event without the members that follow `data`, or cuts a
  nested `data` short. Putting `data` last is not enough either: a nested object holding such a number is still cut.
- `Decode` wrapped that failure in `ErrNotCloudEvent`. What a consumer does with that sentinel differs. In
  process-path-management it is dead-lettered. In product-content it was logged and acked, so a valid
  `CatalogItemCreated` such as `{"catalogItemId":"sku-9","weight":1E1000}` was silently dropped (a real data-loss bug,
  fixed locally in product-content #89).
- 43 repos carry this helper, in two variants (`%w: %v` in 8, `%w: %w` in 35), and 33 of them have a consumer fuzz
  target with the same oracle. Each can hit the crash on any night.

Alternatives weighed:

1. **Narrow the fuzz oracle in each repo** and keep today's behaviour. 33 PRs, no production change, but valid events
   with a large number keep being rejected, and every consumer keeps its own classification of the rejection.
2. **Reject such events everywhere as poison.** Consistent, but it throws away events that are valid CloudEvents 1.0 and
   that the consumer might apply.
3. **Make `Decode` correct (chosen).** The helper is the single place that must not depend on an SDK defect.

## Decision

1. `Decode` decodes with the SDK first. If that fails, or yields an event that does not validate, and the message is a
   JSON object with exactly one of `data` / `data_base64`, it decodes the object WITHOUT that member and attaches the
   member's raw bytes with `SetData` (base64 decoded for `data_base64`). No number is parsed. The retry is used only when
   it validates; otherwise the first outcome is returned unchanged, so every message the SDK rejected for another reason
   is still `ErrNotCloudEvent`.
2. The change is `unmarshalEnvelope` and `splitData` in `cloudevents.go.tmpl`, plus `cloudevents_order_test.go.tmpl`
   (tests with literals only, so they pass unchanged in every repo). `scripts/new-service.sh` generates both. For the
   existing repos `tools/patch_cloudevents_decode.py` applies the same edit to either Decode variant and is idempotent.
3. Behaviour change, stated plainly: an event with a number beyond float64 in `data` used to be rejected (dead-lettered or,
   in product-content, dropped). It is now delivered to the consumer. A consumer that decodes `data` into a typed struct
   still refuses an out-of-range value there, with its own typed error. A consumer that never reads `data` now projects
   the event.
4. The repo-local workaround in product-content (`decodeEnvelope`, #89) becomes redundant once its helper is patched and
   is removed in that repo's rollout PR.

## Consequences

- No fuzz target needs its oracle loosened: the consumer fuzz oracles that expect poison for a bad `data` hold, because
  the typed decode of `data` fails instead of the envelope.
- `Decode` costs one extra parse of the message only on the failure path.
- The SDK defect remains upstream. When the SDK fixes it, `unmarshalEnvelope` degrades to a no-op (the first decode
  succeeds).
- Rollout: one PR per repo that carries the helper (43), each with the patched file, the new test file, the repo's fuzz
  seed for the failing input where its consumer fuzz target exists, and a PBT.md note.
