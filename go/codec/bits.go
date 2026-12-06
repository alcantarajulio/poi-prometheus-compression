// Package codec holds the chunk codecs compared in the project.
//
// XOR (Prometheus 2.45) and XOR2 (Prometheus 3.16) use the original Prometheus
// code (packages prom245 and prom316). Chimp, Chimp128, Elf and ALP are Go
// ports of the authors' reference implementations; each file says where it
// came from and what was adapted to the Prometheus chunk.
package codec

import (
	"errors"
	"math/bits"
)

var errEOF = errors.New("end of bitstream")

// bitWriter writes bits from the most to the least significant, in the same
// order as the Prometheus bstream and the authors' OutputBitStream.
type bitWriter struct {
	b []byte
	n uint // bits written
}

func (w *bitWriter) reset(buf []byte) { w.b = buf[:0]; w.n = 0 }

func (w *bitWriter) writeBit(bit bool) {
	if w.n%8 == 0 {
		w.b = append(w.b, 0)
	}
	if bit {
		w.b[len(w.b)-1] |= 1 << (7 - w.n%8)
	}
	w.n++
}

// writeBits writes the nbits least significant bits of u (nbits <= 64).
func (w *bitWriter) writeBits(u uint64, nbits int) {
	if nbits <= 0 {
		return
	}
	if nbits < 64 {
		u &= (1 << uint(nbits)) - 1
	}
	for nbits > 0 {
		if w.n%8 == 0 {
			w.b = append(w.b, 0)
		}
		free := int(8 - w.n%8) // free bits in the last byte
		take := free
		if nbits < take {
			take = nbits
		}
		chunk := byte(u >> uint(nbits-take) & (1<<uint(take) - 1))
		w.b[len(w.b)-1] |= chunk << uint(free-take)
		w.n += uint(take)
		nbits -= take
	}
}

func (w *bitWriter) writeByte(c byte) { w.writeBits(uint64(c), 8) }

func (w *bitWriter) bits() uint    { return w.n }
func (w *bitWriter) bytes() []byte { return w.b }

type bitReader struct {
	b   []byte
	pos uint
}

func (r *bitReader) readBit() (bool, error) {
	if r.pos >= uint(len(r.b))*8 {
		return false, errEOF
	}
	bit := r.b[r.pos/8]&(1<<(7-r.pos%8)) != 0
	r.pos++
	return bit, nil
}

func (r *bitReader) readBits(nbits int) (uint64, error) {
	if nbits == 0 {
		return 0, nil
	}
	if r.pos+uint(nbits) > uint(len(r.b))*8 {
		return 0, errEOF
	}
	var u uint64
	for nbits > 0 {
		avail := int(8 - r.pos%8)
		take := avail
		if nbits < take {
			take = nbits
		}
		c := r.b[r.pos/8] >> uint(avail-take) & (1<<uint(take) - 1)
		u = u<<uint(take) | uint64(c)
		r.pos += uint(take)
		nbits -= take
	}
	return u, nil
}

func (r *bitReader) readByte() (byte, error) {
	u, err := r.readBits(8)
	return byte(u), err
}

// ReadByte lets binary.ReadUvarint/ReadVarint read from the bitstream.
func (r *bitReader) ReadByte() (byte, error) { return r.readByte() }

func clz(x uint64) int { return bits.LeadingZeros64(x) }
func ctz(x uint64) int { return bits.TrailingZeros64(x) }
