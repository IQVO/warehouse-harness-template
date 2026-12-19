package gs1pbt

import (
	"errors"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"pgregory.net/rapid"

	"github.com/claudioed/warehouse-harness-template/internal/domain/shared/gs1"
)

// ---- generators and independent oracles ------------------------------------------------------------------

var digitRunes = []rune("0123456789")

func genDigits(minLen, maxLen int) *rapid.Generator[string] {
	return rapid.StringOfN(rapid.RuneFrom(digitRunes), minLen, maxLen, -1)
}

// set82 is built by EXCLUSION from printable ASCII (the spec's wording), not by the implementation's ranges.
func set82() []rune {
	var out []rune
	for c := '!'; c <= '~'; c++ {
		if !strings.ContainsRune("#$@[\\]^`{|}~", c) {
			out = append(out, c)
		}
	}
	return out
}

func genSet82(maxLen int) *rapid.Generator[string] {
	return rapid.StringOfN(rapid.RuneFrom(set82()), 1, maxLen, -1)
}

// mod10 is the GS1 algorithm written out again (weights 3,1,3,1 from the right of the payload).
func mod10(payload string) int {
	sum := 0
	for i := 0; i < len(payload); i++ {
		d := int(payload[len(payload)-1-i] - '0')
		if i%2 == 0 {
			d *= 3
		}
		sum += d
	}
	return (10 - sum%10) % 10
}

func withCheck(payload string) string { return payload + strconv.Itoa(mod10(payload)) }

func padLeft(s string, n int) string { return strings.Repeat("0", n-len(s)) + s }

func allZero(s string) bool { return strings.Trim(s, "0") == "" }

// ---- check digit -----------------------------------------------------------------------------------------

func TestMod10Prop(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		p := genDigits(1, 17).Draw(t, "payload")
		cd, err := gs1.Mod10CheckDigit(p)
		if err != nil || cd != mod10(p) {
			t.Fatalf("Mod10CheckDigit(%q) = %d, %v, want %d", p, cd, err, mod10(p))
		}
		full := p + strconv.Itoa(cd)
		if !gs1.ValidMod10(full) {
			t.Fatalf("%q must be valid", full)
		}
		// leading zeros do not move the sum
		if c2, _ := gs1.Mod10CheckDigit("0" + p); len(p) < 17 && c2 != cd {
			t.Fatalf("leading zero changed the check digit of %q: %d vs %d", p, c2, cd)
		}
		// every single-digit error is detected (the point of the mod-10 algorithm)
		i := rapid.IntRange(0, len(full)-1).Draw(t, "position")
		other := rapid.IntRange(1, 9).Draw(t, "delta")
		b := []byte(full)
		b[i] = byte('0' + (int(b[i]-'0')+other)%10)
		if gs1.ValidMod10(string(b)) {
			t.Fatalf("single-digit error at %d of %q went undetected: %q", i, full, b)
		}
	})
}

func TestMod10RejectsNonPayloadProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		s := rapid.String().Draw(t, "s")
		cd, err := gs1.Mod10CheckDigit(s)
		ok := len(s) >= 1 && len(s) <= 17 && isDigits(s)
		if ok != (err == nil) {
			t.Fatalf("Mod10CheckDigit(%q) = %d, %v", s, cd, err)
		}
		if err != nil && !errors.Is(err, gs1.ErrInvalidCheckInput) {
			t.Fatalf("error %v does not wrap ErrInvalidCheckInput", err)
		}
	})
}

// ---- GTIN, GLN, SSCC -------------------------------------------------------------------------------------

func TestGTINProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		n := rapid.SampledFrom([]int{7, 11, 12, 13}).Draw(t, "payload length")
		payload := genDigits(n, n).Draw(t, "payload")
		g, err := gs1.NewGTIN(payload)
		if allZero(payload) {
			if !errors.Is(err, gs1.ErrInvalidGTIN) {
				t.Fatalf("NewGTIN(%q): the all-zero number must be refused, got %v", payload, err)
			}
			return
		}
		if err != nil {
			t.Fatalf("NewGTIN(%q): %v", payload, err)
		}
		full := withCheck(payload)
		if g.String() != padLeft(full, 14) {
			t.Fatalf("NewGTIN(%q) = %q, want %q", payload, g, padLeft(full, 14))
		}
		assertGTINSpellings(t, g, full)
		assertGTINAccessors(t, g)
	})
}

