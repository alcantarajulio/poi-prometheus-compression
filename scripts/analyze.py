"""Analysis of the Go evaluator results: tables, figures and numbers for the paper.

Usage: ../.venv/bin/python analyze.py [--results ../data/results] [--sample ../data/sample]
Reads chunks.csv, timings.csv and, when they exist, chunks-cad-orig.csv,
chunks-cad-aligned.csv, chunks-c240.csv and head316.csv. From the raw sample it
reads only the TSDB metrics, the window and the timestamps for the
delta-of-delta distribution; it saves these aggregates in sample-aggregates.json
and, without the sample (public repository), it reads that file instead. Writes:
  ../data/results/summary.json     every number quoted in the paper
  ../paper/numbers.tex             one LaTeX macro per number
  ../paper/tables/*.tex            LaTeX tables (booktabs)
  ../paper/figures/*.pdf           figures

The paper is written in Portuguese, so the macro names, the table headers and
the figure labels stay in Portuguese.
"""
import argparse, collections, csv, datetime, glob, json, math, os, random, re, statistics, sys, time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker

HERE = os.path.dirname(os.path.abspath(__file__))
CODECS = ["XOR", "XOR2", "Chimp", "Chimp128", "Elf", "ALP"]
# Codecs present in chunks.csv. A build without the Elf port leaves Elf out;
# its columns then read as NaN and the selector policies skip it.
AVAILABLE = list(CODECS)
PREFIX_BITS = 3
CADVISOR = "lsd-cadvisor-exporter"
NAN = float("nan")

# Reference palette from the visualization skill (light mode).
BLUE, ORANGE, GRAY, INK, INK2 = "#2a78d6", "#eb6834", "#9a9893", "#0b0b0b", "#52514e"

plt.rcParams.update({
    "font.family": "serif", "font.size": 9, "axes.edgecolor": GRAY, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": "#e6e5e1", "grid.linewidth": 0.6, "axes.axisbelow": True,
    "pdf.fonttype": 42,
})


def num(x, places=2):
    """Formats a number in the Brazilian style (decimal comma), as the paper needs."""
    s = f"{x:,.{places}f}"
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    # A typographic minus sign, not a hyphen.
    return "$-$" + s[1:] if s.startswith("-") else s


def pct(x, places=1):
    if places == 0 and 0 < x < 0.005:
        return "$<$1\\%"
    return num(100 * x, places) + "\\%"


def comma_ticks(axis):
    """Axis ticks with a decimal comma."""
    axis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}".replace(".", ",")))


def read_chunks(path):
    rows = []
    with open(path) as f:
        reader = csv.DictReader(f)
        for r in reader:
            for k in ("n", "ts_bits_dod", "ts_bits_dod7", "ts_bits_ideal", "max_decimals", "series", "group_size"):
                r[k] = int(r[k])
            for c in CODECS:
                r["b_" + c] = int(r["bytes_" + c]) if "bytes_" + c in r else NAN
            r["b_XOR2c"] = int(r.get("bytes_XOR2c") or r["bytes_XOR2"])
            for c in ("Gorilla", "Chimp", "Chimp128", "Elf", "ALP"):
                r["vb_" + c] = int(r["vbits_" + c]) if "vbits_" + c in r else NAN
            r["constant"] = r["constant"] == "true"
            r["integer"] = r["integer"] == "true"
            r["alp_rd"] = r["alp_rd"] == "true"
            r["class"] = "constant" if r["constant"] else ("integer" if r["integer"] else "fractional")
            t = r["type"]
            r["type2"] = "counter" if t == "counter" else ("gauge" if t == "gauge" else
                         ("histogram/summary" if t.startswith(("histogram", "summary")) else "other"))
            rows.append(r)
    return rows


def bps(rows, key):
    """Bytes per sample."""
    n = sum(r["n"] for r in rows)
    return sum(r[key] for r in rows) / n if n else NAN


def geomean_gain(rows, key, base):
    """1 - geometric mean of (size/base) per chunk, as in PR #19962."""
    ls = [math.log(r[key] / r[base]) for r in rows if r[base] > 0 and r[key] > 0]
    return 1 - math.exp(sum(ls) / len(ls)) if ls else NAN


def percentiles(vals, ps=(5, 50, 95)):
    v = sorted(vals)
    if not v:
        return [NAN] * len(ps)
    return [v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))] for p in ps]


def cad_deltas(rows, orig, aligned):
    """Bytes the simulated honor_timestamps: false saves in each cAdvisor series,
    keyed by the series id of chunks.csv. The simulation files number the
    cAdvisor series from zero, in the order in which they appear in chunks.csv."""
    ids = list(dict.fromkeys(r["series"] for r in rows if r["job"] == CADVISOR))
    sim = list(dict.fromkeys(r["series"] for r in orig))
    if len(ids) != len(sim):
        sys.exit("cAdvisor series differ between chunks.csv and chunks-cad-orig.csv")
    idmap = dict(zip(sim, ids))
    # The original simulation must hold the same bytes as chunks.csv, series by series.
    a, b = collections.Counter(), collections.Counter()
    for r in rows:
        if r["job"] == CADVISOR:
            a[r["series"]] += r["b_XOR2"]
    for r in orig:
        b[idmap[r["series"]]] += r["b_XOR2"]
    if a != b:
        sys.exit("chunks-cad-orig.csv does not match the cAdvisor series of chunks.csv")
    out = collections.defaultdict(collections.Counter)
    for sign, rr in ((1, orig), (-1, aligned)):
        for r in rr:
            d = out[idmap[r["series"]]]
            d["cad_XOR"] += sign * r["b_XOR"]
            d["cad_XOR2"] += sign * r["b_XOR2"]
    return out


def bootstrap(rows, cad=None, reps=1000, seed=17):
    """Resamples series with replacement and returns the 2.5 and 97.5 percentiles of each measure.
    cad, from cad_deltas, adds the total gain of honor_timestamps: false on cAdvisor."""
    by_series = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        d = by_series[r["series"]]
        d["n"] += r["n"]
        for c in CODECS:
            d[c] += r["b_" + c]
        d["XA"] += r["sel_XOR2_ALP"] / 8
        d["all"] += r["sel_oracle"] / 8
    for s, d in (cad or {}).items():
        by_series[s].update(d)  # every cAdvisor series is already in by_series
    series = list(by_series.values())
    keys = ["n"] + CODECS + ["XA", "all"] + (["cad_XOR", "cad_XOR2"] if cad else [])
    matrix = [[d[k] for k in keys] for d in series]
    rnd = random.Random(seed)
    measures = collections.defaultdict(list)
    for _ in range(reps):
        tot = [0.0] * len(keys)
        for _ in range(len(matrix)):
            line = matrix[rnd.randrange(len(matrix))]
            for i, x in enumerate(line):
                tot[i] += x
        t = dict(zip(keys, tot))
        measures["bps_xor"].append(t["XOR"] / t["n"])
        measures["xor2_vs_xor"].append(1 - t["XOR2"] / t["XOR"])
        measures["alp_vs_xor2"].append(1 - t["ALP"] / t["XOR2"])
        measures["xa_vs_xor2"].append(1 - t["XA"] / t["XOR2"])
        measures["all_vs_xor2"].append(1 - t["all"] / t["XOR2"])
        if cad:
            measures["cad_gain_xor"].append(t["cad_XOR"] / t["XOR"])
            measures["cad_gain_xor2"].append(t["cad_XOR2"] / t["XOR2"])
    out = {}
    for k, v in measures.items():
        v.sort()
        out[k] = (v[int(0.025 * reps)], v[int(0.975 * reps) - 1])
    return out


