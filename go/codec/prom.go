package codec

import (
	"poi/compression/prom245"
	"poi/compression/prom316"
	"poi/compression/prom316c"
)

// XOR245 uses the Prometheus 2.45.0 XORChunk with no change to the algorithm.
type XOR245 struct{}

func (XOR245) Name() string { return "XOR" }

func (XOR245) Encode(dst []byte, ts []int64, vs []float64) []byte {
	c := prom245.NewXORChunk()
	app, _ := c.Appender()
	for i := range ts {
		app.Append(ts[i], vs[i])
	}
	return append(dst[:0], c.Bytes()...)
}

func (XOR245) Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error) {
	it := prom245.XORFromBytes(b).Iterator(nil)
	ts, vs = ts[:0], vs[:0]
	for it.Next() == prom245.ValFloat {
		t, v := it.At()
		ts = append(ts, t)
		vs = append(vs, v)
	}
	return ts, vs, it.Err()
}

// XOR2 uses the Prometheus 3.16.0 XOR2Chunk, without a start timestamp (st = 0).
type XOR2 struct{}

func (XOR2) Name() string { return "XOR2" }

func (XOR2) Encode(dst []byte, ts []int64, vs []float64) []byte {
	c := prom316.NewXOR2Chunk()
	app, _ := c.Appender()
	for i := range ts {
		app.Append(0, ts[i], vs[i])
	}
	return append(dst[:0], c.Bytes()...)
}

func (XOR2) Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error) {
	c := prom316.NewXOR2Chunk()
	c.Reset(b)
	it := c.Iterator(nil)
	ts, vs = ts[:0], vs[:0]
	for it.Next() == prom316.ValFloat {
		t, v := it.At()
		ts = append(ts, t)
		vs = append(vs, v)
	}
	return ts, vs, it.Err()
}

// XOR2c is the v3.16.0 XOR2 without the start timestamp path at sample 127
// when st == 0 (package prom316c). It measures the cost of that path.
type XOR2c struct{}

func (XOR2c) Name() string { return "XOR2c" }

func (XOR2c) Encode(dst []byte, ts []int64, vs []float64) []byte {
	c := prom316c.NewXOR2Chunk()
	app, _ := c.Appender()
	for i := range ts {
		app.Append(0, ts[i], vs[i])
	}
	return append(dst[:0], c.Bytes()...)
}

func (XOR2c) Decode(b []byte, ts []int64, vs []float64) ([]int64, []float64, error) {
	c := prom316c.NewXOR2Chunk()
	c.Reset(b)
	it := c.Iterator(nil)
	ts, vs = ts[:0], vs[:0]
	for it.Next() == prom316c.ValFloat {
		t, v := it.At()
		ts = append(ts, t)
		vs = append(vs, v)
	}
	return ts, vs, it.Err()
}
