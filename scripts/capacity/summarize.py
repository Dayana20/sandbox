"""Summarise the capacity sampler's output per marked window.

    python summarize.py samples.txt marks.txt [--json out.json]

marks.txt lines: "<epoch> <name>-start" / "<epoch> <name>-end" (or any single mark).
Windows are the start/end pairs. Reads files only.
"""
import json
import sys
from collections import defaultdict

MIB = 1048576


def load(path):
    host, ctr, pg, psi, proc, disk = [], defaultdict(list), [], [], defaultdict(list), []
    for line in open(path, encoding="utf-8", errors="replace"):
        f = line.split()
        if len(f) < 3:
            continue
        try:
            kind, t = f[0], float(f[1])
            if kind == "host" and len(f) >= 13:
                host.append((t, *map(float, f[2:4]), float(f[4]), float(f[5]), *map(float, f[6:13])))
            elif kind == "ctr" and len(f) >= 10:
                ctr[f[2]].append((t, *[float(x) if x != "max" else 0.0 for x in f[3:10]]))
            elif kind == "pg" and len(f) >= 8:
                pg.append((t, *map(float, f[2:8])))
            elif kind == "psi" and len(f) >= 6:
                psi.append((t, *map(float, f[2:6])))
            elif kind == "proc" and len(f) >= 5:
                proc[f[2]].append((t, float(f[3]), float(f[4])))
            elif kind == "disk" and len(f) >= 4:
                disk.append((t, float(f[2]), float(f[3])))
        except ValueError:
            continue
    return host, ctr, pg, psi, proc, disk


def windows(marks_path):
    starts, out = {}, {}
    for line in open(marks_path, encoding="utf-8"):
        f = line.split()
        if len(f) < 2:
            continue
        t, name = float(f[0]), f[1]
        if name.endswith("-start"):
            starts[name[:-6]] = t
        elif name.endswith("-end") and name[:-4] in starts:
            out[name[:-4]] = (starts[name[:-4]], t)
    return out


def within(rows, a, b):
    return [r for r in rows if a <= r[0] <= b]


def summarise(data, a, b):
    host, ctr, pg, psi, proc, disk = data
    h = within(host, a, b)
    res = {"seconds": round(b - a, 1), "samples": len(h)}
    if len(h) >= 2:
        # host columns: t, memavail_kb, swapused_kb, memtotal_kb, load1, user, sys, idle, iow, steal, rx, tx
        first, last = h[0], h[-1]
        d = [last[i] - first[i] for i in range(5, 10)]
        total = sum(d) or 1.0
        res["cpu_user_pct"] = round(100 * d[0] / total, 1)
        res["cpu_sys_pct"] = round(100 * d[1] / total, 1)
        res["cpu_iowait_pct"] = round(100 * d[3] / total, 1)
        res["cpu_steal_pct"] = round(100 * d[4] / total, 1)
        res["cpu_busy_pct"] = round(100 * (d[0] + d[1]) / total, 1)
        steals = []
        for p, q in zip(h, h[1:]):
            dd = [q[i] - p[i] for i in range(5, 10)]
            s = sum(dd)
            if s > 0:
                steals.append(100 * dd[4] / s)
        res["cpu_steal_pct_max_interval"] = round(max(steals), 1) if steals else None
        res["mem_available_mib_min"] = round(min(r[1] for r in h) / 1024, 1)
        res["mem_available_mib_mean"] = round(sum(r[1] for r in h) / len(h) / 1024, 1)
        res["swap_used_mib_max"] = round(max(r[2] for r in h) / 1024, 1)
        res["swap_used_mib_start_end"] = [round(first[2] / 1024, 1), round(last[2] / 1024, 1)]
        res["load1_max"] = max(r[4] for r in h)
        span = (last[0] - first[0]) or 1.0
        res["net_rx_mib"] = round((last[10] - first[10]) / MIB, 2)
        res["net_tx_mib"] = round((last[11] - first[11]) / MIB, 2)
        res["net_rx_mbit_s"] = round((last[10] - first[10]) * 8 / span / 1e6, 2)
    p = within(psi, a, b)
    if p:
        res["psi_cpu_some_avg10_max"] = max(r[1] for r in p)
        res["psi_mem_some_avg10_max"] = max(r[2] for r in p)
        res["psi_io_some_avg10_max"] = max(r[4] for r in p)
    dk = within(disk, a, b)
    if dk:
        res["disk_used_mib_delta"] = round((dk[-1][1] - dk[0][1]) / 1024, 1)
        res["disk_free_gib_min"] = round(min(r[2] for r in dk) / 1048576, 2)
    containers = {}
    for name, rows in ctr.items():
        r = within(rows, a, b)
        if not r:
            continue
        # t, current, anon, swap, cpu_usec, pids, oom, max
        span = (r[-1][0] - r[0][0]) or 1.0
        containers[name.replace("document-storage-", "")] = {
            "mem_current_mib_max": round(max(x[1] for x in r) / MIB, 1),
            "anon_mib_max": round(max(x[2] for x in r) / MIB, 1),
            "swap_mib_max": round(max(x[3] for x in r) / MIB, 1),
            "footprint_mib_max": round(max(x[1] + x[3] for x in r) / MIB, 1),
            "cpu_cores_mean": round((r[-1][4] - r[0][4]) / 1e6 / span, 3),
            "cpu_cores_peak_10s": round(max(((y[4] - x[4]) / 1e6 / max(y[0] - x[0], 0.001))
                                            for x, y in zip(r, r[10:])), 3) if len(r) > 10 else None,
            "pids_max": int(max(x[5] for x in r)),
            "oom_kills_end": int(r[-1][6]),
            "limit_mib": round(r[-1][7] / MIB) if r[-1][7] else None,
        }
    res["containers"] = containers
    g = within(pg, a, b)
    if g:
        res["pg_connections_max"] = int(max(x[1] for x in g))
        res["pg_active_max"] = int(max(x[2] for x in g))
        res["pg_waiting_lock_max"] = int(max(x[5] for x in g))
        res["pg_max_connections"] = int(g[0][6])
    for who, rows in proc.items():
        r = within(rows, a, b)
        if r:
            res[f"{who}_rss_mib_max"] = round(max(x[1] for x in r) / 1024, 1)
            res[f"{who}_cpu_seconds"] = round(max(x[2] for x in r) / 100, 1) if who == "load_test" else None
    return res


def main():
    samples, marks = sys.argv[1], sys.argv[2]
    out = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    data, wins = load(samples), windows(marks)
    result = {name: summarise(data, a, b) for name, (a, b) in wins.items()}
    text = json.dumps(result, indent=1)
    if out:
        open(out, "w", encoding="utf-8").write(text)
    print(text)


if __name__ == "__main__":
    main()
