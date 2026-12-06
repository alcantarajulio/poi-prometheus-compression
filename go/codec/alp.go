package codec

import (
	"math"
	"math/bits"
	"sort"
)

// ALP: a port of the ALP and ALP_rd schemes from include/alp/{encoder,decoder,rd,
// constants,config}.hpp (github.com/cwida/ALP, branch main, read on 2026-11-25).
//
// The original ALP works on vectors of 1024 values and row groups of 100
// vectors: the first sampling level picks up to 5 (e, f) combinations per row
// group, and the second level picks the best of them for each vector. In the
// Prometheus chunk (up to 240 values, usually 120) the chunk plays the role of
// both the vector and the row group: the first-level search (all combinations
// with MAX_EXPONENT = 18, with the original's estimated-size criterion and tie
// break) runs on a sample of the chunk, with the second-level step.
// If the estimated size exceeds 48 bits per value (RD_SIZE_THRESHOLD_LIMIT),
// the chunk uses ALP_rd, as in the original.
//
// Format adaptations to the small chunk (all of them favor ALP):
//   - header: 1 scheme bit; ALP: e and f in 5 bits each, width in 7 bits,
//     FOR base as a zigzag varint, number of exceptions in 8 bits;
//   - exception position in 8 bits (the original uses 16, for 1024-value vectors).
//   - ALP_rd: right width in 7 bits, left width in 2, dictionary size in 4,
//     16-bit entries, exceptions of 16 + 8 bits.

// ALP: RD counts the chunks that fell into ALP_rd. Orig, when not nil, adds the
// extra bits that the original ALP layout would spend on each ALP vector: a
// 13-byte header (exponent, factor and width in 1 byte each, base in 8 bytes and
// number of exceptions in 2 bytes) and 16-bit exception positions.
type ALP struct {
	RD   *int
	Orig *int
}

func (ALP) name() string { return "ALP" }

const (
	alpMaxExponent     = 18
	alpSamplesPerVec   = 32
	alpRDThresholdBits = 48
	alpExceptionBits   = 64 + 8
	alpCuttingLimit    = 16
	alpMaxRDDict       = 8
	alpEncUpper        = 9223372036854774784.0
	alpEncLower        = -9223372036854774784.0
	alpMagic           = 6755399441055744.0 // 0x0018000000000000, 2^52 + 2^51
)

var alpExp = [...]float64{1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0, 1000000.0, 10000000.0,
	100000000.0, 1000000000.0, 10000000000.0, 100000000000.0, 1000000000000.0, 10000000000000.0,
	100000000000000.0, 1000000000000000.0, 10000000000000000.0, 100000000000000000.0,
	1000000000000000000.0, 10000000000000000000.0, 100000000000000000000.0}

var alpFrac = [...]float64{1.0, 0.1, 0.01, 0.001, 0.0001, 0.00001, 0.000001, 0.0000001,
	0.00000001, 0.000000001, 0.0000000001, 0.00000000001, 0.000000000001, 0.0000000000001,
	0.00000000000001, 0.000000000000001, 0.0000000000000001, 0.00000000000000001,
	0.000000000000000001, 0.0000000000000000001, 0.00000000000000000001}

var alpFact = [...]int64{1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000,
	1000000000, 10000000000, 100000000000, 1000000000000, 10000000000000, 100000000000000,
	1000000000000000, 10000000000000000, 100000000000000000, 1000000000000000000}

func alpImpossible(n float64) bool {
	return math.IsNaN(n) || math.IsInf(n, 0) || n > alpEncUpper || n < alpEncLower ||
		(n == 0 && math.Signbit(n))
}

// alpEncode(v, e, f) = v * EXP_ARR[e] * FRAC_ARR[f] and alpDecode(d, e, f) =
// d * FACT_ARR[f] * FRAC_ARR[e], like encode_value and decode_value in the
// original (where the signature is (value, factor, exponent)).
// The explicit float64(...) conversions stop the Go compiler from fusing the
// multiplication and addition into an FMA, which would change the original rounding.
func alpEncode(v float64, e, f int) int64 {
	tmp := float64(float64(v*alpExp[e]) * alpFrac[f])
	if alpImpossible(tmp) {
		return int64(alpEncUpper)
	}
	tmp = float64(tmp+alpMagic) - alpMagic
	return int64(tmp)
}

func alpDecode(d int64, e, f int) float64 {
	return float64(float64(d*alpFact[f]) * alpFrac[e])
}

func alpBitsFor(maxv, minv int64) int {
	return 64 - bits.LeadingZeros64(uint64(maxv)-uint64(minv))
}