// every spelling of the same number (8/12/13/14 digits) is the same value
func assertGTINSpellings(t *rapid.T, g gs1.GTIN, full string) {
	t.Helper()
	for _, l := range []int{8, 12, 13, 14} {
		if len(full) > l {
			continue
		}
		spelled, err := gs1.ParseGTIN(padLeft(full, l))
		if err != nil || spelled != g {
			t.Fatalf("spelling %q of %q: %v, %v", padLeft(full, l), g, spelled, err)
		}
	}
}

func assertGTINAccessors(t *rapid.T, g gs1.GTIN) {
	t.Helper()
	if g.IsVariableMeasure() != (g.String()[0] == '9') || (gs1.RejectVariableMeasure(g) != nil) != g.IsVariableMeasure() {
		t.Fatalf("variable-measure handling disagrees for %q", g)
	}
	if g.IndicatorDigit() != int(g.String()[0]-'0') || g.CheckDigit() != mod10(g.String()[:13]) {
		t.Fatalf("digit accessors disagree for %q", g)
	}
}

func TestGTINRejectsDamagedProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		n := rapid.SampledFrom([]int{8, 12, 13, 14}).Draw(t, "length")
		g, err := gs1.ParseGTIN(withCheck(genDigits(n-1, n-1).Draw(t, "payload")))
		if err != nil {
			t.Skip("all-zero payload")
		}
		raw := g.String()[14-n:]
		i := rapid.IntRange(0, n-1).Draw(t, "position")
		b := []byte(raw)
		b[i] = byte('0' + (int(b[i]-'0')+rapid.IntRange(1, 9).Draw(t, "delta"))%10)
		if _, err := gs1.ParseGTIN(string(b)); !errors.Is(err, gs1.ErrInvalidGTIN) {
			t.Fatalf("damaged %q accepted: %v", b, err)
		}
		// whitespace is the adapter's concern: never trimmed
		if _, err := gs1.ParseGTIN(" " + raw); !errors.Is(err, gs1.ErrInvalidGTIN) {
			t.Fatalf("padded %q accepted: %v", raw, err)
		}
	})
}

// ParseGTIN accepts exactly the lengths 8, 12, 13 and 14: a number of any other length is refused even
// when its check digit is right.
func TestGTINLengthProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		n := rapid.IntRange(2, 20).Draw(t, "length")
		raw := withCheck(genDigits(n-1, n-1).Draw(t, "payload"))
		_, err := gs1.ParseGTIN(raw)
		want := (n == 8 || n == 12 || n == 13 || n == 14) && !allZero(raw)
		if want != (err == nil) {
			t.Fatalf("ParseGTIN(%q) (%d digits): %v, accepted=%v", raw, n, err, want)
		}
	})
}

func TestGLNProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		full := withCheck(genDigits(12, 12).Draw(t, "payload"))
		g, err := gs1.ParseGLN(full)
		if err != nil || g.String() != full {
			t.Fatalf("ParseGLN(%q) = %q, %v", full, g, err)
		}
		b := []byte(full)
		i := rapid.IntRange(0, 12).Draw(t, "position")
		b[i] = byte('0' + (int(b[i]-'0')+rapid.IntRange(1, 9).Draw(t, "delta"))%10)
		if _, err := gs1.ParseGLN(string(b)); !errors.Is(err, gs1.ErrInvalidGLN) {
			t.Fatalf("damaged GLN %q accepted: %v", b, err)
		}
	})
}

func TestBuildSSCCProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		ext := rapid.IntRange(0, 9).Draw(t, "extension")
		prefix := genDigits(7, 10).Draw(t, "company prefix")
		room := 16 - len(prefix)
		serial := genDigits(1, room).Draw(t, "serial")
		s, err := gs1.BuildSSCC(ext, prefix, serial)
		if err != nil {
			t.Fatalf("BuildSSCC(%d,%q,%q): %v", ext, prefix, serial, err)
		}
		want := withCheck(strconv.Itoa(ext) + prefix + padLeft(serial, room))
		if s.String() != want || s.HumanReadable() != "(00)"+want {
			t.Fatalf("BuildSSCC(%d,%q,%q) = %q, want %q", ext, prefix, serial, s, want)
		}
		if p, err := gs1.ParseSSCC(want); err != nil || p != s {
			t.Fatalf("round trip: %v, %v", p, err)
		}
		// the same parts through the two-step API
		if n, err := gs1.NewSSCC(want[:17]); err != nil || n != s {
			t.Fatalf("NewSSCC(%q) = %v, %v", want[:17], n, err)
		}
	})
}

func TestBuildSSCCRefusesBadPartsProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		ext := rapid.IntRange(-20, 20).Draw(t, "extension")
		prefix := rapid.StringOfN(rapid.RuneFrom([]rune("0123456789a ")), 0, 12, -1).Draw(t, "prefix")
		serial := rapid.StringOfN(rapid.RuneFrom([]rune("0123456789x")), 0, 12, -1).Draw(t, "serial")
		s, err := gs1.BuildSSCC(ext, prefix, serial)
		valid := ext >= 0 && ext <= 9 && len(prefix) >= 7 && len(prefix) <= 10 && isDigits(prefix) &&
			serial != "" && isDigits(serial) && len(serial) <= 16-len(prefix)
		if valid != (err == nil) {
			t.Fatalf("BuildSSCC(%d,%q,%q) = %q, %v: valid=%v", ext, prefix, serial, s, err, valid)
		}
		if err != nil && (!errors.Is(err, gs1.ErrInvalidSSCC) || !s.IsZero()) {
			t.Fatalf("BuildSSCC(%d,%q,%q): error %v, value %q", ext, prefix, serial, err, s)
		}
	})
}

// ---- scans: model -> element string -> parser ------------------------------------------------------------

// scanElem is one application identifier of the generated label: its text and whether its length varies
// (a variable-length element is followed by GS unless it is the last one).
type scanElem struct {
	ai, value string
	variable  bool
}

type scanModel struct {
	elems []scanElem
	want  gs1.Scan
}

// windowYear is the GS1 century rule as an interval: the year of a YY is the unique year in
// [ref-49, ref+50] whose last two digits are YY.
func windowYear(ref, yy int) int {
	for y := ref - 49; y <= ref+50; y++ {
		if y%100 == yy {
			return y
		}
	}
	panic("unreachable: any 100 consecutive years contain every YY")
}

func lastDay(y, m int) int { return time.Date(y, time.Month(m)+1, 0, 0, 0, 0, 0, time.UTC).Day() }

// drawDate draws a YYMMDD for AI and the Date the parser must return; year resolves a YY to a year.
func drawDate(t *rapid.T, label string, year func(int) int) (string, gs1.Date) {
	yy := rapid.IntRange(0, 99).Draw(t, label+" yy")
	mm := rapid.IntRange(1, 12).Draw(t, label+" mm")
	y := year(yy)
	dd := rapid.IntRange(0, lastDay(y, mm)).Draw(t, label+" dd")
	day := dd
	if dd == 0 {
		day = lastDay(y, mm)
	}
	return padLeft(strconv.Itoa(yy), 2) + padLeft(strconv.Itoa(mm), 2) + padLeft(strconv.Itoa(dd), 2),
		gs1.Date{Year: y, Month: time.Month(mm), Day: day}
}

func drawGTIN14(t *rapid.T, label string) (string, gs1.GTIN) {
	for {
		raw := withCheck(genDigits(13, 13).Draw(t, label))
		if g, err := gs1.ParseGTIN(raw); err == nil {
			return raw, g
		}
		// all-zero draw: ParseGTIN refuses it; draw again
	}
}

