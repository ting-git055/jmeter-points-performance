# -*- coding: utf-8 -*-
"""Analyze JMeter JTL files and write results/perf_summary.json + .csv."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEVELS = [10, 25, 50, 100, 200, 300]


def percentile(values: list[int], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    k = (len(ordered) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def analyze_jtl(path: Path, threads: int, mode: str) -> dict | None:
    if not path.exists():
        print(f"missing {path}, skip")
        return None
    count = 0
    errors = 0
    elapsed: list[int] = []
    start = None
    end = None
    error_messages: Counter = Counter()
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            try:
                ts = int(row["timeStamp"])
                elapsed_ms = int(float(row["elapsed"]))
            except (KeyError, ValueError):
                continue
            count += 1
            elapsed.append(elapsed_ms)
            start = ts if start is None else min(start, ts)
            finish = ts + elapsed_ms
            end = finish if end is None else max(end, finish)
            if row.get("success", "").lower() != "true":
                errors += 1
                message = row.get("failureMessage") or row.get("responseMessage") or row.get("responseCode") or "unknown"
                error_messages[message[:160]] += 1
    if not count or start is None or end is None:
        return None
    span = max((end - start) / 1000.0, 0.001)
    return {
        "mode": mode,
        "threads": threads,
        "requests": count,
        "seconds": round(span, 1),
        "tps": round(count / span, 1),
        "avg_ms": round(sum(elapsed) / count, 1),
        "p90_ms": round(percentile(elapsed, 0.90), 1),
        "p95_ms": round(percentile(elapsed, 0.95), 1),
        "p99_ms": round(percentile(elapsed, 0.99), 1),
        "max_ms": max(elapsed),
        "errors": errors,
        "error_rate": round(errors / count * 100, 2),
        "top_errors": [{"message": message, "count": times} for message, times in error_messages.most_common(3)],
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Analyze JTL files into JSON/CSV summary")
    parser.add_argument("--results-dir", default=str(ROOT / "results"))
    parser.add_argument("--levels", default=",".join(str(level) for level in DEFAULT_LEVELS))
    args = parser.parse_args(argv)

    results_dir = Path(args.results_dir)
    jtl_dir = results_dir / "jtl"
    levels = [int(part) for part in args.levels.split(",") if part.strip()]
    data = {
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "scenario": "POST /api/login + GET /api/points",
        "levels": levels,
        "baseline": [],
        "optimized": [],
    }

    manifest_path = results_dir / "run_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key in ("ramp_seconds", "duration_seconds", "host", "port", "jmeter_home"):
            if key in manifest:
                data[key] = manifest[key]

    for mode in ("baseline", "optimized"):
        for threads in levels:
            result = analyze_jtl(jtl_dir / f"{mode}_{threads}.jtl", threads, mode)
            if result:
                data[mode].append(result)
                print(
                    f"{mode:9s} {threads:4d} 线程  "
                    f"TPS {result['tps']:8.1f}  平均 {result['avg_ms']:8.1f}ms  "
                    f"P90 {result['p90_ms']:8.1f}ms  错误率 {result['error_rate']:6.2f}%"
                )

    json_path = results_dir / "perf_summary.json"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = results_dir / "perf_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "mode",
                "threads",
                "requests",
                "seconds",
                "tps",
                "avg_ms",
                "p90_ms",
                "p95_ms",
                "p99_ms",
                "max_ms",
                "errors",
                "error_rate_percent",
            ]
        )
        for mode in ("baseline", "optimized"):
            for row in data[mode]:
                writer.writerow(
                    [
                        row["mode"],
                        row["threads"],
                        row["requests"],
                        row["seconds"],
                        row["tps"],
                        row["avg_ms"],
                        row["p90_ms"],
                        row["p95_ms"],
                        row["p99_ms"],
                        row["max_ms"],
                        row["errors"],
                        row["error_rate"],
                    ]
                )
    print(f"saved {json_path}")
    print(f"saved {csv_path}")


if __name__ == "__main__":
    main()
