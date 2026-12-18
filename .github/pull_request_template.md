<!-- template-managed (warehouse-harness-template, ADR 0002). Fill every section; the `risk-tier` job reads this body. -->
## Intent
<!-- ONE line: what the change does, ending in the test that proves it, e.g. "Reservations expire after the TTL, proven by `TestReservationExpires`." -->

## Ruled out
<!-- The approaches you considered and dropped, and why. "none: <why there was only one way>" is fine. -->

## Gates run
<!-- Each gate you ran on the FINAL tree with its exit code, e.g.
- `make check-all` exit 0
- `make integration` exit 0 -->

## Test changes
<!-- Copy from `python3 scripts/harness/diff_guard.py --stats`. Every changed assertion carries `changed because:` in the code. -->
tests added: 0
assertions changed: 0

## Tier
<!-- Set automatically by the `risk-tier` job (label risk:low | risk:medium | risk:high). Low is exempt from this packet. -->
