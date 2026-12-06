package codec

import (
	"encoding/binary"
	"errors"
	"fmt"
	"math"
)

// Codec encodes a whole chunk (timestamps and values) and decodes it back.
type Codec interface {
	Name() string
	Encode(dst []byte, ts []int64, vs []float64) []byte
	Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error)
}

// valueCodec encodes only the value column, into a shared bitstream.
type valueCodec interface {
	name() string
	encodeValues(w *bitWriter, vs []float64)
	decodeValues(r *bitReader, n int, vs []float64) ([]float64, error)
}

// ValueChunk joins the Prometheus 2.45 timestamp scheme (delta-of-delta with
// 14, 17, 20 and 64-bit ranges) with a value column from another codec.
// Format: 2 bytes with the number of samples, then the timestamp bitstream and
// then the value bitstream. The header is the same as in XORChunk.
type ValueChunk struct {
	V  valueCodec
	TS TimestampScheme
}

func (c ValueChunk) Name() string {
	if c.TS == nil || c.TS.Name() == "dod" {
		return c.V.name()
	}
	return c.V.name() + "+" + c.TS.Name()
}

func (c ValueChunk) ts() TimestampScheme {
	if c.TS == nil {
		return DodProm245{}
	}
	return c.TS
}

func (c ValueChunk) Encode(dst []byte, ts []int64, vs []float64) []byte {
	w := bitWriter{}
	w.reset(dst)
	w.writeBits(uint64(len(ts)), 16)
	c.ts().encode(&w, ts)
	c.V.encodeValues(&w, vs)
	return w.bytes()
}

func (c ValueChunk) Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error) {
	r := bitReader{b: b}
	n64, err := r.readBits(16)
	if err != nil {
		return nil, nil, err
	}
	n := int(n64)
	ts, err = c.ts().decode(&r, n, ts[:0])
	if err != nil {
		return nil, nil, fmt.Errorf("%s timestamps: %w", c.Name(), err)
	}
	vs, err = c.V.decodeValues(&r, n, vs[:0])
	if err != nil {
		return nil, nil, fmt.Errorf("%s values: %w", c.Name(), err)
	}
	return ts, vs, nil
}

// TimestampScheme encodes the timestamp column.
type TimestampScheme interface {
	Name() string
	encode(w *bitWriter, ts []int64)
	decode(r *bitReader, n int, ts []int64) ([]int64, error)
}

// DodProm245 reproduces the timestamp encoding of xorAppender.Append in
// Prometheus 2.45: a varint for the first timestamp, a uvarint for the first
// delta and delta-of-delta with prefixes 0, 10, 110, 1110 and 1111.
type DodProm245 struct{}

func (DodProm245) Name() string { return "dod" }

func bitRange(x int64, nbits uint8) bool {
	return -((1<<(nbits-1))-1) <= x && x <= 1<<(nbits-1)
}

func (DodProm245) encode(w *bitWriter, ts []int64) {
	var buf [binary.MaxVarintLen64]byte
	var tDelta int64
	for i, t := range ts {
		switch i {
		case 0:
			for _, c := range buf[:binary.PutVarint(buf[:], t)] {
				w.writeByte(c)
			}
		case 1:
			tDelta = t - ts[0]
			for _, c := range buf[:binary.PutUvarint(buf[:], uint64(tDelta))] {
				w.writeByte(c)
			}
		default:
			d := t - ts[i-1]
			dod := d - tDelta
			tDelta = d
			switch {
			case dod == 0:
				w.writeBit(false)
			case bitRange(dod, 14):
				w.writeBits(0b10, 2)
				w.writeBits(uint64(dod), 14)
			case bitRange(dod, 17):
				w.writeBits(0b110, 3)
				w.writeBits(uint64(dod), 17)
			case bitRange(dod, 20):
				w.writeBits(0b1110, 4)
				w.writeBits(uint64(dod), 20)
			default:
				w.writeBits(0b1111, 4)
				w.writeBits(uint64(dod), 64)
			}
		}
	}
}

func readSigned(r *bitReader, sz int) (int64, error) {
	u, err := r.readBits(sz)
	if err != nil {
		return 0, err
	}
	if sz == 64 {
		return int64(u), nil
	}
	if u > 1<<(sz-1) {
		return int64(u) - 1<<sz, nil
	}
	return int64(u), nil
}

