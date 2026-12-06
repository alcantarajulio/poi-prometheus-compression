package codec

import (
	"math"
	"math/rand/v2"
	"testing"
)

const staleNaN = 0x7ff0000000000002

// synthetic chunks with the cases seen in Prometheus and some edge cases.
func syntheticChunks() map[string][2]any {
	r := rand.New(rand.NewPCG(17, 26))
	out := map[string][2]any{}
	mk := func(name string, n int, jitter int64, gen func(i int) float64) {
		ts := make([]int64, n)
		vs := make([]float64, n)
		t := int64(1764000000000)
		for i := 0; i < n; i++ {
			ts[i] = t
			t += 30000
			if jitter > 0 {
				t += r.Int64N(2*jitter+1) - jitter
			}
			vs[i] = gen(i)
		}
		out[name] = [2]any{ts, vs}
	}
	mk("constant", 120, 0, func(int) float64 { return 1 })
	mk("zero", 120, 0, func(int) float64 { return 0 })
	mk("counter", 120, 0, func(i int) float64 { return float64(1e9 + i*1500 + r.IntN(100)) })
	mk("rare-counter", 120, 0, func(i int) float64 { return float64(42 + i/40) })
	mk("decimal-gauge", 120, 2, func(int) float64 { return math.Round(r.Float64()*10000) / 100 })
	mk("real-gauge", 120, 2, func(int) float64 { return r.Float64() * 3.7 })
	mk("rate", 120, 0, func(i int) float64 { return float64(i%7) / 3 })
	mk("large-jitter", 120, 9000, func(i int) float64 { return float64(i) })
	mk("um", 1, 0, func(int) float64 { return 3.5 })
	mk("two", 2, 0, func(int) float64 { return -2.25 })
	mk("special", 120, 0, func(i int) float64 {
		switch i % 8 {
		case 0:
			return math.NaN()
		case 1:
			return math.Float64frombits(staleNaN)
		case 2:
			return math.Inf(1)
		case 3:
			return math.Inf(-1)
		case 4:
			return math.Copysign(0, -1)
		case 5:
			return 1.7976931348623157e308
		case 6:
			return 5e-324
		}
		return 0.1 + 0.2
	})
	mk("large", 120, 0, func(i int) float64 { return 1.2e18 + float64(i)*1e15 })
	mk("powers-of-10", 120, 0, func(i int) float64 { return math.Pow(10, float64(i%30-15)) })
	mk("random-bits", 240, 0, func(int) float64 {
		for {
			f := math.Float64frombits(r.Uint64())
			if !math.IsNaN(f) {
				return f
			}
		}
	})
	return out
}

func TestRoundTrip(t *testing.T) {
	sel := Selector{Label: "selector", Candidates: Registry()}
	codecs := append(Registry(), sel, XOR2c{}, ValueChunk{V: GorillaValues{}}, ValueChunk{V: ALP{}, TS: DodSmall{}})
	for name, ch := range syntheticChunks() {
		ts, vs := ch[0].([]int64), ch[1].([]float64)
		for _, c := range codecs {
			b := c.Encode(nil, ts, vs)
			gotT, gotV, err := c.Decode(b, nil, nil)
			if err != nil {
				t.Fatalf("%s/%s: error %v", name, c.Name(), err)
			}
			if !SameInts(ts, gotT) || !SameBits(vs, gotV) {
				t.Fatalf("%s/%s: round trip differs\nts %v\nvs %v\ngot %v\n%v", name, c.Name(), ts[:min(5, len(ts))], vs[:min(5, len(vs))], gotT[:min(5, len(gotT))], gotV[:min(5, len(gotV))])
			}
		}
	}
}

// The Prometheus XOR interleaves timestamp and value, but it spends the same bits
// as the two columns encoded separately. This validates the split into
// timestamp bits and value bits.
func TestXORDecomposition(t *testing.T) {
	for name, ch := range syntheticChunks() {
		ts, vs := ch[0].([]int64), ch[1].([]float64)
		real := len(XOR245{}.Encode(nil, ts, vs))
		bits := 16 + TimestampBits(DodProm245{}, ts) + ValueBits(ValueChunk{V: GorillaValues{}}, vs)
		// The Prometheus bstream leaves a zero byte at the end when the last
		// write was writeByte on a byte boundary (bstream.writeByte).
		if want := (bits + 7) / 8; real != want && !(bits%8 == 0 && real == want+1) {
			t.Fatalf("%s: real XOR %d bytes, split %d bits", name, real, bits)
		}
	}
}

// In v3.16.0, an XOR2 chunk without a start timestamp that grows past 127 samples
// starts writing the start timestamp delta in every sample. The XOR2c variant
// does not, and it has the same size up to 127 samples.
func TestXOR2Depois127(t *testing.T) {
	for _, n := range []int{100, 127, 128, 200, 240} {
		ts := make([]int64, n)
		vs := make([]float64, n)
		for i := range ts {
			ts[i] = 1764000000000 + int64(i)*30000
			vs[i] = 1
		}
		a, b := len(XOR2{}.Encode(nil, ts, vs)), len(XOR2c{}.Encode(nil, ts, vs))
		if n <= 127 && a != b {
			t.Fatalf("n=%d: XOR2 %d bytes, XOR2c %d", n, a, b)
		}
		if n > 128 && a <= b {
			t.Fatalf("n=%d: expected XOR2 larger than XOR2c (%d, %d)", n, a, b)
		}
	}
}