func drawIdentity(t *rapid.T, m *scanModel) {
	kind := rapid.IntRange(0, 4).Draw(t, "identity") // 0 GTIN, 1 SSCC, 2 SSCC+GTIN, 3 SSCC+content+count, 4 SSCC+content+count+lot-only
	if kind != 1 && kind != 3 && kind != 4 {
		raw, g := drawGTIN14(t, "gtin")
		m.elems = append(m.elems, scanElem{ai: "01", value: raw})
		m.want.GTIN = g
	}
	if kind != 0 {
		raw := withCheck(genDigits(17, 17).Draw(t, "sscc"))
		s, err := gs1.ParseSSCC(raw)
		if err != nil {
			t.Fatalf("generated SSCC %q refused: %v", raw, err)
		}
		m.elems = append(m.elems, scanElem{ai: "00", value: raw})
		m.want.SSCC = s
	}
	if kind >= 3 {
		raw, g := drawGTIN14(t, "content gtin")
		n := rapid.IntRange(1, 99999999).Draw(t, "count")
		width := rapid.IntRange(len(strconv.Itoa(n)), 8).Draw(t, "count width")
		m.elems = append(m.elems, scanElem{ai: "02", value: raw}, scanElem{ai: "37", value: padLeft(strconv.Itoa(n), width), variable: true})
		m.want.ContentGTIN, m.want.Count = g, n
	}
}

func drawText(t *rapid.T, m *scanModel, ai, label string, maxLen int, dst *string) {
	if rapid.Bool().Draw(t, label+" present") {
		v := genSet82(maxLen).Draw(t, label)
		m.elems = append(m.elems, scanElem{ai: ai, value: v, variable: true})
		*dst = v
	}
}

func drawDates(t *rapid.T, m *scanModel, year func(int) int) {
	for _, d := range []struct {
		ai, label string
		dst       *gs1.Date
	}{{"11", "production", &m.want.ProductionDate}, {"13", "packaging", &m.want.PackagingDate},
		{"15", "best before", &m.want.BestBefore}, {"17", "expiry", &m.want.Expiry}} {
		if rapid.Bool().Draw(t, d.label+" present") {
			raw, date := drawDate(t, d.label, year)
			m.elems = append(m.elems, scanElem{ai: d.ai, value: raw})
			*d.dst = date
		}
	}
}

func drawGLNs(t *rapid.T, m *scanModel) {
	for _, g := range []struct {
		ai, label string
		dst       *gs1.GLN
	}{{"410", "ship-to", &m.want.ShipToGLN}, {"413", "ship-for", &m.want.ShipForGLN}} {
		if rapid.Bool().Draw(t, g.label+" present") {
			raw := withCheck(genDigits(12, 12).Draw(t, g.label))
			gln, err := gs1.ParseGLN(raw)
			if err != nil {
				t.Fatalf("generated GLN %q refused: %v", raw, err)
			}
			m.elems = append(m.elems, scanElem{ai: g.ai, value: raw})
			*g.dst = gln
		}
	}
}

func genScanModel(t *rapid.T, year func(int) int) scanModel {
	var m scanModel
	drawIdentity(t, &m)
	drawText(t, &m, "10", "lot", 20, &m.want.Lot)
	drawText(t, &m, "21", "serial", 20, &m.want.Serial)
	drawText(t, &m, "400", "purchase order", 30, &m.want.PurchaseOrder)
	drawDates(t, &m, year)
	drawGLNs(t, &m)
	return m
}

// shuffle orders the elements by a drawn key: the parser must not depend on element order.
func shuffle(t *rapid.T, elems []scanElem) []scanElem {
	keys := make([]int, len(elems))
	idx := make([]int, len(elems))
	for i := range elems {
		keys[i] = rapid.IntRange(0, 1000).Draw(t, "order key")
		idx[i] = i
	}
	sort.SliceStable(idx, func(a, b int) bool { return keys[idx[a]] < keys[idx[b]] })
	out := make([]scanElem, len(elems))
	for i, j := range idx {
		out[i] = elems[j]
	}
	return out
}

func render(elems []scanElem) string {
	var b strings.Builder
	for i, e := range elems {
		b.WriteString(e.ai)
		b.WriteString(e.value)
		if e.variable && i < len(elems)-1 {
			b.WriteString(gs)
		}
	}
	return b.String()
}

func TestScanElementStringModelProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		ref := rapid.IntRange(1000, 9000).Draw(t, "reference year")
		m := genScanModel(t, func(yy int) int { return windowYear(ref, yy) })
		body := render(shuffle(t, m.elems))
		prefixed := rapid.Bool().Draw(t, "symbology identifier")
		raw, want := body, m.want
		if prefixed {
			raw, want.Symbology = "]C1"+body, gs1.SymbologyGS1128
		}
		got, err := gs1.ParseScanAt(raw, ref)
		if err != nil {
			t.Fatalf("ParseScanAt(%q, %d): %v", raw, ref, err)
		}
		if got != want {
			t.Fatalf("ParseScanAt(%q, %d)\n got  %+v\n want %+v", raw, ref, got, want)
		}
	})
}

