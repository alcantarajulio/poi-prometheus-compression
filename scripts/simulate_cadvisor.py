"""Simulates honor_timestamps: false for the cAdvisor series in the sample.

With honor_timestamps: true (the LSD configuration), Prometheus stores the
timestamp that cAdvisor exposes and drops the sample when that timestamp has
not changed since the previous scrape. With false, each scrape stores the
exposed value with the scrape's own timestamp, already aligned by the scrape
loop (2 ms tolerance, scrape/scrape.go in v2.45).

The simulation uses the timestamps of the up series of each cAdvisor target as
the scrape times. For each scrape s, the stored value is the one of the last
original sample with timestamp <= s, which was the exposed value at that time.
A simulated series ends at its last original sample plus the largest gap seen
in the series.

Usage: python3 -I simulate_cadvisor.py [--sample ../data/sample] [--out ../data/sample-cadvisor-aligned]
The output holds two versions of the same cAdvisor groups: groups/ (simulated)
and, in ../data/sample-cadvisor-original/, the original groups, for comparison.
"""
import argparse, bisect, glob, json, os, shutil

CADVISOR_JOB = "lsd-cadvisor-exporter"


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default=os.path.join(here, "..", "data", "sample"))
    ap.add_argument("--out", default=os.path.join(here, "..", "data", "sample-cadvisor-aligned"))
    ap.add_argument("--original", default=os.path.join(here, "..", "data", "sample-cadvisor-original"))
    a = ap.parse_args()

    up = json.load(open(os.path.join(a.sample, "up-cadvisor.json")))
    scrapes = {}
    for s in up["result"]:
        scrapes[s["metric"].get("instance", "")] = [round(float(t) * 1000) for t, _ in s["values"]]

    for d in (a.out, a.original):
        if os.path.exists(d):
            shutil.rmtree(d)
        os.makedirs(os.path.join(d, "groups"))
        shutil.copy(os.path.join(a.sample, "window.json"), d)
        shutil.copytree(os.path.join(a.sample, "meta"), os.path.join(d, "meta"))

    n_groups = n_series = before = after = without_up = 0
    for path in sorted(glob.glob(os.path.join(a.sample, "groups", "*.json"))):
        g = json.load(open(path))
        if g["job"] != CADVISOR_JOB:
            continue
        shutil.copy(path, os.path.join(a.original, "groups"))
        cs = scrapes.get(g["instance"])
        if not cs:
            without_up += 1
            continue
        new = dict(g, series=[])
        for s in g["series"]:
            t, v = s["t"], s["v"]
            # After the last original sample, the series stays exposed only while the
            # gap does not exceed the largest gap seen in it. After that, the
            # container has probably gone away and Prometheus would store a staleness marker.
            largest = max((b - a for a, b in zip(t, t[1:])), default=0)
            nt, nv = [], []
            for c in cs:
                i = bisect.bisect_right(t, c) - 1
                if i >= 0 and c <= t[-1] + largest:
                    nt.append(c)
                    nv.append(v[i])
            new["series"].append({"labels": s["labels"], "t": nt, "v": nv})
            before += len(t)
            after += len(nt)
            n_series += 1
        n_groups += 1
        json.dump(new, open(os.path.join(a.out, "groups", os.path.basename(path)), "w"))
    print(f"{n_groups} groups and {n_series} cAdvisor series; samples {before} -> {after}; "
          f"groups without an up series: {without_up}")


if __name__ == "__main__":
    main()