// alpChoose returns the best (e, f) combination and the estimated size in bits
// per value of the sample, following find_top_k_combinations.
func alpChoose(vs []float64) (bestE, bestF int, estPerValue float64) {
	step := len(vs) / alpSamplesPerVec // integer division, as in the original
	if step < 1 {
		step = 1
	}
	var smp []float64
	for i := 0; i < len(vs); i += step {
		smp = append(smp, vs[i])
	}
	n := len(smp)
	best := uint64(n*(64+16) + n*64) // the original's worst case
	foundE, foundF := 0, 0
	for e := alpMaxExponent; e >= 0; e-- {
		for f := e; f >= 0; f-- {
			exc, ok := 0, 0
			maxv, minv := int64(math.MinInt64), int64(math.MaxInt64)
			for _, v := range smp {
				d := alpEncode(v, e, f)
				if alpDecode(d, e, f) == v {
					ok++
					if d > maxv {
						maxv = d
					}
					if d < minv {
						minv = d
					}
				} else {
					exc++
				}
			}
			if ok < 2 && n >= 2 {
				continue
			}
			if ok == 0 {
				continue
			}
			size := uint64(n*alpBitsFor(maxv, minv) + exc*(64+16))
			if size < best || (size == best && foundE < e) || (size == best && foundE == e && foundF < f) {
				best, foundE, foundF = size, e, f
			}
		}
	}
	return foundE, foundF, float64(best) / float64(n)
}

func zigzag(x int64) uint64   { return uint64(x<<1) ^ uint64(x>>63) }
func unzigzag(u uint64) int64 { return int64(u>>1) ^ -int64(u&1) }

func writeUvarintBits(w *bitWriter, u uint64) {
	for u >= 0x80 {
		w.writeByte(byte(u) | 0x80)
		u >>= 7
	}
	w.writeByte(byte(u))
}

func readUvarintBits(r *bitReader) (uint64, error) {
	var u uint64
	var s uint
	for {
		c, err := r.readByte()
		if err != nil {
			return 0, err
		}
		u |= uint64(c&0x7f) << s
		if c < 0x80 {
			return u, nil
		}
		s += 7
	}
}

func (a ALP) encodeValues(w *bitWriter, vs []float64) {
	n := len(vs)
	if n == 0 {
		return
	}
	e, f, est := alpChoose(vs)
	if est >= alpRDThresholdBits {
		if a.RD != nil {
			*a.RD++
		}
		w.writeBit(true)
		alpRDEncode(w, vs)
		return
	}
	enc := make([]int64, n)
	var excPos []int
	firstOK := int64(0)
	haveOK := false
	for i, v := range vs {
		d := alpEncode(v, e, f)
		if alpDecode(d, e, f) == v && !alpImpossible(v) {
			enc[i] = d
			if !haveOK {
				firstOK, haveOK = d, true
			}
		} else {
			excPos = append(excPos, i)
		}
	}
	for _, p := range excPos {
		enc[p] = firstOK
	}
	minv, maxv := enc[0], enc[0]
	for _, d := range enc {
		if d < minv {
			minv = d
		}
		if d > maxv {
			maxv = d
		}
	}
	bw := alpBitsFor(maxv, minv)
	if a.Orig != nil {
		base := 0
		for u := zigzag(minv); ; u >>= 7 {
			base++
			if u < 0x80 {
				break
			}
		}
		*a.Orig += 13*8 - (1 + 5 + 5 + 7 + 8*base + 8) + 8*len(excPos)
	}
	w.writeBit(false)
	w.writeBits(uint64(e), 5)
	w.writeBits(uint64(f), 5)
	w.writeBits(uint64(bw), 7)
	writeUvarintBits(w, zigzag(minv))
	w.writeBits(uint64(len(excPos)), 8)
	for _, d := range enc {
		w.writeBits(uint64(d-minv), bw)
	}
	for _, p := range excPos {
		w.writeBits(math.Float64bits(vs[p]), 64)
		w.writeBits(uint64(p), 8)
	}
}

func (ALP) decodeValues(r *bitReader, n int, vs []float64) ([]float64, error) {
	if n == 0 {
		return vs, nil
	}
	rd, err := r.readBit()
	if err != nil {
		return nil, err
	}
	if rd {
		return alpRDDecode(r, n, vs)
	}
	e64, err := r.readBits(5)
	if err != nil {
		return nil, err
	}
	f64, err := r.readBits(5)
	if err != nil {
		return nil, err
	}
	bw64, err := r.readBits(7)
	if err != nil {
		return nil, err
	}
	zb, err := readUvarintBits(r)
	if err != nil {
		return nil, err
	}
	nexc, err := r.readBits(8)
	if err != nil {
		return nil, err
	}
	e, f, bw, base := int(e64), int(f64), int(bw64), unzigzag(zb)
	start := len(vs)
	for i := 0; i < n; i++ {
		u, err := r.readBits(bw)
		if err != nil {
			return nil, err
		}
		vs = append(vs, alpDecode(base+int64(u), e, f))
	}
	for i := 0; i < int(nexc); i++ {
		u, err := r.readBits(64)
		if err != nil {
			return nil, err
		}
		p, err := r.readBits(8)
		if err != nil {
			return nil, err
		}
		vs[start+int(p)] = math.Float64frombits(u)
	}
	return vs, nil
}

