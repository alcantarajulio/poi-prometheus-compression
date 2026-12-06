"""Read-only collection from a Prometheus server. In the paper, the server is the
LSD one, which only answers inside the lab's internal network.

The script samples series uniformly from all series on the server and downloads
their raw samples for a 4 h window aligned to the 2 h TSDB blocks. Each series
is drawn in three steps: a metric name weighted by its number of series, then a
(job, instance) pair weighted by the number of series in that group, and last
one series of the group. Each query asks for one name and one target, so every
query is cheap.

The collection survives network drops: each query has a timeout and up to 8
retries with growing waits, and each step saves its result to disk. Running the
script again continues where it stopped.

Usage: python3 -I collect.py --url http://server:9090 [--series 2500] [--hours 4] [--out ../data/sample]
With --hours above 4, the script lists the series of each sampled group with
/api/v1/series and then reads each chosen series alone, so every query stays small.
Without --url, the script uses the PROMETHEUS_URL variable or http://localhost:9090.
Output in ../data/sample/:
  meta/*.json        buildinfo, flags, TSDB status, metadata and the server's own TSDB metrics
  window.json        the 4 h window and the sampling seed
  counts.json        series per metric name
  target-counts/     series per (job, instance) for each sampled name
  plan.json          window and sampled groups
  groups/*.json      raw series of each sampled (metric, job, instance)
  up-cadvisor.json   scrape timestamps (up series) of the cAdvisor targets
"""
import argparse, hashlib, json, os, random, sys, time, urllib.error, urllib.parse, urllib.request

BASE = os.environ.get("PROMETHEUS_URL", "http://localhost:9090").rstrip("/") + "/api/v1/"
BLOCK_MS = 2 * 3600 * 1000
CADVISOR_JOB = "lsd-cadvisor-exporter"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def call(path, params=None, attempts=8):
    data = urllib.parse.urlencode(params or {}).encode() if params is not None else None
    wait = 2
    for k in range(attempts):
        try:
            with urllib.request.urlopen(BASE + path, data, timeout=60) as r:
                out = json.load(r)
            if out.get("status") != "success":
                raise RuntimeError(out)
            return out["data"]
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            log(f"{path} failed ({e}); retrying in {wait}s ({k + 1}/{attempts})")
            time.sleep(wait)
            wait = min(wait * 2, 60)
    raise SystemExit(f"gave up on {path}: is the network down? Run again to continue.")


def cached(path, func):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    data = func()
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)
    return data


def query(q, t=None):
    p = {"query": q, "timeout": "20s"}
    if t is not None:
        p["time"] = f"{t / 1000:.3f}"
    return call("query", p)


def own_metrics(attempts=8):
    """Reads the server's own /metrics page and keeps the TSDB numbers."""
    names = ("process_start_time_seconds", "prometheus_tsdb_compaction_chunk_samples_sum",
             "prometheus_tsdb_compaction_chunk_samples_count", "prometheus_tsdb_compaction_chunk_size_bytes_sum",
             "prometheus_tsdb_compaction_chunk_size_bytes_count", "prometheus_tsdb_head_chunks",
             "prometheus_tsdb_head_series", 'prometheus_tsdb_head_samples_appended_total{type="float"}',
             "prometheus_tsdb_storage_blocks_bytes", "prometheus_tsdb_retention_limit_bytes")
    wait = 2
    for k in range(attempts):
        try:
            with urllib.request.urlopen(BASE.replace("api/v1/", "metrics"), timeout=60) as r:
                text = r.read().decode()
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            log(f"/metrics failed ({e}); retrying in {wait}s ({k + 1}/{attempts})")
            time.sleep(wait)
            wait = min(wait * 2, 60)
    else:
        raise SystemExit("gave up on /metrics: is the network down? Run again to continue.")
    out = {"read_at": time.time()}
    for line in text.splitlines():
        parts = line.rsplit(" ", 1)
        if len(parts) == 2 and parts[0] in names:
            out[parts[0]] = float(parts[1])
    return out


