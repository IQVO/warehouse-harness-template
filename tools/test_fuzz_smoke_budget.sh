#!/usr/bin/env bash
# test_fuzz_smoke_budget.sh: scripts/fuzz-smoke.sh keeps a nightly inside FUZZ_BUDGET. A fake `go` records the
# -fuzztime it is given for each of N targets, so no real fuzzing runs.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

targets="${TARGETS:-25}"
cat > "$tmp/go" <<FAKE
#!/usr/bin/env bash
if [[ "\$1 \$2" == "test -list" ]]; then
  for i in \$(seq 1 $targets); do echo "FuzzT\$i"; done
  echo "ok  	example.com/p	0.01s"
  exit 0
fi
# test <pkg> -run ^\$ -fuzz ^FuzzTn\$ -fuzztime <t>
echo "\${@: -1}" >> "$tmp/times"
FAKE
chmod +x "$tmp/go"

run() { : > "$tmp/times"; GO="$tmp/go" "$@" > "$tmp/out" 2>&1 || { cat "$tmp/out"; echo "FAIL: script exited non-zero"; exit 1; }; }
fail() { echo "FAIL: $*"; cat "$tmp/out"; exit 1; }

# 1. no budget: every target gets the asked time, nothing is announced.
run scripts/fuzz-smoke.sh 5m
[[ "$(sort -u "$tmp/times")" == "5m" ]] || fail "no budget must keep 5m"
[[ "$(wc -l < "$tmp/times")" -eq "$targets" ]] || fail "every target must run"
grep -q "do not fit" "$tmp/out" && fail "must not announce a cap without a budget"

# 2. 25 targets x 5m = 125m does not fit 100m: 100m/25 = 240s, minus 45s overhead = 195s.
run env FUZZ_BUDGET=100m scripts/fuzz-smoke.sh 5m
[[ "$(sort -u "$tmp/times")" == "195s" ]] || fail "expected 195s per target, got $(sort -u "$tmp/times" | tr '\n' ' ')"
grep -q "do not fit" "$tmp/out" || fail "the cap must be announced"
total=$(( $(wc -l < "$tmp/times") * (195 + 45) ))
(( total <= 100 * 60 )) || fail "planned total ${total}s exceeds the 100m budget"

# 3. it fits: the asked time stays (the budget is a cap, never a floor).
run env FUZZ_BUDGET=400m scripts/fuzz-smoke.sh 5m
[[ "$(sort -u "$tmp/times")" == "5m" ]] || fail "a roomy budget must not change 5m"

# 4. a budget too small for the floor: never below 10s, never zero.
run env FUZZ_BUDGET=2m scripts/fuzz-smoke.sh 5m
[[ "$(sort -u "$tmp/times")" == "10s" ]] || fail "the floor is 10s"

# 5. compound durations parse; a bad one is refused.
run env FUZZ_BUDGET=1h30m scripts/fuzz-smoke.sh 5m
[[ "$(sort -u "$tmp/times")" == "171s" ]] || fail "1h30m / 25 = 216s, minus 45s overhead = 171s; got $(sort -u "$tmp/times")"
if GO="$tmp/go" FUZZ_BUDGET=soon scripts/fuzz-smoke.sh 5m > "$tmp/out" 2>&1; then fail "a bad budget must fail"; fi
grep -q "bad duration" "$tmp/out" || fail "a bad duration must be named"

echo "fuzz-smoke budget: ok"