// alpRD follows rd_encoder: it splits the bits into a left part (up to 16 bits,
// dictionary-encoded with up to 8 entries) and a right part (bit-packed).
func alpRDEncode(w *bitWriter, vs []float64) {
	n := len(vs)
	in := make([]uint64, n)
	for i, v := range vs {
		in[i] = math.Float64bits(v)
	}
	type rep struct {
		count int
		key   uint64
	}
	build := func(rightBW int) (est float64, dict []uint64, leftBW int) {
		h := map[uint64]int{}
		for _, u := range in {
			h[u>>uint(rightBW)]++
		}
		reps := make([]rep, 0, len(h))
		for k, c := range h {
			reps = append(reps, rep{c, k})
		}
		sort.Slice(reps, func(i, j int) bool {
			if reps[i].count != reps[j].count {
				return reps[i].count > reps[j].count
			}
			return reps[i].key < reps[j].key // deterministic tie break
		})
		exc := 0
		for i := alpMaxRDDict; i < len(reps); i++ {
			exc += reps[i].count
		}
		size := len(reps)
		if size > alpMaxRDDict {
			size = alpMaxRDDict
		}
		leftBW = int(math.Ceil(math.Log2(float64(size))))
		if leftBW < 1 {
			leftBW = 1
		}
		for i := 0; i < size; i++ {
			dict = append(dict, reps[i].key)
		}
		est = float64(rightBW+leftBW) + float64(exc*(16+16))/float64(n)
		return est, dict, leftBW
	}
	bestBW, bestEst := 0, math.MaxFloat64
	for i := 1; i <= alpCuttingLimit; i++ {
		est, _, _ := build(64 - i)
		if est < bestEst {
			bestBW, bestEst = 64-i, est
		}
	}
	_, dict, leftBW := build(bestBW)
	idx := map[uint64]int{}
	for i, k := range dict {
		idx[k] = i
	}
	left := make([]int, n)
	var excPos []int
	for i, u := range in {
		k := u >> uint(bestBW)
		if j, ok := idx[k]; ok {
			left[i] = j
		} else {
			left[i] = 0
			excPos = append(excPos, i)
		}
	}
	w.writeBits(uint64(bestBW), 7)
	w.writeBits(uint64(leftBW), 2)
	w.writeBits(uint64(len(dict)-1), 3)
	for _, k := range dict {
		w.writeBits(k, 16)
	}
	w.writeBits(uint64(len(excPos)), 8)
	for i := range in {
		w.writeBits(uint64(left[i]), leftBW)
	}
	mask := uint64(1)<<uint(bestBW) - 1
	for _, u := range in {
		w.writeBits(u&mask, bestBW)
	}
	for _, p := range excPos {
		w.writeBits(in[p]>>uint(bestBW), 16)
		w.writeBits(uint64(p), 8)
	}
}

func alpRDDecode(r *bitReader, n int, vs []float64) ([]float64, error) {
	rbw, err := r.readBits(7)
	if err != nil {
		return nil, err
	}
	lbw, err := r.readBits(2)
	if err != nil {
		return nil, err
	}
	ds, err := r.readBits(3)
	if err != nil {
		return nil, err
	}
	dict := make([]uint64, ds+1)
	for i := range dict {
		if dict[i], err = r.readBits(16); err != nil {
			return nil, err
		}
	}
	nexc, err := r.readBits(8)
	if err != nil {
		return nil, err
	}
	left := make([]uint64, n)
	for i := range left {
		j, err := r.readBits(int(lbw))
		if err != nil {
			return nil, err
		}
		left[i] = dict[j]
	}
	out := make([]uint64, n)
	for i := range out {
		u, err := r.readBits(int(rbw))
		if err != nil {
			return nil, err
		}
		out[i] = left[i]<<rbw | u
	}
	for i := 0; i < int(nexc); i++ {
		l, err := r.readBits(16)
		if err != nil {
			return nil, err
		}
		p, err := r.readBits(8)
		if err != nil {
			return nil, err
		}
		out[p] = l<<rbw | out[p]&(1<<rbw-1)
	}
	for _, u := range out {
		vs = append(vs, math.Float64frombits(u))
	}
	return vs, nil
}
