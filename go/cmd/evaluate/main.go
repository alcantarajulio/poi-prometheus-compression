// Command evaluate reads the collected sample, cuts the chunks as the
// Prometheus 2.45 head does and measures every codec on every chunk.
//
// Usage:
//
//	go run ./cmd/evaluate -sample ../data/sample -out ../data/results
//	go run ./cmd/evaluate -sample ../data/sample -out ../data/results -timing 7
//
// Elf is measured only when the build includes the Elf port (-tags elf, see
// codec/elf_stub.go). Without it, the Elf columns are left out of the CSV.
package main

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"math"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"time"

	"poi/compression/codec"
)

type series struct {
	id        int
	metric    string
	job       string
	typ       string
	t         []int64
	v         []float64
	groupSize int // series in the (metric, job, instance) group on the server
}

type chunk struct {
	s    *series
	idx  int
	t    []int64
	v    []float64
	nAll int
}

const chunkRange = 2 * 3600 * 1000

// samplesPerChunk is the target number of samples per chunk
// (--storage.tsdb.samples-per-chunk, 120 at the LSD). The -samples-per-chunk
// flag changes the target for the sensitivity analysis.
var samplesPerChunk = 120

func rangeForTimestamp(t, width int64) int64 { return (t/width)*width + width }

func computeChunkEndTime(start, cur, max int64) int64 {
	n := (max - start) / ((cur - start + 1) * 4)
	if n <= 1 {
		return max
	}
	return start + (max-start)/n
}

// cutChunks reproduces memSeries.appendPreprocessor from Prometheus 2.45
// (tsdb/head_append.go, lines 1336-1393) for a series that starts at a block
// boundary.
func cutChunks(t []int64) [][2]int {
	var out [][2]int
	start, n := -1, 0
	var minT, maxT, nextAt int64
	for i, ti := range t {
		if start >= 0 && maxT >= ti {
			continue // out of order: Prometheus drops it
		}
		if start < 0 {
			start, n, minT, nextAt = i, 0, ti, rangeForTimestamp(ti, chunkRange)
		}
		if n == 0 {
			minT = ti
			nextAt = rangeForTimestamp(minT, chunkRange)
		}
		if n == samplesPerChunk/4 {
			nextAt = computeChunkEndTime(minT, maxT, nextAt)
		}
		if ti >= nextAt || n >= samplesPerChunk*2 {
			out = append(out, [2]int{start, i})
			start, n, minT, nextAt = i, 0, ti, rangeForTimestamp(ti, chunkRange)
		}
		n++
		maxT = ti
	}
	if start >= 0 {
		out = append(out, [2]int{start, len(t)})
	}
	return out
}

func metricType(meta map[string][]struct {
	Type string `json:"type"`
}, name string) string {
	cands := []string{name}
	for _, suf := range []string{"_total", "_bucket", "_sum", "_count", "_created", "_info"} {
		if strings.HasSuffix(name, suf) {
			cands = append(cands, strings.TrimSuffix(name, suf))
		}
	}
	for _, c := range cands {
		if m, ok := meta[c]; ok && len(m) > 0 {
			t := m[0].Type
			if strings.HasSuffix(name, "_bucket") && t == "histogram" {
				return "histogram_bucket"
			}
			if (strings.HasSuffix(name, "_sum") || strings.HasSuffix(name, "_count")) && (t == "histogram" || t == "summary") {
				return t + "_" + name[strings.LastIndex(name, "_")+1:]
			}
			return t
		}
	}
	return "missing"
}

