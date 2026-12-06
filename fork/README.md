# ALP selector for Prometheus v3.16.0

`alp-selector-v3.16.0.patch` adds the per-chunk XOR2/ALP selector to Prometheus v3.16.0 (commit `e2e28adeee2c5883d000fc82aca6008cfbf7e96d`). It is the code behind Section 5 of the paper. The binary built from this exact source measured the second timing run of one block and the PromQL latency. The first run over the three production blocks used an earlier version of the same code whose ALP decoder was slower; the encoder is the same, so the rewritten blocks have the same bytes, which the second run confirmed for the block it repeated.

## Apply

```bash
git clone https://github.com/prometheus/prometheus.git
cd prometheus
git checkout e2e28adeee2c5883d000fc82aca6008cfbf7e96d
git apply ../alp-selector-v3.16.0.patch
go test ./tsdb/chunkenc -run ALP
go test ./tsdb -run TestALPSelectorCompaction
```

## What it changes

- `tsdb/chunkenc/alp.go`, `alp_codec.go` and `alp_test.go`: the immutable `EncALP` chunk (encoding value 7), `ReencodeALP` and its round-trip check, and the iterator. The value code is a port of the ALP authors' implementation, with the compact header described in the paper.
- `tsdb/chunkenc/chunk.go`: the `EncALP` encoding in the chunk pool.
- `tsdb/compact.go` and `tsdb/db.go`: the selector in level-1 compactions, the `EnableALPSelector` option and the `prometheus_tsdb_alp_selector_*` metrics.
- `cmd/prometheus/main.go`: the `--enable-feature=alp-selector` flag. `cmd/promtool/tsdb.go`: counts `EncALP` as a float chunk.
- `cmd/alprewrite`: rewrites a closed block as XOR, XOR2, XOR2 with the selector and XOR with the selector, and checks every sample against the original.
- `cmd/alpreplay` and `cmd/rwreplay`: replay a sample into local TSDBs or over remote write.
- `tsdb/alp_selector_test.go`: the compaction test.

Blocks with ALP chunks cannot be read by an official Prometheus. Use this code only on test servers.

## License

The patch modifies Prometheus, which is under the Apache 2.0 license (copyright The Prometheus Authors). The ALP code in `alp_codec.go` is ported from https://github.com/cwida/ALP, under the MIT license; the file header keeps that notice.
