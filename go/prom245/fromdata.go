package prom245

// XORFromBytes rebuilds an XORChunk from its bytes, like FromData(EncXOR, d)
// in tsdb/chunkenc/chunk.go (v2.45.0, line 320).
func XORFromBytes(d []byte) *XORChunk {
	return &XORChunk{b: bstream{count: 0, stream: d}}
}
