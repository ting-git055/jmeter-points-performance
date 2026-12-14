# -*- coding: utf-8 -*-
"""Run the 6-level JMeter benchmark for baseline and optimized SUT modes.

Prerequisites:
    * MySQL 8 is running and the database has been seeded with db/init_db.py.
    * Apache JMeter 5.6.x is installed; pass --jmeter-home or set JMETER_HOME.

Example:
    python scripts/run_benchmark.py --jmeter-home D:/dsh_lab/apache-jmeter-5.6.3

The SUT is restarted before every level so that connection pool state and
TIME_WAIT / accept queue effects do not leak between levels. Raw JTL and log
files go to results/jtl and results/logs (both are gitignored).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEVELS = "10,25,50,100,200,300"


def parse_levels(value: str) -> list[int]:
    levels = []
    for part in value.split(","):
        part = part.strip()
        if part:
            levels.append(int(part))
    if not levels:
        raise argparse.ArgumentTypeError("至少需要一个并发档位")
    return levels


def check_db() -> None:
    conn = pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3307")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "vip_member"),
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM members")
            members = cur.fetchone()[0]
    finally:
        conn.close()
    if members == 0:
        raise RuntimeError("members 表为空，请先执行 python db/init_db.py")
    print(f"MySQL ok, members={members}")


def wait_health(host: str, port: int, proc: subprocess.Popen, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    url = f"http://{host}:{port}/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"app exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                data = json.loads(response.read().decode("utf-8"))
                if data.get("code") == 0:
                    return data.get("data", {})
        except Exception:
            pass
        time.sleep(0.2)
    raise TimeoutError(f"app did not become healthy at {url}")


def jmeter_command(jmeter_home: Path, jmx: Path, jtl: Path, jlog: Path, args, host: str, port: int, csv_path: Path):
    common = [
        "-n",
        "-t", str(jmx),
        "-Jhost=" + host,
        "-Jport=" + str(port),
        "-Jthreads=" + str(args.threads),
        "-Jramp=" + str(args.ramp),
        "-Jdur=" + str(args.duration),
        "-Jcsv=" + str(csv_path),
        "-Jjmeter.save.saveservice.output_format=csv",
        "-l", str(jtl),
        "-j", str(jlog),
    ]
    if os.name == "nt":
        return ["cmd", "/c", str(jmeter_home / "bin" / "jmeter.bat"), *common]
    return [str(jmeter_home / "bin" / "jmeter"), *common]


def run_one(args, jmeter_home: Path, jmx: Path, csv_path: Path, mode: str, threads: int) -> dict:
    results_dir = Path(args.results_dir)
    jtl_dir = results_dir / "jtl"
    log_dir = results_dir / "logs"
    jtl_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    jtl = jtl_dir / f"{mode}_{threads}.jtl"
    jlog = log_dir / f"jmeter_{mode}_{threads}.log"
    app_log = log_dir / f"app_{mode}_{threads}.log"
    for path in (jtl, jlog, app_log):
        if path.exists():
            path.unlink()

    env = os.environ.copy()
    env["SUT_MODE"] = mode

    app_out = open(app_log, "wb")
    app_proc = subprocess.Popen(
        [sys.executable, str(ROOT / "sut" / "app.py"), str(args.port)],
        cwd=str(ROOT),
        env=env,
        stdout=app_out,
        stderr=subprocess.STDOUT,
    )
    started = time.time()
    try:
        health = wait_health(args.host, args.port, app_proc)
        if health.get("mode") != mode:
            raise RuntimeError(f"health mode mismatch: expected {mode}, got {health}")
        print(f"  app ready [{mode}] threads={threads} health={health}")

        cmd = jmeter_command(jmeter_home, jmx, jtl, jlog, args, args.host, args.port, csv_path)
        with open(jlog, "wb") as jm_out:
            completed = subprocess.run(
                cmd,
                cwd=str(jmeter_home / "bin"),
                stdout=jm_out,
                stderr=subprocess.STDOUT,
                timeout=args.duration + 180,
            )
        if completed.returncode != 0:
            raise RuntimeError(f"JMeter failed with exit code {completed.returncode}; see {jlog}")
        if not jtl.exists() or jtl.stat().st_size == 0:
            raise RuntimeError(f"JTL not produced: {jtl}")
        print(f"  done [{mode}] threads={threads} in {time.time() - started:.1f}s")
        return {
            "mode": mode,
            "threads": threads,
            "jtl": str(jtl.relative_to(results_dir)),
            "jtl_bytes": jtl.stat().st_size,
            "jmeter_log": str(jlog.relative_to(results_dir)),
            "app_log": str(app_log.relative_to(results_dir)),
        }
    finally:
        if app_proc.poll() is None:
            app_proc.terminate()
            try:
                app_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app_proc.kill()
                app_proc.wait(timeout=5)
        app_out.close()
        # Let the OS release the listening socket before the next start.
        time.sleep(0.5)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Run JMeter baseline / optimized benchmark")
    parser.add_argument("--jmeter-home", default=os.getenv("JMETER_HOME", ""))
    parser.add_argument("--levels", default=DEFAULT_LEVELS)
    parser.add_argument("--modes", default="baseline,optimized")
    parser.add_argument("--ramp", type=int, default=5)
    parser.add_argument("--duration", type=int, default=30)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--results-dir", default=str(ROOT / "results"))
    args = parser.parse_args(argv)

    args.levels = parse_levels(args.levels)
    args.modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    for mode in args.modes:
        if mode not in ("baseline", "optimized"):
            parser.error(f"unknown mode: {mode}")

    if not args.jmeter_home:
        parser.error("--jmeter-home 或环境变量 JMETER_HOME 必须指向 JMeter 安装目录")
    jmeter_home = Path(args.jmeter_home).resolve()
    if not (jmeter_home / "bin" / ("jmeter.bat" if os.name == "nt" else "jmeter")).exists():
        parser.error(f"找不到 JMeter 可执行文件：{jmeter_home}")

    jmx = ROOT / "jmeter" / "points-api.jmx"
    csv_path = ROOT / "jmeter" / "accounts.csv"
    if not jmx.exists():
        parser.error(f"找不到 JMX：{jmx}")
    if not csv_path.exists():
        parser.error(f"找不到账号 CSV：{csv_path}，请先执行 python db/init_db.py")

    check_db()
    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    started_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    manifest = {
        "started_at": started_at,
        "host": args.host,
        "port": args.port,
        "jmeter_home": str(jmeter_home),
        "levels": args.levels,
        "ramp_seconds": args.ramp,
        "duration_seconds": args.duration,
        "modes": args.modes,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "runs": [],
    }
    print(f"benchmark start: modes={args.modes} levels={args.levels} ramp={args.ramp}s duration={args.duration}s")
    for mode in args.modes:
        for threads in args.levels:
            args.threads = threads
            print(f"[{mode}] {threads} threads")
            manifest["runs"].append(run_one(args, jmeter_home, jmx, csv_path, mode, threads))

    manifest["finished_at"] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    manifest_path = results_dir / "run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"benchmark complete; manifest: {manifest_path}")
    print("next: python scripts/analyze.py")
    print("      python scripts/make_charts.py")


if __name__ == "__main__":
    main()
