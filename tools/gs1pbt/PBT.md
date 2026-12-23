# Property-based and fuzz tests of warehouse-harness-template's own Go

> Fleet rule: `.claude/rules/fleet/property-and-fuzz-testing.md`. Run: `make prop`, `make fuzz-smoke`.
> The repo-root `PBT.md` is the SKELETON every scaffold starts with (new-service.sh ships it); it stays a
> skeleton on purpose. This file (template-only: `tools/` never reaches a scaffold) is the template's own record.

The template has little Go: the opt-in GS1 package, the managed fitness tests under `internal/architecture/`
and the CloudEvents helper in `templates/cloudevents/*.tmpl`. The scaffold wiring from PRs #98/#100
(`scripts/prop.sh`, `scripts/fuzz-smoke.sh`, Make targets, `prop-fuzz` job and `fuzz-nightly.yml` in the
`.template` files, R14) was verified, not duplicated.

## Where the tests live, and why

- `internal/domain/shared/gs1` is byte-identical in every service (sha256 over every `.go` file in
  `checksum_test.go`, `GS1_PACKAGE` in `tools/migrate_v3.py`). Any new file there changes the digest and
  turns the fleet red. The new tests are in the neighbouring, template-only package `tools/gs1pbt` and use
  the exported API only.
- `templates/cloudevents/cloudevents_test.go.tmpl` is rendered into every Kafka-capable scaffold; its new tests
  are generic over the per-repo constants like the existing ones (stdlib + `pgregory.net/rapid`).

## Fuzz targets (Go native fuzzing)

