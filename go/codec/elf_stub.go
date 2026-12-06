//go:build !elf

package codec

// The Elf port (elf.go) is not in the public repository. It is a translation of
// the authors' reference implementation (github.com/Spatio-Temporal-Lab/elf),
// and that repository declares no license. With elf.go present, build with
// -tags elf to include it.

// ElfAvailable reports whether this build includes the Elf port.
const ElfAvailable = false

// Elf is a placeholder with the same fields as the port. Its methods panic, so
// callers must check ElfAvailable first.
type Elf struct{ Fallbacks *int }

func (Elf) name() string { return "Elf" }

func (Elf) encodeValues(w *bitWriter, vs []float64) {
	panic("codec: this build does not include the Elf port (see elf_stub.go)")
}

func (Elf) decodeValues(r *bitReader, n int, vs []float64) ([]float64, error) {
	panic("codec: this build does not include the Elf port (see elf_stub.go)")
}