func readSample(dir string) ([]*series, int64, int64) {
	var win struct {
		Start int64 `json:"start_ms"`
		End   int64 `json:"end_ms"`
	}
	must(readJSON(filepath.Join(dir, "window.json"), &win))
	var meta map[string][]struct {
		Type string `json:"type"`
	}
	_ = readJSON(filepath.Join(dir, "meta", "metadata.json"), &meta)
	files, _ := filepath.Glob(filepath.Join(dir, "groups", "*.json"))
	sort.Strings(files)
	var out []*series
	for _, a := range files {
		var g struct {
			Metric    string `json:"metric"`
			Job       string `json:"job"`
			GroupSize int    `json:"group_size"`
			Series    []struct {
				T []int64  `json:"t"`
				V []string `json:"v"`
			} `json:"series"`
		}
		must(readJSON(a, &g))
		for _, s := range g.Series {
			se := &series{id: len(out), metric: g.Metric, job: g.Job, typ: metricType(meta, g.Metric), groupSize: g.GroupSize}
			for i, ts := range s.T {
				if ts < win.Start || ts >= win.End {
					continue
				}
				f, err := strconv.ParseFloat(s.V[i], 64)
				must(err)
				se.t = append(se.t, ts)
				se.v = append(se.v, f)
			}
			if len(se.t) > 0 {
				out = append(out, se)
			}
		}
	}
	return out, win.Start, win.End
}

func readJSON(p string, v any) error {
	b, err := os.ReadFile(p)
	if err != nil {
		return err
	}
	return json.Unmarshal(b, v)
}

func must(err error) {
	if err != nil {
		log.Fatal(err)
	}
}

func decimalPlaces(v float64) int {
	if math.IsNaN(v) || math.IsInf(v, 0) {
		return -1
	}
	s := strconv.FormatFloat(v, 'e', -1, 64) // shortest exact representation
	mant, expS, _ := strings.Cut(s, "e")
	exp, _ := strconv.Atoi(expS)
	dig := len(strings.TrimLeft(strings.ReplaceAll(mant, ".", ""), "-"))
	c := dig - 1 - exp
	if c < 0 {
		c = 0
	}
	return c
}