def policies(rows):
    """Adds to each chunk the size in bits of each selector policy."""
    for r in rows:
        bits = {c: 8 * r["b_" + c] for c in AVAILABLE}
        r["sel_XOR2"] = bits["XOR2"]
        r["sel_oracle"] = min(bits.values()) + PREFIX_BITS
        r["sel_XOR2_ALP"] = min(bits["XOR2"], bits["ALP"]) + PREFIX_BITS
        # Control: XOR2 or XOR, without ALP. The ALP chunk keeps the XOR
        # timestamp scheme, so part of its gain over XOR2 is in the timestamps.
        r["sel_XOR2_XOR"] = min(bits["XOR2"], bits["XOR"]) + PREFIX_BITS
        r["sel_const_ALP"] = (bits["ALP"] if r["constant"] else bits["XOR2"]) + PREFIX_BITS
        r["best"] = min(AVAILABLE, key=lambda c: (bits[c], AVAILABLE.index(c)))
    # Profile rule: for each (type, value class), the codec with the smallest sum
    # on the training series, evaluated on the test series (2-fold cross-validation).
    series = sorted({r["series"] for r in rows})
    rnd = random.Random(17)
    rnd.shuffle(series)
    half = set(series[: len(series) // 2])
    rules = {}
    for part in (0, 1):
        train = [r for r in rows if (r["series"] in half) == (part == 0)]
        total = collections.defaultdict(lambda: collections.Counter())
        for r in train:
            for c in AVAILABLE:
                total[(r["type2"], r["class"])][c] += r["b_" + c]
        rule = {k: min(AVAILABLE, key=lambda c: (v[c], AVAILABLE.index(c))) for k, v in total.items()}
        rules[part] = rule
        for r in rows:
            if (r["series"] in half) != (part == 0):  # test
                c = rule.get((r["type2"], r["class"]), "XOR2")
                r["sel_rule"] = 8 * r["b_" + c] + PREFIX_BITS
                r["rule_choice"] = c
    return {str(k): {f"{a}|{b}": c for (a, b), c in v.items()} for k, v in rules.items()}


def rule_gain_by_seed(rows, seeds):
    """Gain over XOR2 of the profile rule (2-fold cross-validation) for each
    seed of the split of the series."""
    agg = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for r in rows:
        a = agg[r["series"]][(r["type2"], r["class"])]
        a["chunks"] += 1
        for c in AVAILABLE:
            a[c] += r["b_" + c]
    names = sorted(agg)
    base = sum(8 * r["b_XOR2"] for r in rows)
    out = {}
    for seed in seeds:
        ss = list(names)
        random.Random(seed).shuffle(ss)
        half = set(ss[: len(ss) // 2])
        bits = 0
        for part in (0, 1):
            total = collections.defaultdict(collections.Counter)
            for se in names:
                if (se in half) == (part == 0):
                    for k, a in agg[se].items():
                        total[k].update(a)
            rule = {k: min(AVAILABLE, key=lambda c: (v[c], AVAILABLE.index(c))) for k, v in total.items()}
            for se in names:
                if (se in half) != (part == 0):
                    for k, a in agg[se].items():
                        c = rule.get(k, "XOR2")
                        bits += 8 * a[c] + PREFIX_BITS * a["chunks"]
        out[seed] = 1 - bits / base
    return out


def table(path, header, lines, align=None):
    align = align or "l" + "r" * (len(header) - 1)
    with open(path, "w") as f:
        f.write("\\begin{tabular}{%s}\n\\toprule\n" % align)
        f.write(" & ".join(header) + " \\\\\n\\midrule\n")
        for l in lines:
            if l == "---":
                f.write("\\midrule\n")
            else:
                f.write(" & ".join(l) + " \\\\\n")
        f.write("\\bottomrule\n\\end{tabular}\n")


# ---------- Production blocks rewritten by the fork ----------
# Reports of cmd/alprewrite (in the Prometheus fork) for whole blocks copied from
# the production server. The reports and the per-metric CSVs stay local
# (data/prod-blocks/ is not published). With them, the script saves the
# aggregates in prod-blocks.json in results/; without them, it reads that file.
# "*-vm.txt" is the first run of the three blocks; "*-vm-v2.txt" repeats the
# timing of one block after the fix of the ALP decoder.
RE_BLOCK = re.compile(r"^block (\S+) \((\S+) to (\S+), level (\d+)\)")
RE_SAME = re.compile(r"same (\d+) series and (\d+) samples")
RE_SIZE = re.compile(r"^(\S+)\s+chunk bytes (\d+) .*?chunk files (\d+) B; index (\d+) B; block (\d+) B;"
                     r"(.*?)chunks over 1005 B: (\d+)")
RE_ENC = re.compile(r"(XOR2|XOR|ALP) (\d+) chunks (\d+) B")
RE_SEL = re.compile(r"^(\S+) selector: input (\d+) B, output (\d+) B .*?, ([\d.]+) s \((\d+) ns/sample\)")
RE_ALP_ONLY = re.compile(r"^alp-only .*?chunk bytes (\d+),")
RE_ORIG_HEADER = re.compile(r"^selector with the original ALP header .*?chunk bytes (\d+), .*?; (\d+) chunks")
RE_TIME = re.compile(r"^\s+(rewrite xor2-alp|rewrite xor2|selector inside the xor2-alp rewrite|"
                     r"read all samples of \S+)\s+([\d.]+) s \[([\d.]+), ([\d.]+)\](?:, ([\d.]+) ns/sample)?")
TIME_KEYS = {"rewrite xor2": "rewrite_xor2", "rewrite xor2-alp": "rewrite_xor2_alp",
             "selector inside the xor2-alp rewrite": "selector"}
PREFIX_COLUMNS = ("chunks", "control_bytes", "xor2_bytes", "xor2-alp_bytes", "xor2-alp_alp_chunks")
TOP_PREFIXES = 12


def parse_alprewrite(path):
    """Reads one alprewrite report into a dict of sizes, selector times and timing."""
    b = {"sizes": {}, "selector": {}, "timing": {}}
    with open(path) as f:
        for line in f:
            if m := RE_BLOCK.match(line):
                b.update(id=m[1], start=m[2], end=m[3], level=int(m[4]))
            elif m := RE_SAME.search(line):
                b["series"], b["samples"] = int(m[1]), int(m[2])
            elif m := RE_SIZE.match(line):
                enc = {e: {"chunks": int(c), "bytes": int(n)} for e, c, n in RE_ENC.findall(m[6])}
                b["sizes"][m[1]] = {"chunk_bytes": int(m[2]), "chunk_files": int(m[3]), "index": int(m[4]),
                                    "block": int(m[5]), "encodings": enc, "chunks_over_1005": int(m[7])}
            elif m := RE_SEL.match(line):
                b["selector"][m[1]] = {"seconds": float(m[4]), "ns_per_sample": int(m[5])}
            elif m := RE_ALP_ONLY.match(line):
                b["alp_only_bytes"] = int(m[1])
            elif m := RE_ORIG_HEADER.match(line):
                b["orig_header_bytes"], b["orig_header_alp_chunks"] = int(m[1]), int(m[2])
            elif m := RE_TIME.match(line):
                key = TIME_KEYS.get(m[1]) or m[1].replace("read all samples of ", "read_").replace("-", "_")
                t = {"median": float(m[2]), "min": float(m[3]), "max": float(m[4])}
                if m[5]:
                    t["ns_per_sample"] = float(m[5])
                b["timing"][key] = t
    b["chunks"] = sum(e["chunks"] for e in b["sizes"]["original"]["encodings"].values())
    return b


def nearest_rank(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]


def parse_promql(path):
    """Summary of the PromQL latency run (promql_latency.py on the VM): equal
    answers across the variants, and the server-side time of each (query,
    window) pair as the median of its passes, warm and cold."""
    with open(path) as f:
        rows = list(csv.DictReader(f))
    variants = ["control", "xor2", "xor2-alp"]
    hashes = collections.defaultdict(dict)
    for r in rows:
        if r["hash"]:
            hashes[(r["phase"], r["round"], r["query"], r["window"])][r["variant"]] = r["hash"]
    sets = [h for h in hashes.values() if len(h) == 3]
    out = {"queries": len({r["query"] for r in rows}), "windows": len({r["window"] for r in rows}),
           "runs": len(rows), "errors": sum(r["status"] != "ok" for r in rows),
           "answer_sets": len(sets), "different_answers": sum(len(set(h.values())) != 1 for h in sets)}
    for phase in ("warm", "cold"):
        per = collections.defaultdict(lambda: collections.defaultdict(list))
        samples, series = collections.defaultdict(list), collections.defaultdict(list)
        for r in rows:
            if r["phase"] == phase and r["status"] == "ok":
                per[(r["query"], r["window"])][r["variant"]].append(float(r["exec_s"]))
                if r["variant"] == "xor2":
                    samples[(r["query"], r["window"])].append(int(r["samples"]))
                    series[(r["query"], r["window"])].append(int(r["series"]))
        med = {k: {v: statistics.median(d[v]) for v in variants} for k, d in per.items()
               if all(d[v] for v in variants)}

        def ratios(keys):
            sel = [med[k]["xor2-alp"] / med[k]["xor2"] for k in keys]
            # Control: XOR2 against XOR, two variants with the same full-read
            # cost, so its spread is the noise of the measurement.
            ctl = [med[k]["xor2"] / med[k]["control"] for k in keys]
            return {"ratio_p50": nearest_rank(sel, .5), "ratio_p95": nearest_rank(sel, .95),
                    "ratio_sum": sum(med[k]["xor2-alp"] for k in keys) / sum(med[k]["xor2"] for k in keys),
                    "control_ratio_p50": nearest_rank(ctl, .5), "control_ratio_p95": nearest_rank(ctl, .95),
                    "control_ratio_sum": sum(med[k]["xor2"] for k in keys) / sum(med[k]["control"] for k in keys)}
        # The quarter of the pairs that read the most samples.
        by_samples = sorted(med, key=lambda k: statistics.median(samples[k]))
        heavy = by_samples[len(by_samples) * 3 // 4:]
        out[phase] = {"pairs": len(med),
                      "empty_pairs": sum(statistics.median(series[k]) == 0 for k in med),
                      **{v: {"p50_ms": 1000 * nearest_rank([m[v] for m in med.values()], .5),
                             "p95_ms": 1000 * nearest_rank([m[v] for m in med.values()], .95)} for v in variants},
                      **ratios(list(med)),
                      "heavy": {"pairs": len(heavy), "min_samples": statistics.median(samples[heavy[0]]),
                                **ratios(heavy)}}
    return out


def parse_readprof(path):
    """ns per sample of the first readprof run of each mode (the later runs
    write CPU profiles)."""
    modes = {}
    for line in open(path):
        m = re.search(r"/(xor2|xor2-alp)/\S+ perenc=(\w+) alpcopy=(\w+): .*?, ([\d.]+) ns/sample", line)
        if m:
            key = m[1] if m[1] == "xor2" else {("false", "false"): "single", ("true", "false"): "per_encoding",
                                                ("false", "true"): "prototype"}[(m[2], m[3])]
            if key in modes:
                # The second run of a mode, with the CPU profile on.
                key += "_rerun"
            modes.setdefault(key, float(m[4]))
    return modes


def prod_blocks(blocks_dir, results_dir):
    path = os.path.join(results_dir, "prod-blocks.json")
    reports = sorted(glob.glob(os.path.join(blocks_dir, "*-vm.txt")))
    if not reports:
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)
    blocks = sorted((parse_alprewrite(p) for p in reports), key=lambda b: b["start"], reverse=True)
    P = {"blocks": blocks}
    timed = [b for b in blocks if b["timing"]]
    if timed:
        P["timing_before_fix"] = {"block": timed[0]["id"], **timed[0]["timing"]}
    for p in sorted(glob.glob(os.path.join(blocks_dir, "*-vm-v2.txt"))):
        v2 = parse_alprewrite(p)
        v1 = next(b for b in blocks if b["id"] == v2["id"])
        # The fix changes only the decoder: the rewrites must keep the same bytes.
        if v2["sizes"] != v1["sizes"]:
            raise SystemExit(f"{p}: sizes differ from the first run")
        if v2["timing"]:
            P["timing_after_fix"] = {"block": v2["id"], **v2["timing"]}
    # Bytes by the first word of the metric name (the exporter's namespace, by
    # Prometheus naming convention), summed over the blocks. Only the largest
    # prefixes are kept; the rest is summed as "other".
    agg = collections.defaultdict(collections.Counter)
    for p in sorted(glob.glob(os.path.join(blocks_dir, "*-vm-per-metric.csv"))):
        with open(p) as f:
            for r in csv.DictReader(f):
                a = agg[r["metric"].split("_")[0]]
                for k in PREFIX_COLUMNS:
                    a[k] += int(r[k])
    order = sorted(agg, key=lambda k: -agg[k]["xor2_bytes"])
    P["prefixes"] = {k: dict(agg[k]) for k in order[:TOP_PREFIXES]}
    P["prefixes"]["other"] = dict(sum((agg[k] for k in order[TOP_PREFIXES:]), collections.Counter()))
    pq = os.path.join(blocks_dir, "promql-results.csv")
    if os.path.exists(pq):
        P["promql"] = parse_promql(pq)
        if P["promql"]["different_answers"]:
            raise SystemExit(f"{pq}: the variants gave different answers")
    rp = os.path.join(blocks_dir, "readprof-v4.txt")
    if os.path.exists(rp):
        P["readprof"] = parse_readprof(rp)
    # The same alprewrite on the same blocks, run on the Mac before the VM.
    mac = {}
    for p in sorted(glob.glob(os.path.join(blocks_dir, "*-mac.txt"))):
        bid = sel = None
        for line in open(p):
            if m := RE_BLOCK.match(line):
                bid = m[1]
            elif (m := RE_SEL.match(line)) and m[1] == "xor2-alp":
                sel = int(m[5])
        mac[bid] = sel
    if mac:
        P["mac_selector_ns"] = mac
    with open(path, "w") as f:
        json.dump(P, f, indent=1)
    return P


def block_figures(b):
    """Reductions of one production block, all as fractions."""
    s = b["sizes"]
    red = lambda new, old: 1 - new / old
    alp = s["xor2-alp"]["encodings"].get("ALP", {"chunks": 0})["chunks"]
    return {"xor2_vs_xor": red(s["xor2"]["chunk_bytes"], s["control"]["chunk_bytes"]),
            "sel_vs_xor2": red(s["xor2-alp"]["chunk_bytes"], s["xor2"]["chunk_bytes"]),
            "sel_vs_xor": red(s["xor2-alp"]["chunk_bytes"], s["control"]["chunk_bytes"]),
            "sel_vs_xor_files": red(s["xor2-alp"]["chunk_files"], s["control"]["chunk_files"]),
            "sel_vs_xor_block": red(s["xor2-alp"]["block"], s["control"]["block"]),
            "sel_xor_vs_xor": red(s["xor-alp"]["chunk_bytes"], s["control"]["chunk_bytes"]),
            "alp_frac": alp / b["chunks"],
            "alp_only_vs_xor2": red(b["alp_only_bytes"], s["xor2"]["chunk_bytes"]),
            "orig_header_vs_xor2": red(b["orig_header_bytes"], s["xor2"]["chunk_bytes"]),
            "orig_header_alp_frac": b["orig_header_alp_chunks"] / b["chunks"],
            "over_1005_frac": s["xor2"]["chunks_over_1005"] / b["chunks"],
            "index_frac": s["control"]["index"] / s["control"]["block"],
            # Each chunk in a segment file also has its length, encoding byte and CRC32.
            "framing_per_chunk": (s["control"]["chunk_files"] - s["control"]["chunk_bytes"]) / b["chunks"],
            "bytes_per_chunk": s["control"]["chunk_bytes"] / b["chunks"],
            "bps_xor": s["original"]["chunk_bytes"] / b["samples"]}


def block_dates(b):
    """'26 a 28/11' from the block's start and end."""
    st, en = (datetime.datetime.fromisoformat(b[k].replace("Z", "+00:00")) for k in ("start", "end"))
    en -= datetime.timedelta(milliseconds=1)  # the block end is exclusive
    return f"{st.day} a {en.day}/{en.month}"


def prod_numbers(R, m):
    """Macros of the section on the selector inside Prometheus."""
    P = R["prod_blocks"]
    F = [block_figures(b) for b in P["blocks"]]

    def rng(key, fmt=pct):
        lo, hi = fmt(min(f[key] for f in F)), fmt(max(f[key] for f in F))
        return lo if lo == hi else lo + " a " + hi

    m["BlN"] = num(len(F), 0)
    series, samples = [b["series"] for b in P["blocks"]], [b["samples"] for b in P["blocks"]]
    m["BlSeries"] = num(min(series) / 1e3, 0) + " mil a " + num(max(series) / 1e3, 0) + " mil"
    m["BlAmostras"] = num(min(samples) / 1e9, 2) + " a " + num(max(samples) / 1e9, 2)
    m["BlBpaXor"] = rng("bps_xor", lambda x: num(x, 2))
    m["BlXorDois"] = rng("xor2_vs_xor")
    m["BlSel"] = rng("sel_vs_xor2")
    m["BlSelXor"] = rng("sel_vs_xor")
    m["BlSelArquivos"] = rng("sel_vs_xor_files")
    m["BlSelBloco"] = rng("sel_vs_xor_block")
    m["BlSelSobreXor"] = rng("sel_xor_vs_xor")
    m["BlAlpChunks"] = rng("alp_frac", lambda x: pct(x, 0))
    m["BlAlpSo"] = rng("alp_only_vs_xor2")
    m["BlCabOrig"] = rng("orig_header_vs_xor2")
    m["BlCabOrigChunks"] = rng("orig_header_alp_frac", lambda x: pct(x, 0))
    m["BlAcima"] = pct(max(f["over_1005_frac"] for f in F), 2)
    m["BlIndex"] = pct(max(f["index_frac"] for f in F), 0)
    m["BlEnquadramento"] = rng("framing_per_chunk", lambda x: num(x, 1))
    m["BlBytesChunk"] = rng("bytes_per_chunk", lambda x: num(x, 1))
    # The prediction from the 4-hour sample, against its 95% bootstrap interval.
    ci = R["ci"]
    m["BlXorDoisFora"] = num(sum(not ci["xor2_vs_xor"][0] <= f["xor2_vs_xor"] <= ci["xor2_vs_xor"][1] for f in F), 0)
    m["BlSelDentro"] = num(sum(ci["xa_vs_xor2"][0] <= f["sel_vs_xor2"] <= ci["xa_vs_xor2"][1] for f in F), 0)

    # Bytes by name prefix.
    pf = P["prefixes"]
    x2 = sum(v["xor2_bytes"] for v in pf.values())
    saved = sum(v["xor2_bytes"] - v["xor2-alp_bytes"] for v in pf.values())
    for k in ("node", "container", "haproxy", "libvirt"):
        if k in pf:
            v, nm = pf[k], "Pf" + k.capitalize()
            m[nm + "Bytes"] = pct(v["xor2_bytes"] / x2, 0)
            m[nm + "Sel"] = pct(1 - v["xor2-alp_bytes"] / v["xor2_bytes"], 0)
            m[nm + "Economia"] = pct((v["xor2_bytes"] - v["xor2-alp_bytes"]) / saved, 0)
            # The ALP chunk keeps the XOR timestamp scheme, so against XOR only
            # the values change; against XOR2 the timestamps change too.
            m[nm + "SelXor"] = pct(1 - v["xor2-alp_bytes"] / v["control_bytes"], 1)
            m[nm + "XorDoisMais"] = pct(v["xor2_bytes"] / v["control_bytes"] - 1, 1)

    # Timing of one block, before and after the fix of the ALP decoder. Without
    # the second run the macros read "??", so the paper still compiles.
    for tag, key in (("Tb", "timing_before_fix"), ("Ta", "timing_after_fix")):
        t = P.get(key)
        if not t:
            for nm in ("RwXorDois", "RwSel", "SelS", "SelNs", "SelFrac", "SelCompacta", "SelNucleo", "SelMilhao", "LeXor", "LeXorDois",
                       "LeSel", "LeSelMais", "LeSelMaisMs"):
                m[tag + nm] = "??"
            continue
        b = next(b for b in P["blocks"] if b["id"] == t["block"])
        st, en = (datetime.datetime.fromisoformat(b[k].replace("Z", "+00:00")) for k in ("start", "end"))
        per_2h = b["samples"] * 7200 / (en - st).total_seconds()
        sel_ns = t["selector"]["median"] * 1e9 / b["samples"]
        m[tag + "RwXorDois"] = num(t["rewrite_xor2"]["median"], 1)
        m[tag + "RwSel"] = num(t["rewrite_xor2_alp"]["median"], 0)
        m[tag + "SelS"] = num(t["selector"]["median"], 0)
        m[tag + "SelNs"] = num(sel_ns, 0)
        m[tag + "SelFrac"] = pct(t["selector"]["median"] / t["rewrite_xor2_alp"]["median"], 0)
        m[tag + "SelCompacta"] = num(sel_ns * per_2h / 1e9, 0)
        m[tag + "SelNucleo"] = pct(sel_ns * per_2h / 1e9 / 7200, 1)
        # CPU hours of this machine per 2-hour block at one million samples per second.
        m[tag + "SelMilhao"] = num(sel_ns * 1e6 * 7200 / 1e9 / 3600, 1)
        m[tag + "LeXor"] = num(t["read_control"]["ns_per_sample"], 1)
        m[tag + "LeXorDois"] = num(t["read_xor2"]["ns_per_sample"], 1)
        m[tag + "LeSel"] = num(t["read_xor2_alp"]["ns_per_sample"], 1)
        m[tag + "LeSelMais"] = pct(t["read_xor2_alp"]["ns_per_sample"] / t["read_xor2"]["ns_per_sample"] - 1, 0)
        # Extra time to decode one million samples, in milliseconds.
        m[tag + "LeSelMaisMs"] = num(t["read_xor2_alp"]["ns_per_sample"] - t["read_xor2"]["ns_per_sample"], 0)

    # PromQL latency of the production rules on the three variants of one block.
    pq = P.get("promql")
    if pq:
        m["PqRegras"] = num(pq["queries"], 0)
        m["PqJanelas"] = num(pq["windows"], 0)
        m["PqConsultas"] = num(pq["runs"], 0)
        m["PqConjuntos"] = num(pq["answer_sets"], 0)
        for ph, nm in (("warm", "Quente"), ("cold", "Frio")):
            d = pq[ph]
            m["Pq" + nm + "Pares"] = num(d["pairs"], 0)
            # Change of the selector against XOR2, as a percentage without sign.
            m["Pq" + nm + "Med"] = pct(abs(d["ratio_p50"] - 1))
            m["Pq" + nm + "Pnf"] = pct(abs(d["ratio_p95"] - 1), 0)
            m["Pq" + nm + "Soma"] = pct(abs(d["ratio_sum"] - 1))
            m["Pq" + nm + "SelPnf"] = num(d["xor2-alp"]["p95_ms"], 0)
            m["Pq" + nm + "XorDoisPnf"] = num(d["xor2"]["p95_ms"], 0)
            # The same percentiles for the XOR2/XOR control.
            m["Pq" + nm + "CtlPnf"] = pct(abs(d["control_ratio_p95"] - 1), 0)
            m["Pq" + nm + "Vazios"] = num(d["empty_pairs"], 0)
        h = pq["warm"]["heavy"]
        m["PqPesadoPares"] = num(h["pairs"], 0)
        m["PqPesadoAmostras"] = num(h["min_samples"], 0)
        m["PqPesadoMed"] = pct(abs(h["ratio_p50"] - 1))
        m["PqPesadoPnf"] = pct(abs(h["ratio_p95"] - 1), 0)
        m["PqPesadoCtlPnf"] = pct(abs(h["control_ratio_p95"] - 1), 0)
        t = P.get("timing_after_fix")
        if t:
            # If decoding were as much slower in the queries as in the full read,
            # the ratio of the summed times would bound its share of the time.
            read = t["read_xor2_alp"]["ns_per_sample"] / t["read_xor2"]["ns_per_sample"] - 1
            m["PqParteDec"] = pct((pq["warm"]["ratio_sum"] - 1) / read, 0)
    rp = P.get("readprof")
    if rp and "xor2" in rp:
        for k, nm in (("single", "Unico"), ("per_encoding", "PorEnc"), ("prototype", "Prototipo")):
            if k in rp:
                m["Rp" + nm + "Mais"] = pct(rp[k] / rp["xor2"] - 1, 0)
        if "single_rerun" in rp and "xor2_rerun" in rp:
            m["RpUnicoRepMais"] = pct(rp["single_rerun"] / rp["xor2_rerun"] - 1, 0)
    mac = P.get("mac_selector_ns")
    if mac:
        m["BlMacSelNs"] = num(min(mac.values()), 0) + " a " + num(max(mac.values()), 0)
        vm = [b["selector"]["xor2-alp"]["ns_per_sample"] for b in P["blocks"]]
        m["BlVmSelNs"] = num(min(vm), 0) + " a " + num(max(vm), 0)

    # Versions with a decimal point for the English abstract.
    for k in ("BlSel", "BlSelXor", "TaLeSelMais", "AlpOrigSelXA", "PqQuenteMed", "PqQuentePnf"):
        if k in m:
            m["En" + k] = m[k].replace(",", ".").replace(" a ", " to ")


def prod_tables(P, tabdir):
    F = [block_figures(b) for b in P["blocks"]]
    head = [""] + [block_dates(b) for b in P["blocks"]]
    row = lambda name, vals: [name] + vals
    lines = [row("Séries (mil)", [num(b["series"] / 1e3, 0) for b in P["blocks"]]),
             row("Amostras (bilhões)", [num(b["samples"] / 1e9, 2) for b in P["blocks"]]),
             row("XOR, B/amostra", [num(f["bps_xor"], 3) for f in F]),
             "---",
             row("XOR2 vs. XOR", [pct(f["xor2_vs_xor"]) for f in F]),
             row("ALP em todo chunk vs. XOR2", [pct(f["alp_only_vs_xor2"]) for f in F]),
             row("Seletor, cabeçalho original, vs. XOR2", [pct(f["orig_header_vs_xor2"]) for f in F]),
             row("Seletor vs. XOR2", [pct(f["sel_vs_xor2"]) for f in F]),
             "---",
             row("Seletor vs. XOR", [pct(f["sel_vs_xor"]) for f in F]),
             row("Seletor vs. XOR, arquivos de chunk", [pct(f["sel_vs_xor_files"]) for f in F]),
             row("Seletor vs. XOR, bloco inteiro", [pct(f["sel_vs_xor_block"]) for f in F]),
             row("Seletor sobre o XOR vs. XOR", [pct(f["sel_xor_vs_xor"]) for f in F]),
             "---",
             row("Chunks em ALP, cabeçalho original", [pct(f["orig_header_alp_frac"]) for f in F]),
             row("Chunks em ALP, cabeçalho compacto", [pct(f["alp_frac"]) for f in F])]
    table(os.path.join(tabdir, "blocks.tex"), head, lines)

    pf = P["prefixes"]
    x2 = sum(v["xor2_bytes"] for v in pf.values())
    saved = sum(v["xor2_bytes"] - v["xor2-alp_bytes"] for v in pf.values())
    lines = []
    shown = [k for k in pf if k != "other"][:6]
    rest = collections.Counter()
    for k in pf:
        if k not in shown:
            rest.update(pf[k])
    for k, v in [(f"\\code{{{k}\\_}}", pf[k]) for k in shown] + [("outros", rest)]:
        lines.append([k, pct(v["xor2_bytes"] / x2), pct(1 - v["xor2_bytes"] / v["control_bytes"]),
                      pct(1 - v["xor2-alp_bytes"] / v["xor2_bytes"]), pct(1 - v["xor2-alp_bytes"] / v["control_bytes"]),
                      pct((v["xor2_bytes"] - v["xor2-alp_bytes"]) / saved), pct(v["xor2-alp_alp_chunks"] / v["chunks"])])
    table(os.path.join(tabdir, "prefixes.tex"),
          ["Prefixo", "Bytes XOR2", "XOR2 vs. XOR", "Sel. vs. XOR2", "Sel. vs. XOR", "Economia", "Em ALP"], lines)

    lines = []
    tb, ta = P.get("timing_before_fix", {}), P.get("timing_after_fix", {})

    def cell(t, key, field="median", places=1):
        if key not in t:
            return ""
        d = t[key]
        if field == "ns_per_sample":
            # The report gives the read times in seconds and only the median
            # in ns per sample; the minimum and maximum scale the same way.
            per = d["ns_per_sample"] / d["median"]
            return f"{num(d['median'] * per, 1)} ({num(d['min'] * per, 1)} a {num(d['max'] * per, 1)})"
        return f"{num(d['median'], places)} ({num(d['min'], places)} a {num(d['max'], places)})"

    for name, key, field, places in (("Reescrita XOR2 (s)", "rewrite_xor2", "median", 1),
                                     ("Reescrita com seletor (s)", "rewrite_xor2_alp", "median", 0),
                                     ("Seletor dentro da reescrita (s)", "selector", "median", 0),
                                     ("Leitura XOR (ns/amostra)", "read_control", "ns_per_sample", 1),
                                     ("Leitura XOR2 (ns/amostra)", "read_xor2", "ns_per_sample", 1),
                                     ("Leitura com seletor (ns/amostra)", "read_xor2_alp", "ns_per_sample", 1)):
        lines.append([name, cell(tb, key, field, places), cell(ta, key, field, places)])
    table(os.path.join(tabdir, "blocktiming.tex"), ["Medida", "Primeira versão", "Versão otimizada"], lines)

    pq = P.get("promql")
    if pq:
        lines = []
        for ph, name in (("warm", "Cache quente"), ("cold", "Cache frio")):
            d = pq[ph]
            lines.append([name, num(d["pairs"], 0)] +
                         [f"{num(d[v]['p50_ms'], 1)} / {num(d[v]['p95_ms'], 0)}" for v in ("control", "xor2", "xor2-alp")] +
                         [num(d["ratio_p50"], 3), num(d["ratio_sum"], 3)])
        table(os.path.join(tabdir, "promql.tex"),
              ["Fase", "Pares", "XOR", "XOR2", "Seletor", "Razão p50", "Razão soma"], lines)


# Macro name pieces. The macro names come from the Portuguese paper.
MACRO = {"XOR": "Xor", "XOR2": "XorDois", "Chimp": "Chimp", "Chimp128": "ChimpCento", "Elf": "Elf", "ALP": "Alp"}
SEL_MACRO = {"Selector(XOR2+ALP)": "SelXA", "Selector(all)": "SelTodos"}

# Ranges of |delta-of-delta| in ms, with the suffix of their macro names.
DOD_RANGES = [("zero", 0, 0, "Zero"), ("millis", 1, 2, "Milis"), ("small", 3, 64, "Pequeno"),
              ("seconds", 65, 4096, "Segundos"), ("four_to_eight", 4097, 8192, "Quatrooito"),
              ("above_eight", 8193, float("inf"), "Acimaoito")]


def write_numbers(R, path):
    """Writes a \\newcommand for each number quoted in the paper."""
    m = {}
    sm = R["sample"]
    m["NSeries"] = num(sm["series"], 0)
    m["NChunks"] = num(sm["chunks"], 0)
    m["NAmostras"] = num(sm["samples"], 0)
    m["NNomes"] = num(sm["metrics"], 0)
    m["NJobs"] = num(sm["jobs"], 0)
    m["AmostrasPorChunk"] = num(sm["samples_per_chunk"], 1)
    m["NPulados"] = num(R.get("skipped", 0), 0)
    m["JanelaInicio"], m["JanelaFim"] = R["window"]
    m["Repeticoes"] = num(R.get("repetitions", 0), 0)
    t = R.get("tsdb", {})
    m["TsdbSeries"] = num(t.get("head_series", NAN), 0)
    m["TsdbAmostrasChunk"] = num(t.get("samples_per_chunk", NAN), 1)
    m["TsdbBytesChunk"] = num(t.get("bytes_per_chunk", NAN), 1)
    m["TsdbBpa"] = num(t.get("bytes_per_sample", NAN), 2)
    m["TsdbIngestao"] = num(t.get("ingestion_samples_per_s", NAN), 0)
    m["TsdbBlocosGB"] = num(t.get("blocks_bytes", NAN) / 1e9, 1)
    m["TsdbDias"] = num(t.get("days_since_start", NAN), 0)
    m["TsdbChunksMi"] = num(t.get("compacted_chunks", NAN) / 1e6, 0)
    for c, mc in MACRO.items():
        d = R["codecs"][c]
        m["Bpa" + mc] = num(d["bytes_per_sample"], 3)
        m["Gx" + mc] = pct(d["vs_xor"])
        m["Gd" + mc] = pct(d["vs_xor2"])
        m["Geo" + mc] = pct(d["geo_vs_xor2"])
    x = R["xor_bits"]
    m["XorFracTs"], m["XorFracVal"], m["XorFracCab"] = pct(x["timestamps"], 0), pct(x["values"], 0), pct(x["header"], 0)
    m["XorBpaBits"] = num(x["bytes_per_sample"], 3)
    m["DodZero"] = pct(x["dod_zero"])
    m["Repete"] = pct(R["repeats"], 0)
    for cl, nm in (("constant", "Const"), ("integer", "Int"), ("fractional", "Frac")):
        d = R["by_class"].get(cl)
        m["Frac" + nm] = pct(d["frac_samples"], 0) if d else "0\\%"
    for p, nm in (("sel_oracle", "Todos"), ("sel_XOR2_ALP", "XA"), ("sel_rule", "Regra"), ("sel_const_ALP", "Const"),
                  ("sel_XOR2_XOR", "XX")):
        d = R["selector"][p]
        m["Sel" + nm + "Bpa"] = num(d["bytes_per_sample"], 3)
        m["Sel" + nm + "Ganho"] = pct(d["vs_xor2"])
        m["Sel" + nm + "Geo"] = pct(d["geo_vs_xor2"])
        m["Sel" + nm + "GanhoXor"] = pct(d["vs_xor"])
    for c in CODECS:
        m["Escolha" + MACRO[c]] = pct(R["oracle_choice"][c], 0)
    sp = R["selector_split"]
    m["SelXAPartCad"] = pct(sp["cadvisor"], 0)
    m["SelXAPartConst"] = pct(sp["constant"], 0)
    m["SelXAPartFrac"] = pct(sp["fractional"], 0)
    m["SelXAPartInt"] = pct(sp["integer"], 0)
    m["SelXATsCad"] = pct(sp["cadvisor_timestamps"], 0)
    rs = R["rule_seeds"]
    m["SelRegraSementes"] = num(rs["seeds"], 0)
    m["SelRegraMed"] = pct(rs["median"])
    m["SelRegraMin"] = pct(rs["min"])
    m["SelRegraMax"] = pct(rs["max"])
    ci_ = R["counter_integer"]
    m["ClContIntAlp"] = num(ci_["ALP"], 3)
    m["ClContIntXor"] = num(ci_["XOR"], 3)
    # The window in Brasília time (UTC-3), for the threats section.
    h0 = int(R["window"][0].split()[1].split(":")[0])
    h1 = int(R["window"][1].split(":")[0])
    m["JanelaHoraIni"], m["JanelaHoraFim"] = f"{(h0 - 3) % 24}h", f"{(h1 - 3) % 24}h"
    if "replay" in R:
        m["ReplaySelNs"] = num(R["replay"]["selector_ns_per_sample"], 0)
        m["ReplaySelGanho"] = pct(R["replay"]["selector_gain"])
    te = R.get("timestamp_effect", {})
    for k, nm in (("alp_vs_xor2_no_cadvisor", "AlpSemCad"), ("alp_vs_xor_cadvisor", "AlpXorCad"),
                  ("alp_vs_xor2_cadvisor", "AlpXorDoisCad"), ("xx_vs_xor2_cadvisor", "SelXXCad"),
                  ("xa_vs_xor2_cadvisor", "SelXACad"), ("both_vs_xor2", "SelXAAlinhado"),
                  ("selector_after_alignment", "SelXADepoisAlin"),
                  ("xa_vs_xor2_cadvisor_aligned", "SelXACadAlin")):
        if k in te:
            m[nm] = pct(te[k])
    if "const_alp_rd_chunks" in te:
        m["ConstSemCadXorDois"] = num(te["const_no_cadvisor_bps_xor2"], 2)
        m["ConstSemCadAlp"] = num(te["const_no_cadvisor_bps_alp"], 2)
        m["ConstRdChunks"] = num(te["const_alp_rd_chunks"], 0)
        m["ConstRdBytesAlp"] = num(te["const_alp_rd_mean_bytes_alp"], 0)
        m["ConstRdBytesXorDois"] = num(te["const_alp_rd_mean_bytes_xor2"], 0)
        m["RdFracChunks"] = pct(te["alp_rd_frac_chunks"])
        m["RdFracBytesAlp"] = pct(te["alp_rd_frac_alp_bytes"])
        m["SelConstSemCad"] = pct(te["sel_const_alp_no_cadvisor"])
        m["CadFracContador"] = pct(te["cadvisor_frac_counter_samples"], 0)
        m["CadFracDifContador"] = pct(te["cadvisor_frac_counter_gap"], 0)
        m["ConstSemRdXorDois"] = num(te["const_no_cadvisor_no_rd_bps_xor2"], 2)
        m["ConstSemRdAlp"] = num(te["const_no_cadvisor_no_rd_bps_alp"], 2)
        m["ConstSemRdGanha"] = pct(te["const_no_cadvisor_no_rd_alp_wins"])
        m["IntGanhaChunks"] = num(te["int_alp_wins"], 0)
        m["IntGanhoBytes"] = num(te["int_alp_win_bytes"], 0)
        m["IntPerdeChunks"] = num(te["int_alp_loses"], 0)
        m["IntPerdeBytes"] = num(te["int_alp_loss_bytes"], 0)
    ts = R["timestamps"]
    m["TsBitsAmostra"] = num(ts["bits_per_sample_dod"], 2)
    m["TsFracCadBits"] = pct(ts["frac_bits_cadvisor"], 0)
    m["TsFracCadAmostras"] = pct(ts["frac_samples_cadvisor"], 0)
    m["TsBitsCad"] = num(ts["ts_bits_per_sample_cadvisor"], 1)
    m["TsBitsOutros"] = num(ts["ts_bits_per_sample_others"], 2)
    m["TsGanhoDodSete"] = pct(ts["gain_dod7_total_xor"])
    m["TsGanhoDodSeteTs"] = pct(ts["gain_dod7_ts_bits"])
    m["TsGanhoIdeal"] = pct(ts["gain_ideal_total_xor"])
    m["TsGanhoIdealCad"] = pct(ts["gain_ideal_cadvisor_only_total"])
    cs = R.get("cadvisor_sim")
    if cs:
        o, al = cs["original"], cs["aligned"]
        m["CadAmostrasOrig"], m["CadAmostrasAlin"] = num(o["samples"], 0), num(al["samples"], 0)
        for c in ("XOR", "XOR2", "ALP"):
            m["CadBpaOrig" + MACRO[c]] = num(o[c] / o["samples"], 2)
            m["CadBpaAlin" + MACRO[c]] = num(al[c] / al["samples"], 2)
            m["CadBytesVar" + MACRO[c]] = pct(al[c] / o[c] - 1)
            m["CadReducao" + MACRO[c]] = pct(1 - al[c] / o[c])
        m["CadTsBitsOrig"] = num(o["ts_bits"] / o["samples"], 1)
        m["CadChunksOrig"], m["CadChunksAlin"] = num(o["chunks"], 0), num(al["chunks"], 0)
        m["CadTsBitsAlin"] = num(al["ts_bits"] / al["samples"], 2)
    ct = R.get("cadvisor_total")
    if ct:
        for c in ("XOR", "XOR2"):
            m["CadFracBytes" + MACRO[c]] = pct(ct[c]["frac_bytes"], 0)
            m["CadGanhoTotal" + MACRO[c]] = pct(ct[c]["total_gain"])
        m["CadRazaoAmostras"] = num(cs["aligned"]["samples"] / cs["original"]["samples"], 1)
    dd = R.get("dod", {})
    for k, nm in (("cadvisor", "Cad"), ("others", "Outros")):
        if k in dd:
            for name, _, _, suffix in DOD_RANGES:
                m["Dod" + nm + suffix] = pct(dd[k][name])
            m["Intervalo" + nm] = num(dd[k]["mean_interval_s"], 0)
    for c in ("XOR", "XOR2"):
        m["AcimaKib" + MACRO[c]] = num(round(R["above_kib"][c] * R["sample"]["chunks"]), 0)
        m["MaxBytes" + MACRO[c]] = num(R["max_bytes"][c], 0)
    m["XorDoisGanhoSemCad"] = pct(R["without_cadvisor"]["xor2_vs_xor"])
    m["GeoXorDoisXor"] = pct(R["codecs"]["XOR2"]["geo_vs_xor"])
    m["TsFixo"] = pct(R["xor_bits"]["ts_fixed"], 0)
    if "head316" in R:
        for spc, nm in (("120", "Cento"), ("240", "Duz")):
            d = R["head316"][spc]
            m["HXorDoisVsXor" + nm] = pct(d["XOR2"]["bytes"] / d["XOR"]["bytes"] - 1)
            m["HXorDoisCGx" + nm] = pct(1 - d["XOR2c"]["bytes"] / d["XOR"]["bytes"])
            m["HBpaXorDois" + nm] = num(d["XOR2"]["bytes"] / d["XOR2"]["samples"], 3)
            m["HBpaXor" + nm] = num(d["XOR"]["bytes"] / d["XOR"]["samples"], 3)
    if "c240" in R:
        d = R["c240"]
        m["CDuzAmostrasChunk"] = num(d["samples_per_chunk"], 0)
        for c, nm in (("XOR", "Xor"), ("XOR2", "XorDois"), ("XOR2c", "XorDoisC"), ("ALP", "Alp")):
            m["CDuzBpa" + nm] = num(d[c], 3)
        m["CDuzXorDoisVsXor"] = pct(d["XOR2"] / d["XOR"] - 1)
        m["CDuzXorDoisCGx"] = pct(1 - d["XOR2c"] / d["XOR"])
        m["CDuzAlpVsXorDoisC"] = pct(1 - d["ALP"] / d["XOR2c"])
        m["CDuzAlpGx"] = pct(1 - d["ALP"] / d["XOR"])
        m["CDuzSelXAC"] = pct(1 - d["sel_xac"] / d["XOR2c"])
        m["AlpVsXorDoisC"] = pct(1 - R["codecs"]["ALP"]["bytes_per_sample"] / R["xor2_127"]["bytes_per_sample_xor2c"])
        m["CDuzQuedaConst"] = pct(d["drop_share"]["constant"], 0)
        m["CDuzQuedaInt"] = pct(d["drop_share"]["integer"], 0)
        m["CDuzQuedaFrac"] = pct(d["drop_share"]["fractional"], 0)
    lo = R["alp_original_layout"]
    m["AlpOrigGd"] = pct(lo["vs_xor2"])
    m["AlpOrigSelXA"] = pct(lo["sel_xa_vs_xor2"])
    for k, nm in (("small", "Peq"), ("medium", "Med"), ("large", "Gra")):
        d = R["by_size"][k]
        m["Tam" + nm + "Frac"] = pct(d["frac_chunks"], 0)
        m["Tam" + nm + "XorDois"] = pct(d["xor2_vs_xor"])
        m["Tam" + nm + "XorDoisMais"] = pct(-d["xor2_vs_xor"])
        m["Tam" + nm + "Cad"] = pct(d["frac_cadvisor"], 0)
    for c in ("ALP", "Chimp", "Elf", "XOR"):
        m["AbaixoXorDois" + MACRO[c]] = pct(R["below_xor2"][c], 0)
    m["AlpDobro"] = pct(R["alp_double"])
    m["VariaContador"] = pct(R["varying_by_type"]["counter"], 0)
    m["VariaGauge"] = pct(R["varying_by_type"]["gauge"], 0)
    for c in CODECS:
        m["AcimaXor" + MACRO[c]] = pct(R["codecs"][c]["bytes_per_sample"] / R["codecs"]["XOR"]["bytes_per_sample"] - 1)
    for group, key, nm in (("by_class", "constant", "Const"), ("by_class", "integer", "Int"),
                           ("by_class", "fractional", "Frac"), ("by_type", "counter", "Contador"),
                           ("by_type", "gauge", "Gauge")):
        d = R[group][key]
        for c in CODECS:
            m["Cl" + nm + MACRO[c]] = num(d[c], 2)
            m["Cl" + nm + "Melhor" + MACRO[c]] = pct(d["best"][c], 0)
    if R.get("timing"):
        for t, nm in SEL_MACRO.items():
            m["Cpu" + nm] = num(R["timing"][t]["enc"] * R["tsdb"]["ingestion_samples_per_s"] / 1e6, 1)
            m["Cpu" + nm + "Nucleo"] = pct(R["timing"][t]["enc"] * R["tsdb"]["ingestion_samples_per_s"] / 1e9, 1)
    ci = R["ci"]
    m["IcBpaXor"] = num(ci["bps_xor"][0], 2) + " a " + num(ci["bps_xor"][1], 2)
    for k, nm in (("xor2_vs_xor", "XorDois"), ("alp_vs_xor2", "Alp"), ("xa_vs_xor2", "SelXA"), ("all_vs_xor2", "SelTodos"),
                  ("cad_gain_xor", "CadGanhoTotalXor"), ("cad_gain_xor2", "CadGanhoTotalXorDois")):
        if k in ci:
            m["Ic" + nm] = pct(ci[k][0]) + " a " + pct(ci[k][1])
    x2 = R["xor2_127"]
    m["XdoisLongosChunks"] = pct(x2["frac_chunks"])
    m["XdoisLongosAmostras"] = pct(x2["frac_samples"])
    m["XdoisCusto"] = pct(x2["extra_cost"])
    m["XdoisCBpa"] = num(x2["bytes_per_sample_xor2c"], 3)
    m["XdoisCGx"] = pct(x2["xor2c_vs_xor"])
    m["AlpRdChunks"] = num(R["alp_rd_chunks"], 0)
    for c in CODECS + list(SEL_MACRO):
        if c in R.get("timing", {}):
            nm = MACRO.get(c) or SEL_MACRO[c]
            m["TEnc" + nm] = num(R["timing"][c]["enc"], 0)
            m["TDec" + nm] = num(R["timing"][c]["dec"], 0)
    # Versions with a decimal point for the English abstract.
    for k in ("NSeries", "BpaXor", "TsdbBpa", "GdAlp", "GxXorDois", "SelXAGanho", "SelXAGanhoXor", "TsFracCadBits",
              "TsFracCadAmostras", "CadGanhoTotalXor", "CadGanhoTotalXorDois", "XdoisCusto", "TsdbSeries", "CadBytesVarXor",
              "SelXATsCad"):
        if k in m:
            m["En" + k] = m[k].replace(".", "X").replace(",", ".").replace("X", ",")
    if "prod_blocks" in R:
        prod_numbers(R, m)
    with open(path, "w") as f:
        f.write("% Generated by scripts/analyze.py. Do not edit by hand.\n")
        for k, v in m.items():
            f.write("\\newcommand{\\%s}{%s}\n" % (k, v))


def dod_distribution(sample):
    """Fractions of |delta-of-delta| per range, with cAdvisor apart from the other jobs."""
    win = json.load(open(os.path.join(sample, "window.json")))
    start, end = win["start_ms"], win["end_ms"]
    count = {"cadvisor": collections.Counter(), "others": collections.Counter()}
    series = {"cadvisor": 0, "others": 0}
    samples = {"cadvisor": 0, "others": 0}
    for path in os.listdir(os.path.join(sample, "groups")):
        g = json.load(open(os.path.join(sample, "groups", path)))
        k = "cadvisor" if g["job"] == CADVISOR else "others"
        for se in g["series"]:
            t = [x for x in se["t"] if start <= x < end]
            if not t:
                continue
            series[k] += 1
            samples[k] += len(t)
            for i in range(2, len(t)):
                d = abs((t[i] - t[i - 1]) - (t[i - 1] - t[i - 2]))
                for name, lo, hi, _ in DOD_RANGES:
                    if lo <= d <= hi:
                        count[k][name] += 1
                        break
    out = {}
    for k, c in count.items():
        tot = sum(c.values()) or 1
        out[k] = {name: c[name] / tot for name, _, _, _ in DOD_RANGES}
        out[k]["mean_interval_s"] = (end - start) / 1000 * series[k] / max(samples[k], 1)
    return out


def read_sample(sample):
    """Reads from the raw sample the numbers that are not in the per-chunk CSVs."""
    ag = {}
    # Real TSDB numbers, read from the server's /metrics page. The compaction
    # counters add up everything since the process started.
    try:
        m = json.load(open(os.path.join(sample, "meta", "tsdb-metrics.json")))
        p = "prometheus_tsdb_"
        ag["tsdb"] = {"bytes_per_chunk": m[p + "compaction_chunk_size_bytes_sum"] / m[p + "compaction_chunk_size_bytes_count"],
                      "samples_per_chunk": m[p + "compaction_chunk_samples_sum"] / m[p + "compaction_chunk_samples_count"],
                      "blocks_bytes": m[p + "storage_blocks_bytes"], "head_series": m[p + "head_series"],
                      "compacted_chunks": m[p + "compaction_chunk_samples_count"],
                      "days_since_start": (m["read_at"] - m["process_start_time_seconds"]) / 86400,
                      "ingestion_samples_per_s": m[p + 'head_samples_appended_total{type="float"}']
                      / (m["read_at"] - m["process_start_time_seconds"])}
        ag["tsdb"]["bytes_per_sample"] = ag["tsdb"]["bytes_per_chunk"] / ag["tsdb"]["samples_per_chunk"]
    except (FileNotFoundError, KeyError, ZeroDivisionError) as e:
        ag["tsdb"] = {"error": str(e)}

    ag["dod"] = dod_distribution(sample)
    try:
        plan = json.load(open(os.path.join(sample, "plan.json")))
        ag["skipped"] = plan.get("skipped_large_groups", 0)
    except FileNotFoundError:
        ag["skipped"] = 0
    win = json.load(open(os.path.join(sample, "window.json")))
    ag["window"] = [time.strftime("%d/%m/%Y %H:%M", time.gmtime(win["start_ms"] / 1000)),
                    time.strftime("%H:%M", time.gmtime(win["end_ms"] / 1000))]
    return ag


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=os.path.join(HERE, "..", "data", "results"))
    ap.add_argument("--sample", default=os.path.join(HERE, "..", "data", "sample"))
    ap.add_argument("--paper", default=os.path.join(HERE, "..", "paper"))
    ap.add_argument("--blocks", default=os.path.join(HERE, "..", "data", "prod-blocks", "results"))
    a = ap.parse_args()
    tabdir, figdir = os.path.join(a.paper, "tables"), os.path.join(a.paper, "figures")
    os.makedirs(tabdir, exist_ok=True)
    os.makedirs(figdir, exist_ok=True)
    R = {}

    rows = read_chunks(os.path.join(a.results, "chunks.csv"))
    AVAILABLE[:] = [c for c in CODECS if not math.isnan(rows[0]["b_" + c])]
    N = sum(r["n"] for r in rows)
    R["sample"] = {"chunks": len(rows), "samples": N, "series": len({r["series"] for r in rows}),
                   "metrics": len({r["metric"] for r in rows}), "jobs": len({r["job"] for r in rows}),
                   "samples_per_chunk": N / len(rows)}

    # Numbers that depend on the raw sample (TSDB, delta-of-delta, window). With
    # the sample present, the script computes them and saves sample-aggregates.json
    # in results/; without it (public repository), it reads that file.
    ag_path = os.path.join(a.results, "sample-aggregates.json")
    if os.path.isdir(os.path.join(a.sample, "groups")):
        ag = read_sample(a.sample)
        with open(ag_path, "w") as f:
            json.dump(ag, f, indent=1, ensure_ascii=False)
    else:
        with open(ag_path) as f:
            ag = json.load(f)
    R.update(ag)

    # RQ1 and RQ2: bytes per sample and gain over XOR and XOR2.
    R["codecs"] = {}
    for c in CODECS:
        k = "b_" + c
        per = [r[k] / r["n"] for r in rows]
        p5, p50, p95 = percentiles(per)
        R["codecs"][c] = {"bytes_per_sample": bps(rows, k), "vs_xor": 1 - bps(rows, k) / bps(rows, "b_XOR"),
                          "vs_xor2": 1 - bps(rows, k) / bps(rows, "b_XOR2"),
                          "geo_vs_xor": geomean_gain(rows, k, "b_XOR"),
                          "geo_vs_xor2": geomean_gain(rows, k, "b_XOR2"),
                          "p5": p5, "p50": p50, "p95": p95}
    R["alp_rd_chunks"] = sum(r["alp_rd"] for r in rows)

    # Start timestamp path of the v3.16.0 XOR2 from sample 127 on.
    long_chunks = [r for r in rows if r["n"] > 127]
    R["xor2_127"] = {"chunks_over_127": len(long_chunks), "frac_chunks": len(long_chunks) / len(rows),
                     "frac_samples": sum(r["n"] for r in long_chunks) / N,
                     "bytes_per_sample_xor2c": bps(rows, "b_XOR2c"),
                     "extra_cost": sum(r["b_XOR2"] - r["b_XOR2c"] for r in rows) / sum(r["b_XOR2c"] for r in rows),
                     "xor2c_vs_xor": 1 - bps(rows, "b_XOR2c") / bps(rows, "b_XOR"),
                     "max_n": max(r["n"] for r in rows)}
    hist = collections.Counter(min(r["n"], 241) // 10 * 10 for r in rows)
    R["hist_n"] = {str(k): v for k, v in sorted(hist.items())}

    # XOR split: header, timestamps and values.
    hb = 16 * len(rows)
    tb = sum(r["ts_bits_dod"] for r in rows)
    vb = sum(r["vb_Gorilla"] for r in rows)
    tot = hb + tb + vb
    R["xor_bits"] = {"header": hb / tot, "timestamps": tb / tot, "values": vb / tot,
                     "bytes_per_sample": tot / 8 / N, "dod_zero": sum(float(r["dod_zero"] or 1) * max(r["n"] - 2, 0) for r in rows) / max(1, sum(max(r["n"] - 2, 0) for r in rows))}
    # Fixed part of the timestamp bits: first timestamp (varint) and first delta (uvarint).
    # The first delta is approximated by the median delta of the chunk.
    def vlen(u):
        k = 1
        while u >= 128:
            u >>= 7
            k += 1
        return k
    fixed = sum(8 * (vlen(2 * int(r["t0"])) + vlen(int(r["interval_ms"]))) for r in rows if r["n"] >= 2)
    R["xor_bits"]["ts_fixed"] = fixed / tb
    R["repeats"] = sum(float(r["repeats"] or 0) * (r["n"] - 1) for r in rows) / max(1, sum(r["n"] - 1 for r in rows))

    # RQ3: by value class and by series type.
    def by(field):
        out = {}
        for g in sorted({r[field] for r in rows}):
            sub = [r for r in rows if r[field] == g]
            ns = sum(r["n"] for r in sub)
            best = collections.Counter(r["best"] for r in sub)
            out[g] = {"chunks": len(sub), "frac_samples": ns / N,
                      **{c: bps(sub, "b_" + c) for c in CODECS},
                      "best": {c: best[c] / len(sub) for c in CODECS}}
        return out
    for r in rows:
        r["best"] = min(AVAILABLE, key=lambda c: (r["b_" + c], AVAILABLE.index(c)))
    R["by_class"] = by("class")
    R["by_type"] = by("type2")

    # RQ4: selector policies.
    R["rules"] = policies(rows)
    base = sum(r["sel_XOR2"] for r in rows)
    R["selector"] = {}
    for p in ("sel_XOR2", "sel_rule", "sel_const_ALP", "sel_XOR2_XOR", "sel_XOR2_ALP", "sel_oracle"):
        tot_p = sum(r[p] for r in rows)
        ls = [math.log(r[p] / r["sel_XOR2"]) for r in rows]
        R["selector"][p] = {"bytes_per_sample": tot_p / 8 / N, "vs_xor2": 1 - tot_p / base,
                            "geo_vs_xor2": 1 - math.exp(sum(ls) / len(ls)),
                            "vs_xor": 1 - tot_p / sum(8 * r["b_XOR"] for r in rows)}
    choice = collections.Counter(r["best"] for r in rows)
    R["oracle_choice"] = {c: choice[c] / len(rows) for c in CODECS}
    # Where the bytes the XOR2+ALP selector saves over XOR2 come from: cAdvisor,
    # and the value classes of the other jobs. In the cAdvisor chunks that go to
    # ALP, the XOR2-minus-XOR difference is the part due to the timestamp format,
    # because the ALP chunk keeps the XOR timestamp scheme.
    saved = sum(r["sel_XOR2"] - r["sel_XOR2_ALP"] for r in rows)
    part = collections.Counter()
    for r in rows:
        k = "cadvisor" if r["job"] == CADVISOR else r["class"]
        part[k] += r["sel_XOR2"] - r["sel_XOR2_ALP"]
        if r["job"] == CADVISOR and r["b_ALP"] < r["b_XOR2"]:
            part["cadvisor_timestamps"] += 8 * (r["b_XOR2"] - r["b_XOR"])
    R["selector_split"] = {k: v / saved for k, v in part.items()}
    # The profile rule over 300 splits of the series (the paper's split is seed 17).
    gains = rule_gain_by_seed(rows, range(1, 301))
    R["rule_seeds"] = {"seeds": len(gains), "median": statistics.median(gains.values()),
                       "min": min(gains.values()), "max": max(gains.values()),
                       "seed17_rank": sorted(gains.values()).index(gains[17]) + 1}
    # Counters with integer values that vary: ALP and XOR tie on average.
    ci_rows = [r for r in rows if r["type2"] == "counter" and r["class"] == "integer"]
    R["counter_integer"] = {c: bps(ci_rows, "b_" + c) for c in ("XOR", "XOR2", "ALP")}

    # RQ5: timestamps.
    cad = [r for r in rows if r["job"] == CADVISOR]
    R["timestamps"] = {
        "bits_per_sample_dod": tb / N,
        "frac_bits_cadvisor": sum(r["ts_bits_dod"] for r in cad) / tb if tb else 0,
        "frac_samples_cadvisor": sum(r["n"] for r in cad) / N,
        "frac_chunks_cadvisor": len(cad) / len(rows),
        "gain_dod7_ts_bits": 1 - sum(r["ts_bits_dod7"] for r in rows) / tb,
        "gain_dod7_total_xor": (tb - sum(r["ts_bits_dod7"] for r in rows)) / tot,
        "gain_ideal_total_xor": (tb - sum(r["ts_bits_ideal"] for r in rows)) / tot,
        "gain_ideal_cadvisor_only_total": sum(r["ts_bits_dod"] - r["ts_bits_ideal"] for r in cad) / tot,
        "ts_bits_per_sample_cadvisor": sum(r["ts_bits_dod"] for r in cad) / max(1, sum(r["n"] for r in cad)),
        "ts_bits_per_sample_others": sum(r["ts_bits_dod"] for r in rows if r["job"] != CADVISOR) /
                                     max(1, sum(r["n"] for r in rows if r["job"] != CADVISOR)),
    }
    po, pa = os.path.join(a.results, "chunks-cad-orig.csv"), os.path.join(a.results, "chunks-cad-aligned.csv")
    if os.path.exists(po) and os.path.exists(pa):
        o, al = read_chunks(po), read_chunks(pa)
        R["cadvisor_sim"] = {}
        for name, rr in (("original", o), ("aligned", al)):
            n = sum(r["n"] for r in rr)
            R["cadvisor_sim"][name] = {"samples": n, "chunks": len(rr),
                                       **{c: sum(r["b_" + c] for r in rr) for c in ("XOR", "XOR2", "ALP")},
                                       "ts_bits": sum(r["ts_bits_dod"] for r in rr)}

    # Sensitivity to the chunk size: a target of 240 samples.
    path240 = os.path.join(a.results, "chunks-c240.csv")
    if os.path.exists(path240):
        r240 = read_chunks(path240)
        n240 = sum(r["n"] for r in r240)
        d = {"chunks": len(r240), "samples_per_chunk": n240 / len(r240),
             **{c: bps(r240, "b_" + c) for c in ("XOR", "XOR2", "XOR2c", "ALP")}}
        xa = sum(min(8 * r["b_XOR2"], 8 * r["b_ALP"]) + PREFIX_BITS for r in r240) / 8 / n240
        xac = sum(min(8 * r["b_XOR2c"], 8 * r["b_ALP"]) + PREFIX_BITS for r in r240) / 8 / n240
        d.update({"sel_xa": xa, "sel_xac": xac})
        # Drop of the ALP gain over XOR2c from 120 to 240 samples, by group.
        def gain_by_group(rr):
            g = collections.Counter()
            for r in rr:
                g["cadvisor" if r["job"] == CADVISOR else r["class"]] += r["b_XOR2c"] - r["b_ALP"]
            return g
        g120, g240 = gain_by_group(rows), gain_by_group(r240)
        drop = sum(g120.values()) - sum(g240.values())
        d["drop_share"] = {k: (g120[k] - g240[k]) / drop for k in g120}
        R["c240"] = d

    # Simulated 3.16 head (cut with the byte limit), with 120 and 240 samples per chunk.
    path316 = os.path.join(a.results, "head316.csv")
    if os.path.exists(path316):
        h = collections.defaultdict(dict)
        with open(path316) as f:
            for r in csv.DictReader(f):
                h[int(r["samples_per_chunk"])][r["codec"]] = {"chunks": int(r["chunks"]), "bytes": int(r["bytes"]),
                                                              "samples": int(r["samples"])}
        R["head316"] = {str(k): v for k, v in h.items()}

    # cAdvisor share of the sample total and the total gain if it were aligned.
    if R.get("cadvisor_sim"):
        cs = R["cadvisor_sim"]
        tot = {c: sum(r["b_" + c] for r in rows) for c in ("XOR", "XOR2")}
        R["cadvisor_total"] = {c: {"frac_bytes": cs["original"][c] / tot[c],
                                   "total_gain": (cs["original"][c] - cs["aligned"][c]) / tot[c]} for c in tot}

    # The gain of ALP over XOR2 with and without cAdvisor, whose irregular
    # timestamps cost more bits in XOR2 than in the XOR scheme that ALP keeps.
    cad, rest = [r for r in rows if r["job"] == CADVISOR], [r for r in rows if r["job"] != CADVISOR]
    tot = lambda rr, k: sum(r[k] for r in rr)
    const_rest = [r for r in rest if r["constant"]]
    const_rd = [r for r in rows if r["constant"] and r["alp_rd"]]
    rd = [r for r in rows if r["alp_rd"]]
    counters = [r for r in rows if r["type2"] == "counter"]
    cad_counters = [r for r in counters if r["job"] == CADVISOR]
    R["timestamp_effect"] = {
        # Constant chunks outside cAdvisor, where both codecs pay about one bit per sample.
        "const_no_cadvisor_bps_xor2": tot(const_rest, "b_XOR2") / tot(const_rest, "n"),
        "const_no_cadvisor_bps_alp": tot(const_rest, "b_ALP") / tot(const_rest, "n"),
        # Constant chunks (mostly NaN) that the ALP port sends to ALP_rd.
        "const_alp_rd_chunks": len(const_rd),
        "const_alp_rd_mean_bytes_alp": tot(const_rd, "b_ALP") / max(1, len(const_rd)),
        "const_alp_rd_mean_bytes_xor2": tot(const_rd, "b_XOR2") / max(1, len(const_rd)),
        "alp_rd_frac_chunks": len(rd) / len(rows),
        "alp_rd_frac_alp_bytes": tot(rd, "b_ALP") / tot(rows, "b_ALP"),
        "sel_const_alp_no_cadvisor": 1 - tot(rest, "sel_const_ALP") / tot(rest, "sel_XOR2"),
        "cadvisor_frac_counter_samples": tot(cad_counters, "n") / tot(counters, "n"),
        "cadvisor_frac_counter_gap": (tot(cad_counters, "b_XOR2") - tot(cad_counters, "b_ALP")) /
                                     (tot(counters, "b_XOR2") - tot(counters, "b_ALP")),
        "alp_vs_xor2_no_cadvisor": 1 - tot(rest, "b_ALP") / tot(rest, "b_XOR2"),
        # Constant chunks outside cAdvisor without the ALP_rd ones (mostly NaN).
        "const_no_cadvisor_no_rd_bps_xor2": tot([r for r in const_rest if not r["alp_rd"]], "b_XOR2") /
                                            tot([r for r in const_rest if not r["alp_rd"]], "n"),
        "const_no_cadvisor_no_rd_bps_alp": tot([r for r in const_rest if not r["alp_rd"]], "b_ALP") /
                                           tot([r for r in const_rest if not r["alp_rd"]], "n"),
        "const_no_cadvisor_no_rd_alp_wins": sum(r["b_ALP"] < r["b_XOR2"] for r in const_rest if not r["alp_rd"]) /
                                            max(1, sum(1 for r in const_rest if not r["alp_rd"])),
        # Varying integer chunks: how often and by how much ALP beats or loses to XOR.
        "int_alp_wins": sum(r["b_ALP"] < r["b_XOR"] for r in rows if r["class"] == "integer"),
        "int_alp_win_bytes": statistics.mean([r["b_XOR"] - r["b_ALP"] for r in rows
                                              if r["class"] == "integer" and r["b_ALP"] < r["b_XOR"]]),
        "int_alp_loses": sum(r["b_ALP"] > r["b_XOR"] for r in rows if r["class"] == "integer"),
        "int_alp_loss_bytes": statistics.mean([r["b_ALP"] - r["b_XOR"] for r in rows
                                               if r["class"] == "integer" and r["b_ALP"] > r["b_XOR"]]),
        "alp_vs_xor_cadvisor": 1 - tot(cad, "b_ALP") / tot(cad, "b_XOR"),
        "alp_vs_xor2_cadvisor": 1 - tot(cad, "b_ALP") / tot(cad, "b_XOR2"),
        "xx_vs_xor2_cadvisor": 1 - tot(cad, "sel_XOR2_XOR") / tot(cad, "sel_XOR2"),
        "xa_vs_xor2_cadvisor": 1 - tot(cad, "sel_XOR2_ALP") / tot(cad, "sel_XOR2"),
    }
    if os.path.exists(po) and os.path.exists(pa):
        # honor_timestamps: false on cAdvisor and the selector together: the
        # simulated cAdvisor chunks replace the original ones in the total.
        xa = lambda rr: sum(min(8 * r["b_XOR2"], 8 * r["b_ALP"]) + PREFIX_BITS for r in rr)
        x2 = lambda rr: sum(8 * r["b_XOR2"] for r in rr)
        both = tot(rows, "sel_XOR2_ALP") - xa(o) + xa(al)
        aligned_xor2 = tot(rows, "sel_XOR2") - x2(o) + x2(al)
        R["timestamp_effect"].update({
            "both_vs_xor2": 1 - both / tot(rows, "sel_XOR2"),
            "selector_after_alignment": 1 - both / aligned_xor2,
            "xa_vs_xor2_cadvisor_aligned": 1 - xa(al) / x2(al)})

    # The fork's alpreplay run on the sample (two local TSDBs on the Mac):
    # selector time per sample and chunk-byte gain.
    rp_path = os.path.join(a.results, "prometheus-replay.txt")
    if os.path.exists(rp_path):
        txt = open(rp_path).read()
        mm = re.search(r"selector counters: input (\d+) B, output (\d+) B .*?, ([\d.]+) s", txt)
        ns = re.search(r"(\d+) series, (\d+) samples", txt)
        if mm and ns:
            R["replay"] = {"selector_ns_per_sample": float(mm[3]) * 1e9 / int(ns[2]),
                           "selector_gain": 1 - int(mm[2]) / int(mm[1])}

    # Fraction of chunks in which each codec stays below XOR2, and the bad tail of ALP.
    R["below_xor2"] = {c: sum(1 for r in rows if r["b_" + c] < r["b_XOR2"]) / len(rows) for c in CODECS}
    R["alp_double"] = sum(1 for r in rows if r["b_ALP"] > 2 * r["b_XOR2"]) / len(rows)
    # Fraction of the samples of each type that sit in non-constant chunks.
    R["varying_by_type"] = {}
    for t in ("counter", "gauge"):
        rr = [r for r in rows if r["type2"] == t]
        R["varying_by_type"][t] = sum(r["n"] for r in rr if not r["constant"]) / sum(r["n"] for r in rr)

    # XOR2 against XOR by chunk size in XOR (small < 120 B <= medium < 500 B <= large).
    def size_band(lo, hi):
        sub = [r for r in rows if lo <= r["b_XOR"] < hi]
        return {"frac_chunks": len(sub) / len(rows),
                "xor2_vs_xor": 1 - sum(r["b_XOR2"] for r in sub) / sum(r["b_XOR"] for r in sub),
                "frac_cadvisor": sum(1 for r in sub if r["job"] == CADVISOR) / len(sub)}
    R["by_size"] = {"small": size_band(0, 120), "medium": size_band(120, 500), "large": size_band(500, 10**9)}

    # Sensitivity to the ALP header: the original layout spends more bits per vector.
    for r in rows:
        r["b_ALPorig"] = r["b_ALP"] + int(r.get("alp_bits_original_layout") or 0) / 8
    b2 = bps(rows, "b_XOR2")
    xa = sum(min(8 * r["b_XOR2"], 8 * r["b_ALPorig"]) + PREFIX_BITS for r in rows) / 8 / N
    R["alp_original_layout"] = {"bytes_per_sample": bps(rows, "b_ALPorig"), "vs_xor2": 1 - bps(rows, "b_ALPorig") / b2,
                                "sel_xa_bytes_per_sample": xa, "sel_xa_vs_xor2": 1 - xa / b2}

    # XOR2 against XOR without cAdvisor.
    rest = [r for r in rows if r["job"] != CADVISOR]
    R["without_cadvisor"] = {"xor2_vs_xor": 1 - sum(r["b_XOR2"] for r in rest) / sum(r["b_XOR"] for r in rest)}

    # 95% confidence intervals by bootstrap over the series (the sampled unit).
    cad = None
    if R.get("cadvisor_sim"):
        cad = cad_deltas(rows, read_chunks(po), read_chunks(pa))
    R["ci"] = bootstrap(rows, cad)

    # Chunks that would exceed the 1 KiB limit that 3.x applies before each append.
    R["above_kib"] = {c: sum(1 for r in rows if r["b_" + c] > 1005) / len(rows) for c in ("XOR", "XOR2")}
    R["max_bytes"] = {c: max(r["b_" + c] for r in rows) for c in ("XOR", "XOR2")}

    # Timing.
    timings = collections.defaultdict(lambda: {"enc": [], "dec": []})
    try:
        with open(os.path.join(a.results, "timings.csv")) as f:
            for r in csv.DictReader(f):
                timings[r["codec"]]["enc"].append(float(r["encode_ns_per_sample"]))
                timings[r["codec"]]["dec"].append(float(r["decode_ns_per_sample"]))
                timings[r["codec"]]["bytes"] = int(r["bytes_total"])
        R["timing"] = {c: {"enc": statistics.median(v["enc"]), "dec": statistics.median(v["dec"]),
                           "real_bytes_per_sample": v["bytes"] / N} for c, v in timings.items()}
    except FileNotFoundError:
        R["timing"] = {}

    R["repetitions"] = max((len(v["enc"]) for v in timings.values()), default=0)

    P = prod_blocks(a.blocks, a.results)
    if P:
        R["prod_blocks"] = P

    json.dump(R, open(os.path.join(a.results, "summary.json"), "w"), indent=1, ensure_ascii=False)
    write_numbers(R, os.path.join(a.paper, "numbers.tex"))

    # ---------- Tables (Portuguese headers, as in the paper) ----------
    lines = []
    for c in CODECS:
        d = R["codecs"][c]
        tp = R["timing"].get(c, {})
        lines.append([c, num(d["bytes_per_sample"], 3), pct(d["vs_xor"]), pct(d["vs_xor2"]), pct(d["geo_vs_xor2"]),
                      num(d["p50"], 2), num(tp.get("enc", NAN), 0), num(tp.get("dec", NAN), 0)])
    d = R["xor2_127"]
    per = [r["b_XOR2c"] / r["n"] for r in rows]
    p5, p50, p95 = percentiles(per)
    lines.append("---")
    lines.append(["XOR2c", num(d["bytes_per_sample_xor2c"], 3), pct(d["xor2c_vs_xor"]),
                  pct(1 - d["bytes_per_sample_xor2c"] / R["codecs"]["XOR2"]["bytes_per_sample"]),
                  pct(geomean_gain(rows, "b_XOR2c", "b_XOR2")),
                  num(p50, 2), num(R["timing"].get("XOR2c", {}).get("enc", NAN), 0),
                  num(R["timing"].get("XOR2c", {}).get("dec", NAN), 0)])
    table(os.path.join(tabdir, "codecs.tex"),
          ["Codec", "B/amostra", "vs. XOR", "vs. XOR2", "Geo XOR2", "Mediana", "Escrita", "Leitura"], lines)

    class_names = {"constant": "Constante", "integer": "Inteiro (varia)", "fractional": "Fracionário"}
    type_names = {"counter": "Contador", "gauge": "Gauge", "histogram/summary": "Hist./resumo", "other": "Outro"}
    lines = []
    for g, d in R["by_class"].items():
        best = max(CODECS, key=lambda c: d["best"][c])
        lines.append([class_names.get(g, g), pct(d["frac_samples"], 0)] + [num(d[c], 2) for c in CODECS] +
                     [f"{best} ({pct(d['best'][best], 0)})"])
    lines.append("---")
    for g, d in R["by_type"].items():
        best = max(CODECS, key=lambda c: d["best"][c])
        lines.append([type_names.get(g, g), pct(d["frac_samples"], 0)] + [num(d[c], 2) for c in CODECS] +
                     [f"{best} ({pct(d['best'][best], 0)})"])
    table(os.path.join(tabdir, "classes.tex"), ["Grupo", "Amostras"] + CODECS + ["Melhor no chunk"], lines,
          "lr" + "r" * len(CODECS) + "l")

    policy_names = {"sel_XOR2": "XOR2 em todo chunk", "sel_rule": "Regra por perfil",
                    "sel_const_ALP": "ALP se constante", "sel_XOR2_XOR": "Testa XOR2 e XOR",
                    "sel_XOR2_ALP": "Testa XOR2 e ALP",
                    "sel_oracle": "Testa os seis codecs"}
    lines = []
    for p, d in R["selector"].items():
        t = {"sel_XOR2": "XOR2", "sel_XOR2_ALP": "Selector(XOR2+ALP)", "sel_oracle": "Selector(all)"}.get(p)
        enc = num(R["timing"][t]["enc"], 0) if t and t in R["timing"] else ""
        dec = num(R["timing"][t]["dec"], 0) if t and t in R["timing"] else ""
        lines.append([policy_names[p], num(d["bytes_per_sample"], 3), pct(d["vs_xor2"]), pct(d["geo_vs_xor2"]), enc, dec])
    table(os.path.join(tabdir, "selector.tex"),
          ["Política", "B/amostra", "vs. XOR2", "Geo XOR2", "Escrita", "Leitura"], lines)
    if P:
        prod_tables(P, tabdir)

    # ---------- Figures (Portuguese labels, as in the paper) ----------
    # F2: per-chunk distribution of the ratio against XOR2 (CDF).
    fig, ax = plt.subplots(figsize=(4.6, 2.6))
    styles = {"ALP": (BLUE, "-"), "Chimp": (ORANGE, "-"), "Elf": (INK2, "--")}
    for c, (color, ls) in styles.items():
        rs = sorted(r["b_" + c] / r["b_XOR2"] for r in rows)
        ys = [(i + 1) / len(rs) for i in range(len(rs))]
        ax.plot(rs, ys, color=color, ls=ls, lw=1.6, label=c)
    ax.axvline(1, color=GRAY, lw=0.8)
    ax.set_xscale("log")
    ax.set_xticks([0.25, 0.5, 1, 2, 4, 8, 16])
    ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    comma_ticks(ax.xaxis)
    comma_ticks(ax.yaxis)
    ax.legend(loc="lower right", frameon=False, fontsize=8)
    ax.set_xlabel("tamanho do chunk / tamanho na XOR2 (escala log)")
    ax.set_ylabel("fração dos chunks")
    fig.tight_layout()
    fig.savefig(os.path.join(figdir, "cdf_vs_xor2.pdf"))
    plt.close(fig)

    # F3: cost and size (write time against bytes per sample), with direct labels.
    if R["timing"]:
        fig, ax = plt.subplots(figsize=(4.6, 2.8))
        size = {"Selector(XOR2+ALP)": R["selector"]["sel_XOR2_ALP"]["bytes_per_sample"],
                "Selector(all)": R["selector"]["sel_oracle"]["bytes_per_sample"]}
        # The selectors are blue squares, so they stay apart from the codecs
        # (gray circles) also in grayscale print.
        label = {"Selector(XOR2+ALP)": ("Testa XOR2 e ALP", (-7, -11), "right"),
                 "Selector(all)": ("Testa os seis", (7, -3), "left"), "ALP": ("ALP", (6, 2), "left")}
        for c, d in R["timing"].items():
            if c == "XOR2c":
                continue
            y = size.get(c, d["real_bytes_per_sample"])
            sel = "Selector" in c
            ax.scatter(d["enc"], y, s=30 if sel else 28, marker="s" if sel else "o", color=BLUE if sel else INK2,
                       zorder=3, edgecolor="white", linewidth=1.5)
            txt, off, ha = label.get(c, (c, (5, 3), "left"))
            ax.annotate(txt, (d["enc"], y), textcoords="offset points", xytext=off, fontsize=7.5, color=INK, ha=ha)
        ax.set_xscale("log")
        ax.set_ylim(0.8, 2.3)
        ax.set_xlim(4, 900)
        ax.set_xticks([5, 10, 20, 50, 100, 200, 400])
        ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
        comma_ticks(ax.xaxis)
        comma_ticks(ax.yaxis)
        ax.set_xlabel("escrita, ns por amostra (escala log)")
        ax.set_ylabel("bytes por amostra")
        fig.tight_layout()
        fig.savefig(os.path.join(figdir, "cost_size.pdf"))
        plt.close(fig)

    print(json.dumps({k: R[k] for k in ("sample", "xor_bits", "selector")}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