| Target | Package | Input | Contract |
|---|---|---|---|
| `FuzzParseGTIN` | `tools/gs1pbt` | any string | never panics; ok => 14 digits, check digit valid, not all-zero, zero-left-padded input, String round-trips; error wraps `ErrInvalidGTIN`, value zero |
| `FuzzParseSSCC` / `FuzzParseGLN` | `tools/gs1pbt` | any string | ok => exactly 18 / 13 digits with a valid check digit, String == input; error wraps the sentinel, value zero |
| `FuzzMod10` | `tools/gs1pbt` | any string | `Mod10CheckDigit` refuses exactly what is not 1..17 digits (`ErrInvalidCheckInput`); payload + its digit is `ValidMod10` |
| `FuzzBuildSSCC` | `tools/gs1pbt` | extension, prefix, serial | refuses with `ErrInvalidSSCC` or returns an SSCC that parses and carries its parts |
| `FuzzParseScanAt` | `tools/gs1pbt` | bytes + any reference year (incl. 0, negative, 1<<62) | never panics; error wraps `ErrInvalidScan` with a zero Scan; for a reference year in 0..9999 every returned date is a real calendar date |
| `FuzzParseScan` (existing) | `internal/domain/shared/gs1` | bytes | unchanged |
| `FuzzDecode` | scaffold `internal/adapters/kafka/cloudevents` | any bytes off a topic | never panics; ok => CloudEvents 1.0 with id/source/type, else an error wrapping `ErrNotCloudEvent` (poison, never retried) |
| `FuzzNewDecodeRoundTrip` | scaffold `internal/adapters/kafka/cloudevents` | arbitrary spec fields | `New` refuses or its bytes `Decode`; id, subject and type survive (after the SDK's whitespace trim) |

## Properties (pgregory.net/rapid)

| Test | Package | Property |
|---|---|---|
| `TestMod10Prop`, `TestMod10RejectsNonPayloadProp` | `tools/gs1pbt` | check digit equals an independent implementation; leading zeros do not move it; EVERY single-digit error is detected; non-payloads refused |
| `TestGTINProp`, `TestGTINLengthProp`, `TestGTINRejectsDamagedProp` | `tools/gs1pbt` | `NewGTIN` pads left to 14; all 8/12/13/14-digit spellings are the same value; only those four lengths parse; all-zero refused; damaged check digit and padded whitespace refused; variable-measure = indicator 9 |
| `TestGLNProp`, `TestBuildSSCCProp`, `TestBuildSSCCRefusesBadPartsProp` | `tools/gs1pbt` | GLN/SSCC build and parse round trip; `BuildSSCC` equals the independent layout (extension, prefix, zero-padded serial, check digit) and refuses exactly the out-of-range parts |
| `TestScanElementStringModelProp` | `tools/gs1pbt` | MODEL: a generated label (identity SSCC/GTIN/SSCC+content+count, lot, serial, PO, four dates, two GLNs, elements in any order, GS only after non-final variable elements, with or without `]C1`) parses to exactly the model's `Scan`; years follow an independent "unique year in [ref-49, ref+50]" oracle; DD=00 is the last day of the month |
| `TestScanLegacyYearProp` | `tools/gs1pbt` | `ParseScan` reads every YY as 20YY |
| `TestScanSingleGTINProp` | `tools/gs1pbt` | `]E0`/`]I1`/no identifier carry exactly the `ParseGTIN` value; ITF-14 needs 14 digits |
| `TestScanRefuses...Prop` (duplicate AI, conflicting/missing AIs, damaged element, bad variable length, day beyond month, unknown AI) | `tools/gs1pbt` | each refusal wraps `ErrInvalidScan` and the specific sentinel where the package defines one |
| `TestNewDecodeRoundTripProp` | scaffold cloudevents helper | `Decode(New(spec))` returns the same id, subject, type, dataschema, source, instant and payload |

Mutation check: 36 mutants of `gs1` run against `tools/gs1pbt` at 1000 checks, 33 killed by the rapid
properties and seeds; the 3 survivors are equivalent (a refusal that a later guard repeats: `ValidMod10` min length,
`BuildSSCC` extension 10 refused by `NewSSCC`, count 0 refused by `checkCombination`). The first run left 7 alive (the 3 above plus
`GTIN length 9`, `variable max+1`, `variable empty` and `set82 allows #`); `TestGTINLengthProp`,
`TestScanRefusesBadVariableLengthProp` and the excluded-character draw were added for them. Six fuzz-only
mutants: 4 killed, 2 equivalent. Nine mutants of the CloudEvents helper: 8 killed by tests, `New drops UTC`
equivalent (the SDK serialises time as UTC).

## Not covered, and why

- `internal/architecture/*_test.go` are managed fitness tests (byte-identical in services); they are covered by
  their own `...SensorBites` tests on fixture trees, and a new file there would have to be added to `MANAGED`.
- The Python sensors (`scripts/harness/*.py`, `tools/*.py`) are out of scope of the Go PBT brief.
- A scaffold without Kafka (no event args) has no CloudEvents helper, hence no fuzz target until its author adds
  one (repo_lint R14 stays opt-in).

## Findings

- None in the GS1 package: no panic, no property or oracle violation at 1000 checks and 10 s of fuzzing per target.

## Observations (not changed here: behaviour of generated code every Kafka scaffold would inherit)

- O1. `cloudevents.New` refuses an EMPTY subject, but a whitespace-only subject (`" "`) passes the guard and the
  SDK trims it on write, so the event is published WITHOUT a subject. Fix (owner decision, it adds an error on an
  existing path): `strings.TrimSpace(s.Subject) == ""`. The fuzz oracle compares trimmed id/subject/type.
- O2. `Spec.Entity`, `EventName` and `Stream` are not validated: empty values build `com.warehouse.wms.ctx..X`-style types and
  `urn:...::...` schemas that `Decode` still accepts.
- O3. `ParseScanAt(raw, refYear)` with an absurd `refYear` (fuzzer found 4611686018427387991) returns a `Date` whose
  year overflows `time.Date` (`4611686018427388007-01-31` is not a calendar date) instead of an error. `refYear` is
  the caller's clock year, not scanner input, so the fuzz oracle only checks calendar validity for 0..9999 and
  "no panic, errors wrap `ErrInvalidScan`" for every int. Not changed: the package is byte-identical fleet-wide.
