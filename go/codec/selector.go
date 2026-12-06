package codec

import "fmt"

// Registry returns the compared codecs, in the order of the selector identifiers.
// Elf is included only when the build has the Elf port (see elf_stub.go).
func Registry() []Codec {
	r := []Codec{
		XOR245{},
		XOR2{},
		ValueChunk{V: Chimp{}},
		ValueChunk{V: Chimp128{}},
	}
	if ElfAvailable {
		r = append(r, ValueChunk{V: Elf{}})
	}
	return append(r, ValueChunk{V: ALP{}})
}

// Selector is the proposed evolution: when the chunk closes, it encodes the
// chunk with each candidate and keeps the smallest result. The codec identifier
// takes 3 bits in the proposed format; here it takes the first byte of the
// chunk, because the Prometheus chunk file already reserves 1 encoding byte per chunk.
type Selector struct {
	Label      string
	Candidates []Codec
}

func (s Selector) Name() string { return s.Label }

func (s Selector) Encode(dst []byte, ts []int64, vs []float64) []byte {
	var best []byte
	bestID := 0
	buf := make([]byte, 0, 256)
	for id, c := range s.Candidates {
		b := c.Encode(buf[:0], ts, vs)
		if best == nil || len(b) < len(best) {
			best = append(best[:0], b...)
			bestID = id
		}
	}
	dst = append(dst[:0], byte(bestID))
	return append(dst, best...)
}

func (s Selector) Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error) {
	if len(b) == 0 || int(b[0]) >= len(s.Candidates) {
		return nil, nil, fmt.Errorf("selector: invalid identifier")
	}
	return s.Candidates[b[0]].Decode(b[1:], ts, vs)
}

// Chosen returns the name of the codec chosen for a chunk encoded by the selector.
func (s Selector) Chosen(b []byte) string { return s.Candidates[b[0]].Name() }
