"""Page-latency measurement against the local app (localhost only).
Anonymous public pages record engagement events, as for a real visitor; all
measurement traffic uses ONE fixed visitor id so its events can be identified
(and excluded from analytics) afterwards.

  python tools/dev/perf_pages.py OUT.json VISITOR_ID
"""
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = "http://127.0.0.1:8000"
out_path, visitor = sys.argv[1], sys.argv[2]
PAGES = ["/healthz", "/login", "/", "/orders", "/orders?q=GO", "/districts", "/timeline", "/my-area"]


def pct(xs, p):
    xs = sorted(xs)
    return xs[max(0, int(round(p / 100 * len(xs))) - 1)]


def run_seq(client, path, n):
    client.get(path)  # warm-up
    ts, codes = [], set()
    for _ in range(n):
        t = time.perf_counter()
        r = client.get(path)
        ts.append((time.perf_counter() - t) * 1000)
        codes.add(r.status_code)
    return {"n": n, "status": sorted(codes), "p50_ms": round(statistics.median(ts), 1),
            "p95_ms": round(pct(ts, 95), 1), "max_ms": round(max(ts), 1)}


def run_conc(path, users, per_user):
    def worker(_):
        with httpx.Client(base_url=BASE, cookies={"thirdeye_visitor_id": visitor}, timeout=30) as c:
            res = []
            for _ in range(per_user):
                t = time.perf_counter()
                r = c.get(path)
                res.append(((time.perf_counter() - t) * 1000, r.status_code))
            return res
    t0 = time.perf_counter()
    with ThreadPoolExecutor(users) as ex:
        results = [x for chunk in ex.map(worker, range(users)) for x in chunk]
    wall = time.perf_counter() - t0
    ts = [r[0] for r in results]
    return {"users": users, "requests": len(ts), "status": sorted({r[1] for r in results}),
            "p50_ms": round(statistics.median(ts), 1), "p95_ms": round(pct(ts, 95), 1),
            "max_ms": round(max(ts), 1), "throughput_rps": round(len(ts) / wall, 1)}


report = {"sequential": {}, "concurrent": {}}
with httpx.Client(base_url=BASE, cookies={"thirdeye_visitor_id": visitor}, timeout=30, follow_redirects=False) as c:
    for p in PAGES:
        report["sequential"][p] = run_seq(c, p, 50)
for users in (5, 20):
    report["concurrent"][f"/orders x{users}"] = run_conc("/orders", users, 10)
    report["concurrent"][f"/ x{users}"] = run_conc("/", users, 10)
json.dump(report, open(out_path, "w"), indent=1)
print(json.dumps(report, indent=1))
