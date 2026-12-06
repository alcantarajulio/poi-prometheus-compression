package codec

import "math"

// Chimp and Chimp128: a port of Chimp.java and ChimpN.java from the authors'
// repository (github.com/panagiotisl/chimp, branch main, read on 2026-11-25).
// Adaptation to the Prometheus chunk: the number of values comes from the chunk
// header, so the end marker (NaN + bit 0, in close()) is not written.

var chimpLeadingRound = [64]uint8{
	0, 0, 0, 0, 0, 0, 0, 0, 8, 8, 8, 8, 12, 12, 12, 12,
	16, 16, 18, 18, 20, 20, 22, 22, 24, 24, 24, 24, 24, 24, 24, 24,
	24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24,
	24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24, 24,
}

var chimpLeadingRepr = [64]uint8{
	0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
	3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7,
	7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7,
	7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7,
}

var chimpLeadingDecode = [8]uint8{0, 8, 12, 16, 18, 20, 22, 24}

const chimpThreshold = 6

type Chimp struct{}

func (Chimp) name() string { return "Chimp" }

func (Chimp) encodeValues(w *bitWriter, vs []float64) {
	stored := 65
	var prev uint64
	for i, f := range vs {
		v := math.Float64bits(f)
		if i == 0 {
			w.writeBits(v, 64)
			prev = v
			continue
		}
		xor := prev ^ v
		prev = v
		if xor == 0 {
			w.writeBits(0b00, 2)
			stored = 65
			continue
		}
		lead := int(chimpLeadingRound[clz(xor)])
		trail := ctz(xor)
		if trail > chimpThreshold {
			sig := 64 - lead - trail
			w.writeBits(0b01, 2)
			w.writeBits(uint64(chimpLeadingRepr[lead]), 3)
			w.writeBits(uint64(sig), 6)
			w.writeBits(xor>>uint(trail), sig)
			stored = 65
		} else if lead == stored {
			w.writeBits(0b10, 2)
			w.writeBits(xor, 64-lead)
		} else {
			stored = lead
			w.writeBits(0b11, 2)
			w.writeBits(uint64(chimpLeadingRepr[lead]), 3)
			w.writeBits(xor, 64-lead)
		}
	}
}

func (Chimp) decodeValues(r *bitReader, n int, vs []float64) ([]float64, error) {
	var prev uint64
	stored := 0
	for i := 0; i < n; i++ {
		if i == 0 {
			v, err := r.readBits(64)
			if err != nil {
				return nil, err
			}
			prev = v
			vs = append(vs, math.Float64frombits(v))
			continue
		}
		flag, err := r.readBits(2)
		if err != nil {
			return nil, err
		}
		switch flag {
		case 0b00:
		case 0b01:
			l, err := r.readBits(3)
			if err != nil {
				return nil, err
			}
			s, err := r.readBits(6)
			if err != nil {
				return nil, err
			}
			lead := int(chimpLeadingDecode[l])
			sig := int(s)
			if sig == 0 {
				sig = 64
			}
			u, err := r.readBits(sig)
			if err != nil {
				return nil, err
			}
			prev ^= u << uint(64-lead-sig)
		case 0b10:
			u, err := r.readBits(64 - stored)
			if err != nil {
				return nil, err
			}
			prev ^= u
		case 0b11:
			l, err := r.readBits(3)
			if err != nil {
				return nil, err
			}
			stored = int(chimpLeadingDecode[l])
			u, err := r.readBits(64 - stored)
			if err != nil {
				return nil, err
			}
			prev ^= u
		}
		vs = append(vs, math.Float64frombits(prev))
	}
	return vs, nil
}

// Chimp128 compares each value with the previous 128 (ChimpN with
// previousValues = 128): a 7-bit index, a threshold of 13 trailing zeros and
// a table of 2^14 positions indexed by the 14 least significant bits.
type Chimp128 struct{}

const (
	c128N         = 128
	c128Log2      = 7
	c128Threshold = 6 + c128Log2
	c128SetLsb    = 1<<(c128Threshold+1) - 1
	c128ZeroSize  = c128Log2 + 2
	c128OneSize   = c128Log2 + 11
)

func (Chimp128) name() string { return "Chimp128" }

func (Chimp128) encodeValues(w *bitWriter, vs []float64) {
	var stored [c128N]uint64
	var indices [c128SetLsb + 1]int
	storedLead := 65
	index, current := 0, 0
	for i, f := range vs {
		v := math.Float64bits(f)
		if i == 0 {
			stored[current] = v
			w.writeBits(v, 64)
			indices[int(v)&c128SetLsb] = index
			continue
		}
		key := int(v) & c128SetLsb
		var xor uint64
		var prevIdx, trail int
		currIndex := indices[key]
		if index-currIndex < c128N {
			tmp := v ^ stored[currIndex%c128N]
			trail = ctz(tmp)
			if trail > c128Threshold {
				prevIdx = currIndex % c128N
				xor = tmp
			} else {
				prevIdx = index % c128N
				xor = stored[prevIdx] ^ v
			}
		} else {
			prevIdx = index % c128N
			xor = stored[prevIdx] ^ v
		}
		if xor == 0 {
			w.writeBits(uint64(prevIdx), c128ZeroSize)
			storedLead = 65
		} else {
			lead := int(chimpLeadingRound[clz(xor)])
			if trail > c128Threshold {
				sig := 64 - lead - trail
				w.writeBits(uint64(512*(c128N+prevIdx)+64*int(chimpLeadingRepr[lead])+sig), c128OneSize)
				w.writeBits(xor>>uint(trail), sig)
				storedLead = 65
			} else if lead == storedLead {
				w.writeBits(2, 2)
				w.writeBits(xor, 64-lead)
			} else {
				storedLead = lead
				w.writeBits(uint64(24+int(chimpLeadingRepr[lead])), 5)
				w.writeBits(xor, 64-lead)
			}
		}
		current = (current + 1) % c128N
		stored[current] = v
		index++
		indices[key] = index
	}
}

func (Chimp128) decodeValues(r *bitReader, n int, vs []float64) ([]float64, error) {
	var stored [c128N]uint64
	storedLead := 0
	current := 0
	for i := 0; i < n; i++ {
		if i == 0 {
			v, err := r.readBits(64)
			if err != nil {
				return nil, err
			}
			stored[0] = v
			vs = append(vs, math.Float64frombits(v))
			continue
		}
		flag, err := r.readBits(2)
		if err != nil {
			return nil, err
		}
		var v uint64
		switch flag {
		case 0b00:
			idx, err := r.readBits(c128Log2)
			if err != nil {
				return nil, err
			}
			v = stored[idx]
		case 0b01:
			f, err := r.readBits(c128OneSize - 2)
			if err != nil {
				return nil, err
			}
			idx := f >> 9
			lead := int(chimpLeadingDecode[(f>>6)&7])
			sig := int(f & 63)
			if sig == 0 {
				sig = 64
			}
			u, err := r.readBits(sig)
			if err != nil {
				return nil, err
			}
			v = stored[idx] ^ u<<uint(64-lead-sig)
		case 0b10:
			u, err := r.readBits(64 - storedLead)
			if err != nil {
				return nil, err
			}
			v = stored[current] ^ u
		case 0b11:
			l, err := r.readBits(3)
			if err != nil {
				return nil, err
			}
			storedLead = int(chimpLeadingDecode[l])
			u, err := r.readBits(64 - storedLead)
			if err != nil {
				return nil, err
			}
			v = stored[current] ^ u
		}
		current = (current + 1) % c128N
		stored[current] = v
		vs = append(vs, math.Float64frombits(v))
	}
	return vs, nil
}
