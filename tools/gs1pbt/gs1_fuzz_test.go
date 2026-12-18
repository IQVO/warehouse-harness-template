// Package gs1pbt holds the property-based and fuzz tests of internal/domain/shared/gs1.
//
// They live HERE, not inside the gs1 package, on purpose: gs1 is distributed byte-identical to every
// service that adopts it (a sha256 over every .go file of that directory is pinned in checksum_test.go and
// in GS1_PACKAGE of tools/migrate_v3.py), so a new file there would change the digest of the whole fleet.
// tools/ is template-only (scripts/new-service.sh removes it from a scaffold), so these tests exercise the
// package's exported API only and never reach a service.
package gs1pbt

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/claudioed/warehouse-harness-template/internal/domain/shared/gs1"
)

const gs = "\x1d"

func isDigits(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}

// FuzzParseGTIN: any string either parses to a 14-digit, check-digit-valid, non-zero GTIN whose String
// parses back to itself, or fails with ErrInvalidGTIN. The zero value is never returned with a nil error.
func FuzzParseGTIN(f *testing.F) {
	for _, s := range []string{"", "0", "03041090004824", "3041090004824", "5901234123457", "96385074", "00000000",
		"0000000000000", "12345678901234", " 5901234123457", "5901234123457\n", "٣٣٣٣٣٣٣٣"} {
		f.Add(s)
	}
	f.Fuzz(func(t *testing.T, in string) {
		g, err := gs1.ParseGTIN(in)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidGTIN) {
				t.Fatalf("error %v does not wrap ErrInvalidGTIN", err)
			}
			if !g.IsZero() {
				t.Fatalf("partial GTIN %q returned with error %v", g, err)
			}
			return
		}
		s := g.String()
		if len(s) != 14 || !isDigits(s) || !gs1.ValidMod10(s) || strings.Trim(s, "0") == "" {
			t.Fatalf("ParseGTIN(%q) accepted a bad GTIN %q", in, s)
		}
		if !strings.HasSuffix(s, in) {
			t.Fatalf("ParseGTIN(%q) = %q: not the zero-left-padded input", in, s)
		}
		again, err := gs1.ParseGTIN(s)
		if err != nil || again != g {
			t.Fatalf("round trip of %q: %v, %v", s, again, err)
		}
		if g.CheckDigit() != int(s[13]-'0') || g.IndicatorDigit() != int(s[0]-'0') {
			t.Fatalf("digit accessors disagree with %q", s)
		}
	})
}

// FuzzParseSSCC: 18 digits with a valid check digit round-trip; everything else is ErrInvalidSSCC.
func FuzzParseSSCC(f *testing.F) {
	for _, s := range []string{"", "376104250021234569", "376104250021234560", "37610425002123456", "3761042500212345690", "000000000000000000"} {
		f.Add(s)
	}
	f.Fuzz(func(t *testing.T, in string) {
		s, err := gs1.ParseSSCC(in)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidSSCC) || !s.IsZero() {
				t.Fatalf("ParseSSCC(%q) = %q, %v", in, s, err)
			}
			return
		}
		if s.String() != in || len(in) != 18 || !isDigits(in) || !gs1.ValidMod10(in) {
			t.Fatalf("ParseSSCC(%q) accepted a bad SSCC %q", in, s)
		}
		if s.HumanReadable() != "(00)"+in || s.CheckDigit() != int(in[17]-'0') || s.ExtensionDigit() != int(in[0]-'0') {
			t.Fatalf("accessors disagree with %q", in)
		}
	})
}

// FuzzParseGLN: 13 digits with a valid check digit round-trip; everything else is ErrInvalidGLN.
func FuzzParseGLN(f *testing.F) {
	for _, s := range []string{"", "4006381333931", "4006381333930", "400638133393", "40063813339311"} {
		f.Add(s)
	}
	f.Fuzz(func(t *testing.T, in string) {
		g, err := gs1.ParseGLN(in)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidGLN) || !g.IsZero() {
				t.Fatalf("ParseGLN(%q) = %q, %v", in, g, err)
			}
			return
		}
		if g.String() != in || len(in) != 13 || !isDigits(in) || !gs1.ValidMod10(in) {
			t.Fatalf("ParseGLN(%q) accepted a bad GLN %q", in, g)
		}
	})
}

