# Third-party code

The original code in this repository is under the Apache 2.0 license (`LICENSE`). Part of the code comes from other projects, listed below with their licenses and the changes.

## Prometheus

The folders `go/prom245/`, `go/prom316/` and `go/prom316c/` and the file `go/internal/stub/value/value.go` are copies of Prometheus files (packages `tsdb/chunkenc` and `model/value`, tags v2.45.0 and v3.16.0). Prometheus is under the Apache 2.0 license, copyright The Prometheus Authors. The folder `go/_upstream/` keeps the original files with no change.

The copied files have these changes:

- The imports of `model/histogram` and `model/value` point to the stubs in `go/internal/stub/`.
- Each `chunk.go` is an excerpt of the original, with only the types and the interfaces.
- `stub_consts.go` copies one constant from `histogram.go`, and `prom245/fromdata.go` reproduces one function from `chunk.go`.
- `prom316c/xor2.go` changes two conditions of `xor2Appender.Append`, marked with the comment "variant".

The files `xor.go` and `bstream.go` contain code from go-tsz, by Damian Gryski, and keep the BSD license notice that came with Prometheus.

## Chimp and Chimp128

`go/codec/chimp.go` and `scripts/check_chimp.py` are ports of `Chimp.java` and `ChimpN.java` from the Chimp authors' repository (https://github.com/panagiotisl/chimp). That repository is under the Apache 2.0 license. The header of `chimp.go` describes the adaptation to the Prometheus chunk.

## Prometheus fork patch

`fork/alp-selector-v3.16.0.patch` modifies Prometheus v3.16.0, which is under the Apache 2.0 license, copyright The Prometheus Authors. Its ALP code in `tsdb/chunkenc/alp_codec.go` is ported from the ALP authors' repository and keeps their MIT license notice in the file header. `fork/README.md` lists the changed files.

## ALP

`go/codec/alp.go` is a port of the `include/alp/*.hpp` files from the ALP authors' repository (https://github.com/cwida/ALP). The header of `alp.go` describes the adaptations. The original repository is under the MIT license, reproduced below.

```
MIT License

Copyright (c) 2023 CWI, Azim Afroozeh,  Leonardo Xavier Kuffo Rivero

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Elf

The paper also measures Elf with a Go port of Java classes from the Elf authors' repository (https://github.com/Spatio-Temporal-Lab/elf). On 2026-11-28 that repository declared no license, so the port is not in this repository. `go/codec/elf_stub.go` takes its place, and the published CSVs keep the Elf columns from the original run.