func (DodProm245) decode(r *bitReader, n int, ts []int64) ([]int64, error) {
	var t, tDelta int64
	for i := 0; i < n; i++ {
		switch i {
		case 0:
			v, err := binary.ReadVarint(r)
			if err != nil {
				return nil, err
			}
			t = v
		case 1:
			v, err := binary.ReadUvarint(r)
			if err != nil {
				return nil, err
			}
			tDelta = int64(v)
			t += tDelta
		default:
			var prefix, sz int
			for prefix < 4 {
				bit, err := r.readBit()
				if err != nil {
					return nil, err
				}
				if !bit {
					break
				}
				prefix++
			}
			switch prefix {
			case 0:
				sz = 0
			case 1:
				sz = 14
			case 2:
				sz = 17
			case 3:
				sz = 20
			case 4:
				sz = 64
			}
			var dod int64
			if sz > 0 {
				v, err := readSigned(r, sz)
				if err != nil {
					return nil, err
				}
				dod = v
			}
			tDelta += dod
			t += tDelta
		}
		ts = append(ts, t)
	}
	return ts, nil
}

// DodSmall is the timestamp variant evaluated in RQ5: it adds a 7-bit range
// (prefix 10) for small deviations and keeps the 2.45 ranges, each with one more
// prefix bit.
// Prefixes: 0 (dod = 0), 10 + 7 bits, 110 + 14, 1110 + 17, 11110 + 20, 11111 + 64.
type DodSmall struct{}

func (DodSmall) Name() string { return "dod7" }

func (DodSmall) encode(w *bitWriter, ts []int64) {
	var buf [binary.MaxVarintLen64]byte
	var tDelta int64
	for i, t := range ts {
		switch i {
		case 0:
			for _, c := range buf[:binary.PutVarint(buf[:], t)] {
				w.writeByte(c)
			}
		case 1:
			tDelta = t - ts[0]
			for _, c := range buf[:binary.PutUvarint(buf[:], uint64(tDelta))] {
				w.writeByte(c)
			}
		default:
			d := t - ts[i-1]
			dod := d - tDelta
			tDelta = d
			switch {
			case dod == 0:
				w.writeBit(false)
			case bitRange(dod, 7):
				w.writeBits(0b10, 2)
				w.writeBits(uint64(dod), 7)
			case bitRange(dod, 14):
				w.writeBits(0b110, 3)
				w.writeBits(uint64(dod), 14)
			case bitRange(dod, 17):
				w.writeBits(0b1110, 4)
				w.writeBits(uint64(dod), 17)
			case bitRange(dod, 20):
				w.writeBits(0b11110, 5)
				w.writeBits(uint64(dod), 20)
			default:
				w.writeBits(0b11111, 5)
				w.writeBits(uint64(dod), 64)
			}
		}
	}
}

func (DodSmall) decode(r *bitReader, n int, ts []int64) ([]int64, error) {
	var t, tDelta int64
	sizes := [6]int{0, 7, 14, 17, 20, 64}
	for i := 0; i < n; i++ {
		switch i {
		case 0:
			v, err := binary.ReadVarint(r)
			if err != nil {
				return nil, err
			}
			t = v
		case 1:
			v, err := binary.ReadUvarint(r)
			if err != nil {
				return nil, err
			}
			tDelta = int64(v)
			t += tDelta
		default:
			prefix := 0
			for prefix < 5 {
				bit, err := r.readBit()
				if err != nil {
					return nil, err
				}
				if !bit {
					break
				}
				prefix++
			}
			var dod int64
			if sz := sizes[prefix]; sz > 0 {
				v, err := readSigned(r, sz)
				if err != nil {
					return nil, err
				}
				dod = v
			}
			tDelta += dod
			t += tDelta
		}
		ts = append(ts, t)
	}
	return ts, nil
}

// TimestampBits returns how many bits the scheme spends on the ts column.
func TimestampBits(s TimestampScheme, ts []int64) int {
	w := bitWriter{}
	s.encode(&w, ts)
	return int(w.bits())
}

// ValueBits returns how many bits the codec spends on the value column alone.
func ValueBits(c ValueChunk, vs []float64) int {
	w := bitWriter{}
	c.V.encodeValues(&w, vs)
	return int(w.bits())
}

// SameBits compares values bit by bit (staleness NaN included).
func SameBits(a, b []float64) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if math.Float64bits(a[i]) != math.Float64bits(b[i]) {
			return false
		}
	}
	return true
}

func SameInts(a, b []int64) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

var ErrRoundTrip = errors.New("decoded data differs from the input")
