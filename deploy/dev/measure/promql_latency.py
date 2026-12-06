#!/usr/bin/env python3
"""PromQL latency of the production rule expressions on three copies of one block.

Three servers run the same fork binary; each serves one variant of the block
(control = XOR as production wrote it, xor2, xor2-alp = XOR2 with the ALP
selector). Every rule expression runs as a range query over random 6 h windows
inside the block, with the variants in random order. Warm phase: one warm-up
pass, then ROUNDS measured passes. Cold phase: the page cache is dropped before
each query. Each answer is hashed, so the variants can be checked for equal
results.

Usage: promql_latency.py <rules.txt> <block meta.json> <out.csv>
"""
import csv, hashlib, json, random, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

VARIANTS = {"control": 9301, "xor2": 9302, "xor2-alp": 9303}
SEED = 17
WINDOW_S = 6 * 3600
STEP_S = 60
LOOKBACK_S = 300
N_WINDOWS = 5
ROUNDS = 3


def run(port, expr, start, end):
    data = urllib.parse.urlencode({"query": expr, "start": start, "end": end, "step": STEP_S,
                                   "stats": "all"}).encode()
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/query_range", data=data, timeout=600) as r:
            body = r.read()
        status = "ok"
    except urllib.error.HTTPError as e:
        body, status = e.read(), f"http {e.code}"
    wall = time.perf_counter() - t0
    d = json.loads(body)
    if d.get("status") != "success":
        return {"status": status, "error": d.get("error", "")[:200], "wall_s": wall}
    res = d["data"]["result"]
    canon = sorted((json.dumps(s["metric"], sort_keys=True), s.get("values", [])) for s in res)
    h = hashlib.sha256(json.dumps(canon).encode()).hexdigest()[:16]
    st = d["data"].get("stats", {})
    return {"status": status, "error": "", "wall_s": wall,
            "exec_s": st.get("timings", {}).get("execTotalTime", ""),
            "samples": st.get("samples", {}).get("totalQueryableSamples", ""),
            "series": len(res), "hash": h}


def drop_caches():
    subprocess.run(["sudo", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], check=True)
    time.sleep(1)


def main():
    rules_path, meta_path, out_path = sys.argv[1:4]
    exprs = [l.rstrip("\n") for l in open(rules_path) if l.strip()]
    meta = json.load(open(meta_path))
    mint, maxt = meta["minTime"] // 1000, meta["maxTime"] // 1000
    rnd = random.Random(SEED)
    windows = []
    for _ in range(N_WINDOWS):
        s = mint + LOOKBACK_S + rnd.random() * (maxt - mint - LOOKBACK_S - WINDOW_S)
        s = int(s) // STEP_S * STEP_S
        windows.append((s, s + WINDOW_S))
    pairs = [(qi, wi) for qi in range(len(exprs)) for wi in range(N_WINDOWS)]
    fields = ["phase", "round", "query", "window", "variant", "status", "wall_s", "exec_s", "samples", "series",
              "hash", "error"]
    with open(out_path, "w", newline="") as f:
        w = csv.DictWriter(f, fields)
        w.writeheader()

        def one(phase, rnd_i, qi, wi, v):
            r = run(VARIANTS[v], exprs[qi], *windows[wi])
            w.writerow({"phase": phase, "round": rnd_i, "query": qi, "window": wi, "variant": v, **r})
            f.flush()

        print(f"{len(exprs)} expressions, windows {windows}", flush=True)
        for phase, rounds in (("warmup", 1), ("warm", ROUNDS)):
            for ri in range(rounds):
                order = pairs[:]
                rnd.shuffle(order)
                for qi, wi in order:
                    vs = list(VARIANTS)
                    rnd.shuffle(vs)
                    for v in vs:
                        one(phase, ri, qi, wi, v)
                print(f"{phase} round {ri} done {time.strftime('%H:%M:%S')}", flush=True)
        # Cold: one window per expression, the page cache dropped before each query.
        for qi in range(len(exprs)):
            vs = list(VARIANTS)
            rnd.shuffle(vs)
            for v in vs:
                drop_caches()
                one("cold", 0, qi, 0, v)
        print(f"cold done {time.strftime('%H:%M:%S')}", flush=True)


if __name__ == "__main__":
    main()