def selector(name, job, inst):
    m = [f"__name__={json.dumps(name)}", f"job={json.dumps(job)}", f"instance={json.dumps(inst)}"]
    return "{" + ",".join(m) + "}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="Prometheus address, for example http://server:9090")
    ap.add_argument("--series", type=int, default=2500)
    ap.add_argument("--hours", type=int, default=4, help="window length in hours, a multiple of 2")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "sample"))
    ap.add_argument("--max-group", type=int, default=3000, help="skip groups larger than this")
    a = ap.parse_args()
    if a.url:
        global BASE
        BASE = a.url.rstrip("/") + "/api/v1/"
    out = os.path.abspath(a.out)
    for d in ("meta", "groups", "target-counts"):
        os.makedirs(os.path.join(out, d), exist_ok=True)

    # 1. Metadata and the server's own TSDB metrics (for the real bytes per sample).
    for name, path in [("buildinfo", "status/buildinfo"), ("flags", "status/flags"),
                       ("runtimeinfo", "status/runtimeinfo"), ("tsdb", "status/tsdb"),
                       ("metadata", "metadata")]:
        cached(os.path.join(out, "meta", name + ".json"), lambda p=path: call(p))
    # The server does not scrape itself, so the script reads its /metrics page.
    # The compaction counters add up everything since the process started.
    cached(os.path.join(out, "meta", "tsdb-metrics.json"), own_metrics)

    # 2. A 4 h window aligned to 2 h blocks, ending 2 h before the last block boundary.
    def make_window():
        now = int(time.time() * 1000)
        end = (now // BLOCK_MS) * BLOCK_MS - BLOCK_MS
        return {"start_ms": end - a.hours // 2 * BLOCK_MS, "end_ms": end, "target_series": a.series, "seed": 17}
    window = cached(os.path.join(out, "window.json"), make_window)
    end = window["end_ms"]
    log("window", time.strftime("%Y-%m-%d %H:%M", time.gmtime(window["start_ms"] / 1000)), "to",
        time.strftime("%H:%M UTC", time.gmtime(end / 1000)))

    # 3. Series per metric name, at the end of the window.
    counts = cached(os.path.join(out, "counts.json"),
                    lambda: query('count by (__name__) ({__name__=~".+"})', end))
    by_name = {r["metric"]["__name__"]: int(r["value"][1]) for r in counts["result"]}
    total = sum(by_name.values())
    log(len(by_name), "names,", total, "series")

    # 4. Sampling. The fixed seed makes the draw repeatable for the same counts.
    rnd = random.Random(window["seed"])
    names = sorted(by_name)
    weights = [by_name[n] for n in names]
    drawn_names = rnd.choices(names, weights=weights, k=a.series)

    def targets(name):
        h = hashlib.sha1(name.encode()).hexdigest()[:16]
        return cached(os.path.join(out, "target-counts", h + ".json"),
                      lambda: query(f"count by (job, instance) ({{__name__={json.dumps(name)}}})", end))

    requests = {}  # (metric, job, inst) -> number of series to draw from the group
    skipped = 0
    for i, name in enumerate(drawn_names):
        if i % 200 == 0:
            log(f"sampling {i}/{a.series}")
        res = targets(name)["result"]
        if not res:
            continue
        groups = [(r["metric"].get("job", ""), r["metric"].get("instance", ""), int(r["value"][1])) for r in res]
        job, inst, n = rnd.choices(groups, weights=[g[2] for g in groups], k=1)[0]
        if n > a.max_group:
            skipped += 1
            continue
        key = (name, job, inst)
        requests[key] = requests.get(key, 0) + 1
        time.sleep(0.02)
    cached(os.path.join(out, "plan.json"), lambda: {
        "window": window, "skipped_large_groups": skipped,
        "groups": [{"metric": k[0], "job": k[1], "instance": k[2], "series": v} for k, v in sorted(requests.items())]})
    log(len(requests), "groups,", sum(requests.values()), "series requested,", skipped, "skipped")

    # 5. Raw samples of each group. Only the drawn series are kept.
    done = 0
    for (name, job, inst), k in sorted(requests.items()):
        h = hashlib.sha1(f"{name}\x00{job}\x00{inst}".encode()).hexdigest()[:20]
        path = os.path.join(out, "groups", h + ".json")

        def download():
            if a.hours <= 4:
                res = query(selector(name, job, inst) + "[4h]", end)["result"]
                res.sort(key=lambda s: json.dumps(s["metric"], sort_keys=True))
                r2 = random.Random(h)
                chosen = r2.sample(res, min(k, len(res)))
            else:
                # List the group's series (labels only), draw k of them and read
                # each one alone, so that no query returns a whole group.
                listed = call("series", {"match[]": selector(name, job, inst), "start": f"{window['start_ms'] / 1000:.3f}",
                                         "end": f"{end / 1000:.3f}"})
                listed.sort(key=lambda m: json.dumps(m, sort_keys=True))
                r2 = random.Random(h)
                chosen = []
                for m in r2.sample(listed, min(k, len(listed))):
                    sel = "{" + ",".join(f"{lk}={json.dumps(lv)}" for lk, lv in sorted(m.items())) + "}"
                    got = query(f"{sel}[{a.hours}h]", end)["result"]
                    if got:
                        chosen.append(got[0])
                    time.sleep(0.05)
                res = listed
            series = []
            for s in chosen:
                series.append({"labels": s["metric"],
                               "t": [round(float(t) * 1000) for t, _ in s["values"]],
                               "v": [v for _, v in s["values"]]})
            time.sleep(0.05)
            return {"metric": name, "job": job, "instance": inst, "group_size": len(res), "series": series}
        cached(path, download)
        done += 1
        if done % 100 == 0:
            log(f"groups {done}/{len(requests)}")

    # 6. Scrape timestamps of the cAdvisor targets (to simulate honor_timestamps: false).
    cached(os.path.join(out, "up-cadvisor.json"),
           lambda: query(f'up{{job="{CADVISOR_JOB}"}}[{a.hours}h]', end))
    log("collection finished in", out)


if __name__ == "__main__":
    sys.exit(main())