// FuzzMod10: Mod10CheckDigit and ValidMod10 agree with each other on arbitrary strings.
func FuzzMod10(f *testing.F) {
	for _, s := range []string{"", "0", "1", "37610425002123456", "376104250021234569", "99999999999999999", "123456789012345678", "12a4"} {
		f.Add(s)
	}
	f.Fuzz(func(t *testing.T, in string) {
		cd, err := gs1.Mod10CheckDigit(in)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidCheckInput) {
				t.Fatalf("error %v does not wrap ErrInvalidCheckInput", err)
			}
			if len(in) >= 1 && len(in) <= 17 && isDigits(in) {
				t.Fatalf("Mod10CheckDigit(%q) refused a valid payload: %v", in, err)
			}
			return
		}
		if cd < 0 || cd > 9 || len(in) < 1 || len(in) > 17 || !isDigits(in) {
			t.Fatalf("Mod10CheckDigit(%q) = %d accepted a bad payload", in, cd)
		}
		if !gs1.ValidMod10(in + string(rune('0'+cd))) {
			t.Fatalf("payload %q + its own check digit %d is not valid", in, cd)
		}
	})
}

// FuzzBuildSSCC: BuildSSCC either refuses with ErrInvalidSSCC or returns an SSCC that parses and carries
// the parts it was built from (extension first, company prefix next, serial right-aligned).
func FuzzBuildSSCC(f *testing.F) {
	f.Add(3, "7610425", "123456")
	f.Add(0, "0000000", "1")
	f.Add(9, "9999999999", "9999999")
	f.Add(-1, "7610425", "1")
	f.Add(3, "761042", "1")
	f.Add(3, "7610425", "")
	f.Add(3, "7610425", "12345678901")
	f.Add(3, "76104a5", "12")
	f.Fuzz(func(t *testing.T, ext int, prefix, serial string) {
		s, err := gs1.BuildSSCC(ext, prefix, serial)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidSSCC) || !s.IsZero() {
				t.Fatalf("BuildSSCC(%d,%q,%q) = %q, %v", ext, prefix, serial, s, err)
			}
			return
		}
		str := s.String()
		parsed, perr := gs1.ParseSSCC(str)
		if perr != nil || parsed != s {
			t.Fatalf("built SSCC %q does not parse back: %v", str, perr)
		}
		room := 16 - len(prefix)
		if s.ExtensionDigit() != ext || str[1:1+len(prefix)] != prefix || !strings.HasSuffix(str[:17], serial) ||
			strings.Trim(str[1+len(prefix):17-len(serial)], "0") != "" || len(serial) > room {
			t.Fatalf("BuildSSCC(%d,%q,%q) = %q does not carry its parts", ext, prefix, serial, str)
		}
	})
}

// FuzzParseScanAt: whatever the bytes and the reference year, the parser never panics and every error wraps
// ErrInvalidScan with a zero Scan. For a sane reference year (the year the caller considers "now") every date
// of a successful scan is also a real calendar date; with an absurd one (near 1<<62) time.Date overflows and
// the dates are garbage, which is a caller bug rather than scanner input (observation O3 in PBT.md).
func FuzzParseScanAt(f *testing.F) {
	seeds := []string{
		"", "]C1", "]C1" + "01" + "03041090004827" + "17" + "270630", "]C1" + "01" + "03041090004827" + "17" + "270200",
		"]C1" + "01" + "03041090004827" + "15" + "000229", "]C1" + "01" + "03041090004827" + "11" + "991200",
		"]E05901234123457", "]I113041090004824", "03041090004827",
		"]C1" + "00" + "376104250021234569" + "02" + "13041090004824" + "37" + "20" + gs + "10" + "L9",
		"]C1" + "01" + "03041090004827" + "10" + "AB12" + gs + "21" + "S1" + gs + "400" + "PO" + gs,
	}
	for _, s := range seeds {
		f.Add(s, 2026)
	}
	f.Add(seeds[2], 0)
	f.Add(seeds[2], -1)
	f.Add(seeds[2], 1<<62)
	f.Fuzz(func(t *testing.T, in string, ref int) {
		sc, err := gs1.ParseScanAt(in, ref)
		if err != nil {
			if !errors.Is(err, gs1.ErrInvalidScan) || sc != (gs1.Scan{}) {
				t.Fatalf("ParseScanAt(%q,%d) = %+v, %v", in, ref, sc, err)
			}
			return
		}
		if ref < 0 || ref > 9999 {
			return
		}
		for _, d := range []gs1.Date{sc.Expiry, sc.ProductionDate, sc.PackagingDate, sc.BestBefore} {
			if d.IsZero() {
				continue
			}
			got := time.Date(d.Year, d.Month, d.Day, 0, 0, 0, 0, time.UTC)
			if got.Year() != d.Year || got.Month() != d.Month || got.Day() != d.Day || d.Month < 1 || d.Month > 12 {
				t.Fatalf("date %+v of %q is not a calendar date", d, in)
			}
		}
	})
}
