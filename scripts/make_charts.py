# -*- coding: utf-8 -*-
"""Create comparison charts from results/perf_summary.json."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parent.parent
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

COLORS = {"baseline": "#d9822b", "optimized": "#146c43"}
LABELS = {
    "baseline": "优化前：每请求新建连接（队列 128）",
    "optimized": "优化后：连接池 24（队列 128）",
}
SUBPLOT_TITLES = {
    "tps": "TPS 随并发变化",
    "latency": "平均响应时间随并发变化",
    "errors": "错误率随并发变化",
}


def load_summary(results_dir: Path) -> dict:
    path = results_dir / "perf_summary.json"
    if not path.exists():
        raise SystemExit(f"找不到 {path}，请先运行 scripts/analyze.py")
    return json.loads(path.read_text(encoding="utf-8"))


def plot_series(ax, summary: dict, metric: str, title: str, show_legend: bool = True):
    for mode in ("baseline", "optimized"):
        rows = summary.get(mode, [])
        if metric != "errors":
            rows = [row for row in rows if row["error_rate"] <= 5.0]
        if not rows:
            continue
        xs = [row["threads"] for row in rows]
        if metric == "tps":
            ys = [row["tps"] for row in rows]
        elif metric == "latency":
            ys = [row["avg_ms"] for row in rows]
        else:
            ys = [row["error_rate"] for row in rows]
        ax.plot(
            xs,
            ys,
            marker="o",
            markersize=5,
            linewidth=2.2,
            color=COLORS[mode],
            label=LABELS[mode],
        )
        for x, y in zip(xs, ys):
            if metric == "errors":
                ax.annotate(f"{y:.1f}%", (x, y), textcoords="offset points", xytext=(0, 8), ha="center", fontsize=8)
            elif mode == "optimized":
                ax.annotate(f"{y:.0f}", (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8, color=COLORS[mode])

    ax.set_title(title, fontsize=12, fontweight="bold", pad=10)
    ax.set_xlabel("并发线程数")
    ax.grid(True, linestyle="--", linewidth=0.7, alpha=0.35)
    ax.set_xticks([10, 25, 50, 100, 200, 300])
    if metric == "latency":
        ax.set_yscale("log")
        ax.set_ylabel("平均响应时间 (ms，对数坐标)")
    elif metric == "tps":
        ax.set_ylabel("TPS")
    else:
        ax.set_ylabel("错误率 (%)")
        ax.set_ylim(-3, 103)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:.0f}%"))
    if show_legend:
        ax.legend(fontsize=8, loc="best", frameon=False)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Generate performance comparison charts")
    parser.add_argument("--results-dir", default=str(ROOT / "results"))
    args = parser.parse_args(argv)
    results_dir = Path(args.results_dir)
    summary = load_summary(results_dir)
    chart_dir = results_dir / "charts"
    chart_dir.mkdir(parents=True, exist_ok=True)

    # Three standalone charts.
    for metric in ("tps", "latency", "errors"):
        fig, ax = plt.subplots(figsize=(9, 5.4))
        plot_series(ax, summary, metric, SUBPLOT_TITLES[metric])
        if metric != "errors":
            fig.text(
                0.5,
                0.015,
                "注：错误率超过 5% 的档位不纳入 TPS / 响应时间曲线；完整结果见 perf_summary.csv。",
                ha="center",
                fontsize=8,
                color="#777777",
            )
        fig.tight_layout(rect=(0, 0.04, 1, 1))
        path = chart_dir / f"{metric}.png"
        fig.savefig(path, dpi=180, facecolor="white")
        plt.close(fig)
        print(f"saved {path}")

    # One combined overview for the README.
    fig, axes = plt.subplots(1, 3, figsize=(17, 5.2))
    for ax, metric in zip(axes, ("tps", "latency", "errors")):
        plot_series(ax, summary, metric, SUBPLOT_TITLES[metric], show_legend=False)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.suptitle(
        "会员积分接口压测：连接池优化前后对比（登录 + 积分查询）",
        fontsize=15,
        fontweight="bold",
        y=0.99,
    )
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.94), ncol=2, frameon=False, fontsize=9)
    fig.text(
        0.5,
        0.015,
        "注：错误率超过 5% 的档位不纳入 TPS / 响应时间曲线；完整结果见 results/perf_summary.csv。",
        ha="center",
        fontsize=8,
        color="#777777",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.88))
    overview = chart_dir / "performance_overview.png"
    fig.savefig(overview, dpi=170, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    print(f"saved {overview}")


if __name__ == "__main__":
    main()