// ParseScan reads every YY as 20YY (kept for the services that never moved to ParseScanAt).
func TestScanLegacyYearProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		m := genScanModel(t, func(yy int) int { return 2000 + yy })
		raw := "]C1" + render(shuffle(t, m.elems))
		want := m.want
		want.Symbology = gs1.SymbologyGS1128
		got, err := gs1.ParseScan(raw)
		if err != nil || got != want {
			t.Fatalf("ParseScan(%q)\n got  %+v, %v\n want %+v", raw, got, err, want)
		}
	})
}

// A single-GTIN symbol carries exactly the GTIN ParseGTIN returns, under every symbology and without one.
func TestScanSingleGTINProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		n := rapid.SampledFrom([]int{8, 12, 13, 14}).Draw(t, "length")
		g, err := gs1.ParseGTIN(withCheck(genDigits(n-1, n-1).Draw(t, "payload")))
		if err != nil {
			t.Skip("all-zero payload")
		}
		digits := g.String()[14-n:]
		got, err := gs1.ParseScan(digits)
		if err != nil || got.GTIN != g || got.Symbology != "" || got.SSCC != (gs1.SSCC{}) {
			t.Fatalf("unprefixed %q: %+v, %v", digits, got, err)
		}
		if got, err = gs1.ParseScan("]E0" + digits); n != 14 && (err != nil || got.GTIN != g || got.Symbology != gs1.SymbologyEANUPC) {
			t.Fatalf("]E0%s: %+v, %v", digits, got, err)
		}
		if got, err = gs1.ParseScan("]I1" + digits); (err == nil) != (n == 14) || (err == nil && got.GTIN != g) {
			t.Fatalf("]I1%s: %+v, %v (ITF-14 carries exactly 14 digits)", digits, got, err)
		}
	})
}

// ---- scans: refusals ------------------------------------------------------------------------------------

func baseLabel(t *rapid.T) scanModel {
	return genScanModel(t, func(yy int) int { return 2000 + yy })
}

func parseElems(elems []scanElem) error {
	_, err := gs1.ParseScan("]C1" + render(elems))
	return err
}

func TestScanRefusesDuplicateAIProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		m := baseLabel(t)
		dup := m.elems[rapid.IntRange(0, len(m.elems)-1).Draw(t, "element")]
		if err := parseElems(shuffle(t, append(m.elems, dup))); !errors.Is(err, gs1.ErrDuplicateAI) {
			t.Fatalf("duplicate AI %s: %v", dup.ai, err)
		}
	})
}

func TestScanRefusesConflictingAndMissingAIProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		m := baseLabel(t)
		var rest []scanElem
		for _, e := range m.elems {
			if e.ai != "01" && e.ai != "02" && e.ai != "37" && e.ai != "00" {
				rest = append(rest, e)
			}
		}
		raw, _ := drawGTIN14(t, "gtin")
		sscc := withCheck(genDigits(17, 17).Draw(t, "sscc"))
		count := scanElem{ai: "37", value: "5", variable: true}
		content := scanElem{ai: "02", value: raw}
		gtin := scanElem{ai: "01", value: raw}
		ssccE := scanElem{ai: "00", value: sscc}
		cases := []struct {
			name string
			add  []scanElem
			want error
		}{
			{"AI 01 with AI 02", []scanElem{gtin, ssccE, content, count}, gs1.ErrConflictingAIs},
			{"AI 02 without AI 37", []scanElem{ssccE, content}, gs1.ErrMissingAI},
			{"AI 02 without AI 00", []scanElem{content, count}, gs1.ErrMissingAI},
			{"AI 37 without AI 02", []scanElem{ssccE, count}, gs1.ErrMissingAI},
			{"nothing identifying", nil, gs1.ErrMissingAI},
		}
		c := cases[rapid.IntRange(0, len(cases)-1).Draw(t, "case")]
		if err := parseElems(shuffle(t, append(append([]scanElem{}, rest...), c.add...))); !errors.Is(err, c.want) {
			t.Fatalf("%s: err = %v, want %v", c.name, err, c.want)
		}
	})
}

func TestScanRefusesDamagedElementsProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		m := baseLabel(t)
		i := rapid.IntRange(0, len(m.elems)-1).Draw(t, "element")
		e := m.elems[i]
		damaged := e
		switch e.ai {
		case "00", "01", "02", "410", "413": // wrong check digit
			b := []byte(e.value)
			last := len(b) - 1
			b[last] = byte('0' + (int(b[last]-'0')+rapid.IntRange(1, 9).Draw(t, "delta"))%10)
			damaged.value = string(b)
		case "11", "13", "15", "17": // month 00 or 13..99
			mm := rapid.OneOf(rapid.Just(0), rapid.IntRange(13, 99)).Draw(t, "month")
			damaged.value = e.value[:2] + padLeft(strconv.Itoa(mm), 2) + e.value[4:]
		case "37": // zero count
			damaged.value = "0"
		default: // 10, 21, 400: a character outside set 82
			bad := rapid.SampledFrom([]string{" ", "#", "$", "@", "[", "\\", "]", "^", "`", "{", "|", "}", "~", "\x7f", "\x01", "é"}).Draw(t, "bad character")
			damaged.value = e.value[:len(e.value)-1] + bad
		}
		elems := append([]scanElem{}, m.elems...)
		elems[i] = damaged
		if err := parseElems(shuffle(t, elems)); !errors.Is(err, gs1.ErrInvalidScan) {
			t.Fatalf("damaged AI %s %q -> %q accepted: %v", e.ai, e.value, damaged.value, err)
		}
	})
}

// A variable-length element holds 1..max characters: one more, or none (the AI straight before GS), is refused.
func TestScanRefusesBadVariableLengthProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		ai := rapid.SampledFrom([]struct {
			ai  string
			max int
		}{{"10", 20}, {"21", 20}, {"400", 30}}).Draw(t, "ai")
		tooLong := rapid.Bool().Draw(t, "too long")
		value := ""
		if tooLong {
			value = genSet82(ai.max+10).Draw(t, "value")
			if len(value) <= ai.max {
				value += strings.Repeat("A", ai.max+1-len(value))
			}
		}
		raw := "]C1" + "01" + "03041090004827" + ai.ai + value + gs + "17" + "270630"
		if _, err := gs1.ParseScan(raw); !errors.Is(err, gs1.ErrInvalidScan) {
			t.Fatalf("ParseScan(%q): AI %s with %d characters accepted: %v", raw, ai.ai, len(value), err)
		}
	})
}

func TestScanRefusesDayBeyondMonthProp(t *testing.T) {
	rapid.Check(t, func(t *rapid.T) {
		ref := rapid.IntRange(1000, 9000).Draw(t, "reference year")
		yy := rapid.IntRange(0, 99).Draw(t, "yy")
		mm := rapid.IntRange(1, 12).Draw(t, "mm")
		last := lastDay(windowYear(ref, yy), mm)
		dd := rapid.IntRange(last+1, 99).Draw(t, "dd")
		raw := "]C1" + "01" + "03041090004827" + "17" + padLeft(strconv.Itoa(yy), 2) + padLeft(strconv.Itoa(mm), 2) + padLeft(strconv.Itoa(dd), 2)
		if _, err := gs1.ParseScanAt(raw, ref); !errors.Is(err, gs1.ErrInvalidScan) {
			t.Fatalf("%s: day %d beyond the %d days of %d-%02d accepted: %v", raw, dd, last, windowYear(ref, yy), mm, err)
		}
	})
}

func TestScanUnknownAIProp(t *testing.T) {
	known := map[string]bool{"00": true, "01": true, "02": true, "10": true, "11": true, "13": true, "15": true,
		"17": true, "21": true, "37": true, "400": true, "410": true, "413": true}
	rapid.Check(t, func(t *rapid.T) {
		head := genDigits(2, 20).Draw(t, "head")
		if known[head[:2]] || (len(head) >= 3 && known[head[:3]]) {
			t.Skip("starts with a known AI")
		}
		raw := "]C1" + head
		if _, err := gs1.ParseScan(raw); !errors.Is(err, gs1.ErrUnknownAI) {
			t.Fatalf("ParseScan(%q): %v, want ErrUnknownAI", raw, err)
		}
	})
}
