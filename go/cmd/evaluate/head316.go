package main

import (
	"math"

	"poi/compression/prom245"
	"poi/compression/prom316"
	"poi/compression/prom316c"
)

// Simulation of the version 3.16.0 head (memSeries.appendPreprocessor in
// tsdb/head_append.go): on top of the 2.45 cut, it cuts the chunk when the chunk
// exceeds MaxBytesPerXORChunkBeforeAppend (1005 bytes) before an append, and
// computeChunkEndTime uses floating-point division with a floor. Each codec cuts
// its own chunks, because the byte limit depends on the encoded size.

const maxBytesBeforeAppend = prom316.MaxBytesPerXORChunkBeforeAppend

type liveChunk struct {
	bytes func() []byte
	n     func() int
	app   func(t int64, v float64)
}

var codecsHead316 = []struct {
	name   string
	create func() liveChunk
}{
	{"XOR", func() liveChunk {
		c := prom245.NewXORChunk()
		a, _ := c.Appender()
		return liveChunk{c.Bytes, c.NumSamples, a.Append}
	}},
	{"XOR2", func() liveChunk {
		c := prom316.NewXOR2Chunk()
		a, _ := c.Appender()
		return liveChunk{c.Bytes, c.NumSamples, func(t int64, v float64) { a.Append(0, t, v) }}
	}},
	{"XOR2c", func() liveChunk {
		c := prom316c.NewXOR2Chunk()
		a, _ := c.Appender()
		return liveChunk{c.Bytes, c.NumSamples, func(t int64, v float64) { a.Append(0, t, v) }}
	}},
}

func computeChunkEndTime316(start, cur, maxT int64, ratioToFull float64) int64 {
	n := float64(maxT-start) / (float64(cur-start+1) * ratioToFull)
	if n <= 1 {
		return maxT
	}
	return int64(float64(start) + float64(maxT-start)/math.Floor(n))
}

// head316 returns, for one series, the number of chunks and the sum of their bytes.
func head316(t []int64, v []float64, create func() liveChunk, spc int) (chunks, total int) {
	var c *liveChunk
	var minT, maxT, nextAt int64
	closeChunk := func() {
		if c != nil {
			total += len(c.bytes())
			chunks++
		}
	}
	cut := func(ti int64) {
		closeChunk()
		nc := create()
		c = &nc
		minT, maxT = ti, math.MinInt64
		nextAt = rangeForTimestamp(ti, chunkRange)
	}
	for i, ti := range t {
		created := false
		if c == nil {
			cut(ti)
			created = true
		}
		if maxT >= ti {
			continue // out of order
		}
		if !created && len(c.bytes()) > maxBytesBeforeAppend {
			cut(ti)
			created = true
		}
		n := c.n()
		if n == 0 {
			minT = ti
			nextAt = rangeForTimestamp(minT, chunkRange)
		}
		if n == spc/4 {
			nextAt = computeChunkEndTime316(minT, maxT, nextAt, 4)
		}
		if ti >= nextAt || n >= spc*2 {
			cut(ti)
		}
		c.app(ti, v[i])
		maxT = ti
	}
	closeChunk()
	return chunks, total
}
