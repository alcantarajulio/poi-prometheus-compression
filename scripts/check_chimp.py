"""A second implementation of the Chimp and Chimp128 bit counts, independent of
the Go port and written from reading Chimp.java and ChimpN.java. It compares
its counts with the vbits_Chimp and vbits_Chimp128 columns of chunks.csv.

Usage (from go/):
  go run ./cmd/evaluate -out /tmp/check -values /tmp/check/values.txt
  python3 -I ../scripts/check_chimp.py /tmp/check/values.txt /tmp/check/chunks.csv
"""
import csv, sys

LEAD_ROUND = [0]*8 + [8]*4 + [12]*4 + [16, 16, 18, 18, 20, 20, 22, 22] + [24]*40
M64 = (1 << 64) - 1


def nlz(x):
    return 64 - x.bit_length()


def ntz(x):
    return (x & -x).bit_length() - 1 if x else 64


def chimp(vals):
    size, stored, slz = 64, vals[0], 1 << 31
    for v in vals[1:]:
        x = stored ^ v
        if x == 0:
            size += 2
            slz = 65
        else:
            lz, tz = LEAD_ROUND[nlz(x)], ntz(x)
            if tz > 6:
                size += 11 + 64 - lz - tz
                slz = 65
            elif lz == slz:
                size += 2 + 64 - lz
            else:
                slz = lz
                size += 5 + 64 - lz
        stored = v
    return size


def chimp128(vals, prev=128):
    log2 = prev.bit_length() - 1
    thr = 6 + log2
    setlsb = (1 << (thr + 1)) - 1
    indices = [0] * (1 << (thr + 1))
    stored = [0] * prev
    fz, fo = log2 + 2, log2 + 11
    size, index, current, slz = 64, 0, 0, 1 << 31
    stored[0] = vals[0]
    indices[(vals[0] & 0xFFFFFFFF) & setlsb] = 0
    for v in vals[1:]:
        key = (v & 0xFFFFFFFF) & setlsb
        tz = 0
        ci = indices[key]
        if index - ci < prev:
            tmp = v ^ stored[ci % prev]
            tz = ntz(tmp)
            if tz > thr:
                x = tmp
            else:
                x = stored[index % prev] ^ v
        else:
            x = stored[index % prev] ^ v
        if x == 0:
            size += fz
            slz = 65
        else:
            lz = LEAD_ROUND[nlz(x)]
            if tz > thr:
                size += 64 - lz - tz + fo
                slz = 65
            elif lz == slz:
                size += 2 + 64 - lz
            else:
                slz = lz
                size += 5 + 64 - lz
        current = (current + 1) % prev
        stored[current] = v
        index += 1
        indices[key] = index
    return size


def main(values, chunks):
    rows = list(csv.DictReader(open(chunks)))
    diff = {"Chimp": 0, "Chimp128": 0}
    examples = []
    with open(values) as f:
        for i, (line, r) in enumerate(zip(f, rows)):
            vals = [int(h, 16) for h in line.split()]
            for name, fn in (("Chimp", chimp), ("Chimp128", chimp128)):
                a, b = fn(vals), int(r["vbits_" + name])
                if a != b:
                    diff[name] += 1
                    if len(examples) < 5:
                        examples.append((i, name, a, b, r["metric"]))
    print(len(rows), "chunks; differences:", diff, examples)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
