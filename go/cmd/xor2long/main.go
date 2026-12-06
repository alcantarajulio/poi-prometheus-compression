// Measures the size of chunks without a start timestamp (st = 0) in XOR v2.45,
// XOR2 v3.16.0 and the XOR2c variant, for chunks of 100 to 240 samples.
// Usage: go run ./cmd/xor2long
package main

import (
	"fmt"
	"math"

	"poi/compression/codec"
)

func main() {
	patterns := []struct {
		name  string
		value func(i int) float64
	}{
		{"constant", func(int) float64 { return 1 }},
		{"counter", func(i int) float64 { return float64(1000 + 7*i) }},
		{"gauge", func(i int) float64 { return 50 + 10*math.Sin(float64(i)/9) }},
	}
	for _, interval := range []int64{15000, 30000, 60000} {
		for _, p := range patterns {
			fmt.Printf("interval %d s, %s\n", interval/1000, p.name)
			fmt.Println("  n    XOR  XOR2  XOR2c")
			for _, n := range []int{100, 120, 127, 128, 160, 200, 240} {
				ts := make([]int64, n)
				vs := make([]float64, n)
				for i := range ts {
					ts[i] = 1764093600000 + int64(i)*interval
					vs[i] = p.value(i)
				}
				fmt.Printf("  %3d  %4d  %4d  %5d\n", n,
					len(codec.XOR245{}.Encode(nil, ts, vs)),
					len(codec.XOR2{}.Encode(nil, ts, vs)),
					len(codec.XOR2c{}.Encode(nil, ts, vs)))
			}
		}
	}
}