func main() {
	sample := flag.String("sample", "../data/sample", "collected sample directory")
	out := flag.String("out", "../data/results", "results directory")
	timing := flag.Int("timing", 0, "repetitions of the timing measurement (0 = no timing)")
	suffix := flag.String("suffix", "", "suffix of the output files")
	flag.IntVar(&samplesPerChunk, "samples-per-chunk", 120, "target samples per chunk in the head")
	h316 := flag.Bool("head316", false, "write head316.csv with the 3.16 head cut (with the byte limit) for XOR, XOR2 and XOR2c")
	valuesFile := flag.String("values", "", "if set, write the bits of every value of every chunk (hex, one chunk per line, in CSV order)")
	flag.Parse()
	var dump *bufio.Writer
	if *valuesFile != "" {
		f, err := os.Create(*valuesFile)
		must(err)
		defer f.Close()
		dump = bufio.NewWriter(f)
		defer dump.Flush()
	}
	must(os.MkdirAll(*out, 0o755))

	all, start, end := readSample(*sample)
	if *h316 {
		f, err := os.Create(filepath.Join(*out, "head316"+*suffix+".csv"))
		must(err)
		hw := csv.NewWriter(f)
		must(hw.Write([]string{"codec", "samples_per_chunk", "chunks", "bytes", "samples"}))
		for _, spc := range []int{120, 240} {
			for _, cd := range codecsHead316 {
				nch, nb, ns := 0, 0, 0
				for _, se := range all {
					c, b := head316(se.t, se.v, cd.create, spc)
					nch += c
					nb += b
					ns += len(se.t)
				}
				must(hw.Write([]string{cd.name, strconv.Itoa(spc), strconv.Itoa(nch), strconv.Itoa(nb), strconv.Itoa(ns)}))
			}
		}
		hw.Flush()
		must(f.Close())
	}
	var chunks []chunk
	for _, s := range all {
		for k, b := range cutChunks(s.t) {
			chunks = append(chunks, chunk{s: s, idx: k, t: s.t[b[0]:b[1]], v: s.v[b[0]:b[1]]})
		}
	}
	nSamples := 0
	for _, c := range chunks {
		nSamples += len(c.t)
	}
	log.Printf("%d series, %d chunks, %d samples, window %d-%d", len(all), len(chunks), nSamples, start, end)

	var elfFallbacks, alpRD, alpOrig int
	reg := []codec.Codec{
		codec.XOR245{},
		codec.XOR2{},
		codec.ValueChunk{V: codec.Chimp{}},
		codec.ValueChunk{V: codec.Chimp128{}},
	}
	valOnly := map[string]codec.ValueChunk{
		"Gorilla":  {V: codec.GorillaValues{}},
		"Chimp":    {V: codec.Chimp{}},
		"Chimp128": {V: codec.Chimp128{}},
		"ALP":      {V: codec.ALP{}},
	}
	valNames := []string{"Gorilla", "Chimp", "Chimp128"}
	if codec.ElfAvailable {
		reg = append(reg, codec.ValueChunk{V: codec.Elf{Fallbacks: &elfFallbacks}})
		valOnly["Elf"] = codec.ValueChunk{V: codec.Elf{}}
		valNames = append(valNames, "Elf")
	}
	reg = append(reg,
		codec.ValueChunk{V: codec.ALP{RD: &alpRD, Orig: &alpOrig}},
		codec.XOR2c{}, // outside the selector; measures the ST path at sample 127
	)
	valNames = append(valNames, "ALP")

	f, err := os.Create(filepath.Join(*out, "chunks"+*suffix+".csv"))
	must(err)
	w := csv.NewWriter(f)
	head := []string{"series", "metric", "job", "type", "group_size", "chunk", "n", "t0", "interval_ms",
		"constant", "integer", "max_decimals", "repeats", "dod_zero", "has_nan",
		"ts_bits_dod", "ts_bits_dod7", "ts_bits_ideal"}
	for _, c := range reg {
		head = append(head, "bytes_"+c.Name())
	}
	for _, n := range valNames {
		head = append(head, "vbits_"+n)
	}
	head = append(head, "alp_rd", "alp_bits_original_layout")
	must(w.Write(head))

	failures := 0
	var buf []byte
	tsBuf, vsBuf := make([]int64, 0, 512), make([]float64, 0, 512)
	for _, c := range chunks {
		n := len(c.t)
		constant, integer, hasNaN := true, true, false
		decimals, rep, dodz := 0, 0, 0
		for i, v := range c.v {
			if math.Float64bits(v) != math.Float64bits(c.v[0]) {
				constant = false
			}
			if math.IsNaN(v) || math.IsInf(v, 0) || v != math.Trunc(v) {
				integer = false
			}
			if math.IsNaN(v) {
				hasNaN = true
			}
			if cd := decimalPlaces(v); cd > decimals {
				decimals = cd
			}
			if i > 0 && math.Float64bits(v) == math.Float64bits(c.v[i-1]) {
				rep++
			}
			if i > 1 && c.t[i]-c.t[i-1] == c.t[i-1]-c.t[i-2] {
				dodz++
			}
		}
		var interval int64
		if n > 1 {
			ds := make([]int64, n-1)
			for i := 1; i < n; i++ {
				ds[i-1] = c.t[i] - c.t[i-1]
			}
			sort.Slice(ds, func(i, j int) bool { return ds[i] < ds[j] })
			interval = ds[len(ds)/2]
		}
		ideal := make([]int64, n)
		for i := range ideal {
			ideal[i] = c.t[0] + int64(i)*interval
		}
		frac := func(k, tot int) string {
			if tot <= 0 {
				return ""
			}
			return strconv.FormatFloat(float64(k)/float64(tot), 'f', 4, 64)
		}
		row := []string{strconv.Itoa(c.s.id), c.s.metric, c.s.job, c.s.typ, strconv.Itoa(c.s.groupSize),
			strconv.Itoa(c.idx), strconv.Itoa(n), strconv.FormatInt(c.t[0], 10), strconv.FormatInt(interval, 10),
			strconv.FormatBool(constant), strconv.FormatBool(integer), strconv.Itoa(decimals),
			frac(rep, n-1), frac(dodz, n-2), strconv.FormatBool(hasNaN),
			strconv.Itoa(codec.TimestampBits(codec.DodProm245{}, c.t)),
			strconv.Itoa(codec.TimestampBits(codec.DodSmall{}, c.t)),
			strconv.Itoa(codec.TimestampBits(codec.DodProm245{}, ideal))}
		rd := false
		origBefore := alpOrig
		for _, cd := range reg {
			rdBefore := alpRD
			buf = cd.Encode(buf[:0], c.t, c.v)
			if alpRD > rdBefore {
				rd = true
			}
			gt, gv, err := cd.Decode(buf, tsBuf, vsBuf)
			if err != nil || !codec.SameInts(c.t, gt) || !codec.SameBits(c.v, gv) {
				failures++
				log.Printf("ROUND TRIP FAILURE %s series %d (%s) chunk %d: %v", cd.Name(), c.s.id, c.s.metric, c.idx, err)
			}
			row = append(row, strconv.Itoa(len(buf)))
		}
		for _, nm := range valNames {
			row = append(row, strconv.Itoa(codec.ValueBits(valOnly[nm], c.v)))
		}
		row = append(row, strconv.FormatBool(rd), strconv.Itoa(alpOrig-origBefore))
		must(w.Write(row))
		if dump != nil {
			for i, v := range c.v {
				if i > 0 {
					dump.WriteByte(' ')
				}
				dump.WriteString(strconv.FormatUint(math.Float64bits(v), 16))
			}
			dump.WriteByte('\n')
		}
	}
	w.Flush()
	must(f.Close())
	log.Printf("round trip: %d failures; Elf values stored unerased after the check: %d; ALP_rd chunks: %d", failures, elfFallbacks, alpRD)

	if *timing > 0 {
		measureTime(chunks, reg, *timing, filepath.Join(*out, "timings"+*suffix+".csv"), nSamples)
	}
}

