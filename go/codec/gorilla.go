package codec

import "math"

// GorillaValues is the value part of the Prometheus 2.45 XORChunk
// (xorWrite/xorRead in tsdb/chunkenc/xor.go), split from the timestamps.
// It splits the XOR cost into timestamp bits and value bits:
// ValueChunk{V: GorillaValues{}} has exactly the same number of bits as XOR.
type GorillaValues struct{}

func (GorillaValues) name() string { return "Gorilla" }

func (GorillaValues) encodeValues(w *bitWriter, vs []float64) {
	var leading, trailing uint8 = 0xff, 0
	var prev uint64
	for i, f := range vs {
		v := math.Float64bits(f)
		if i == 0 {
			w.writeBits(v, 64)
			prev = v
			continue
		}
		delta := v ^ prev
		prev = v
		if delta == 0 {
			w.writeBit(false)
			continue
		}
		w.writeBit(true)
		l := uint8(clz(delta))
		t := uint8(ctz(delta))
		if l >= 32 {
			l = 31
		}
		if leading != 0xff && l >= leading && t >= trailing {
			w.writeBit(false)
			w.writeBits(delta>>trailing, 64-int(leading)-int(trailing))
			continue
		}
		leading, trailing = l, t
		w.writeBit(true)
		w.writeBits(uint64(l), 5)
		sig := 64 - l - t
		w.writeBits(uint64(sig), 6) // 64 becomes 0, as in Prometheus
		w.writeBits(delta>>t, int(sig))
	}
}

func (GorillaValues) decodeValues(r *bitReader, n int, vs []float64) ([]float64, error) {
	var leading, trailing uint8
	var prev uint64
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
		bit, err := r.readBit()
		if err != nil {
			return nil, err
		}
		if !bit {
			vs = append(vs, math.Float64frombits(prev))
			continue
		}
		bit, err = r.readBit()
		if err != nil {
			return nil, err
		}
		if bit {
			l, err := r.readBits(5)
			if err != nil {
				return nil, err
			}
			sig, err := r.readBits(6)
			if err != nil {
				return nil, err
			}
			if sig == 0 {
				sig = 64
			}
			leading = uint8(l)
			trailing = 64 - leading - uint8(sig)
		}
		mbits := 64 - int(leading) - int(trailing)
		u, err := r.readBits(mbits)
		if err != nil {
			return nil, err
		}
		prev ^= u << trailing
		vs = append(vs, math.Float64frombits(prev))
	}
	return vs, nil
}
