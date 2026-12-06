// readprof reads every sample of a TSDB block, like alprewrite's readAll, and
// reports time, allocations, chunk counts and encoding switches. With
// -cpuprofile it writes a CPU profile of the measured runs.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"math"
	"os"
	"runtime"
	"runtime/pprof"
	"sort"
	"time"

	"github.com/prometheus/common/promslog"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/tsdb"
	"github.com/prometheus/prometheus/tsdb/chunkenc"

	"readprof/alpfast"
)

var sink float64

type stats struct {
	sum               uint64 // Order-dependent hash of every timestamp and value bit pattern.
	samples, switches int
	chunks            map[chunkenc.Encoding]int
}

// read iterates over all samples. With perEnc it keeps one iterator per
// encoding, so a change of encoding between chunks does not drop the iterator.
func read(b *tsdb.Block, perEnc, alpCopy bool) (time.Duration, stats) {
	q, err := tsdb.NewBlockChunkQuerier(b, math.MinInt64, math.MaxInt64)
	if err != nil {
		log.Fatal(err)
	}
	defer q.Close()
	st := stats{chunks: map[chunkenc.Encoding]int{}}
	var it chunkenc.Iterator
	its := map[chunkenc.Encoding]chunkenc.Iterator{}
	last := chunkenc.EncNone
	var fc alpfast.ALPChunk
	var fit alpfast.Iterator
	sum := 0.0
	t0 := time.Now()
	ss := q.Select(context.Background(), false, nil, labels.MustNewMatcher(labels.MatchRegexp, labels.MetricName, ".+"))
	for ss.Next() {
		ci := ss.At().Iterator(nil)
		for ci.Next() {
			c := ci.At().Chunk
			e := c.Encoding()
			st.chunks[e]++
			if last != chunkenc.EncNone && e != last {
				st.switches++
			}
			last = e
			if alpCopy && e == chunkenc.EncALP {
				fc.Reset(c.Bytes())
				fit = fc.Iterator(fit)
				for fit.Next() == alpfast.ValFloat {
					t, v := fit.At()
					st.sum = (st.sum ^ uint64(t)) * 1099511628211
					st.sum = (st.sum ^ math.Float64bits(v)) * 1099511628211
					sum += v
					st.samples++
				}
				if err := fit.Err(); err != nil {
					log.Fatal(err)
				}
				continue
			}
			if perEnc {
				it = c.Iterator(its[e])
				its[e] = it
			} else {
				it = c.Iterator(it)
			}
			for it.Next() == chunkenc.ValFloat {
				t, v := it.At()
				st.sum = (st.sum ^ uint64(t)) * 1099511628211
				st.sum = (st.sum ^ math.Float64bits(v)) * 1099511628211
				sum += v
				st.samples++
			}
			if err := it.Err(); err != nil {
				log.Fatal(err)
			}
		}
		if err := ci.Err(); err != nil {
			log.Fatal(err)
		}
	}
	if err := ss.Err(); err != nil {
		log.Fatal(err)
	}
	d := time.Since(t0)
	sink += sum
	return d, st
}

func main() {
	dir := flag.String("block", "", "block directory")
	perEnc := flag.Bool("perenc", false, "keep one iterator per encoding")
	alpCopy := flag.Bool("alpcopy", false, "decode ALP chunks with the alpfast copy of chunkenc (implies one iterator per encoding)")
	runs := flag.Int("runs", 3, "measured runs after one warm-up read")
	prof := flag.String("cpuprofile", "", "write a CPU profile of the measured runs")
	flag.Parse()
	b, err := tsdb.OpenBlock(promslog.NewNopLogger(), *dir, chunkenc.NewPool(), nil)
	if err != nil {
		log.Fatal(err)
	}
	defer b.Close()
	_, st := read(b, *perEnc || *alpCopy, *alpCopy) // Warm-up: fills the page cache.
	if *prof != "" {
		f, err := os.Create(*prof)
		if err != nil {
			log.Fatal(err)
		}
		pprof.StartCPUProfile(f)
		defer pprof.StopCPUProfile()
	}
	var ds []float64
	var m0, m1 runtime.MemStats
	runtime.ReadMemStats(&m0)
	for i := 0; i < *runs; i++ {
		d, _ := read(b, *perEnc || *alpCopy, *alpCopy)
		ds = append(ds, d.Seconds())
	}
	runtime.ReadMemStats(&m1)
	sort.Float64s(ds)
	encs := []string{}
	for e, n := range st.chunks {
		encs = append(encs, fmt.Sprintf("%s=%d", e, n))
	}
	sort.Strings(encs)
	n := float64(*runs)
	fmt.Printf("%s perenc=%v alpcopy=%v: median %.2f s [%.2f, %.2f], %.1f ns/sample; %d samples; chunks %v; encoding switches %d; hash %016x; per run %.0f mallocs, %.0f MB allocated\n",
		*dir, *perEnc, *alpCopy, ds[len(ds)/2], ds[0], ds[len(ds)-1], ds[len(ds)/2]*1e9/float64(st.samples), st.samples, encs, st.switches, st.sum,
		float64(m1.Mallocs-m0.Mallocs)/n, float64(m1.TotalAlloc-m0.TotalAlloc)/n/1e6)
}