func measureTime(chunks []chunk, reg []codec.Codec, reps int, path string, nSamples int) {
	sel := []codec.Codec{
		codec.Selector{Label: "Selector(all)", Candidates: reg[:len(reg)-1]}, // every codec except XOR2c
		codec.Selector{Label: "Selector(XOR2+ALP)", Candidates: []codec.Codec{codec.XOR2{}, codec.ValueChunk{V: codec.ALP{}}}},
	}
	every := append(append([]codec.Codec{}, reg...), sel...)
	f, err := os.Create(path)
	must(err)
	w := csv.NewWriter(f)
	must(w.Write([]string{"codec", "rep", "encode_ns_per_sample", "decode_ns_per_sample", "bytes_total"}))
	enc := make([][]byte, len(chunks))
	tsBuf, vsBuf := make([]int64, 0, 512), make([]float64, 0, 512)
	runtime.GC()
	for _, cd := range every {
		for r := 0; r < reps; r++ {
			total := 0
			t0 := time.Now()
			for i, c := range chunks {
				enc[i] = cd.Encode(enc[i][:0], c.t, c.v)
			}
			de := time.Since(t0)
			for i := range chunks {
				total += len(enc[i])
			}
			t1 := time.Now()
			for i := range chunks {
				tsBuf, vsBuf, _ = cd.Decode(enc[i], tsBuf, vsBuf)
			}
			dd := time.Since(t1)
			must(w.Write([]string{cd.Name(), strconv.Itoa(r),
				fmt.Sprintf("%.2f", float64(de.Nanoseconds())/float64(nSamples)),
				fmt.Sprintf("%.2f", float64(dd.Nanoseconds())/float64(nSamples)),
				strconv.Itoa(total)}))
		}
		log.Printf("timed: %s", cd.Name())
	}
	w.Flush()
	must(f.Close())
}
