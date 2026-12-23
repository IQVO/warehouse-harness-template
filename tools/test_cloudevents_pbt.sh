#!/usr/bin/env bash
# tools/test_cloudevents_pbt.sh: a Kafka-capable scaffold ships its property and fuzz tests green.
#
# templates/cloudevents/cloudevents_test.go.tmpl carries FuzzDecode, FuzzNewDecodeRoundTrip and a rapid
# property, so a fresh scaffold satisfies repo_lint R14 and `make prop` / `make fuzz-smoke` from the first
# commit. This renders a scaffold exactly like scripts/scaffold-selftest.sh does, adds the three modules the
# generated helper imports (the same `go get` new-service.sh tells a human to run), and runs the lot.
# Needs network (module download). Template-only: tools/ never reaches a scaffold.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
dest="$work/inventory-storage"
mkdir -p "$dest"
(cd "$root" && tar --exclude=.git -cf - .) | (cd "$dest" && tar -xf -)

(cd "$dest" && bash scripts/new-service.sh inventory stock wms inventory-storage >"$work/new-service.log" 2>&1) \
  || { cat "$work/new-service.log"; echo "FAIL: new-service.sh failed" >&2; exit 1; }

cd "$dest"
ce=internal/adapters/kafka/cloudevents
grep -q '^func FuzzDecode' "$ce/cloudevents_test.go" || { echo "FAIL: the scaffold's cloudevents_test.go has no FuzzDecode" >&2; exit 1; }
grep -q 'pgregory.net/rapid' "$ce/cloudevents_test.go" || { echo "FAIL: the scaffold's cloudevents_test.go has no rapid property" >&2; exit 1; }

go get github.com/cloudevents/sdk-go/v2@latest github.com/segmentio/kafka-go pgregory.net/rapid@v1.3.0 >"$work/get.log" 2>&1 \
  || { cat "$work/get.log"; echo "FAIL: go get" >&2; exit 1; }
go vet "./$ce/"
go test "./$ce/" -count=1
bash scripts/prop.sh 200
bash scripts/fuzz-smoke.sh 3s
# The nightly's plan job: list the targets and split them into shards (fuzz_split.py fails on a dropped target).
bash scripts/fuzz-smoke.sh --list | python3 scripts/fuzz_split.py >/dev/null
echo "ok: a Kafka-capable scaffold's cloudevents helper passes vet, tests, make prop, make fuzz-smoke and the nightly split"
