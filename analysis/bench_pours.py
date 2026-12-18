"""Figures and summary for the Laminar bench pours (Cal Hacks 13.0, Oct 23-24 2026).

The logs come from pour_guide.py in hand mode: a person poured dyed water from a syringe
while the side camera read the column level at ~37 Hz and the guide computed the speed
command the arm would have received. They test the vision loop and its safety checks,
not the arm. Logs stop at the STOP or ABORT command, so they do not show where the level
settled afterwards.

Run: python3 bench_pours.py  ->  ../figures/bench_fill.pdf, ../figures/bench_outcomes.pdf
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

DATA = Path(__file__).resolve().parent.parent / "data" / "bench_pours"
FIG = Path(__file__).resolve().parent.parent / "figures"

plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.linewidth": 0.6,
                     "xtick.major.width": 0.6, "ytick.major.width": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False})


def load_runs(path):
    """Split a .jsonl log into runs: a new run starts when t resets or the column changes."""
    runs, cur = [], []
    for line in open(path):
        if not line.strip():
            continue
        r = json.loads(line)
        if cur and (r["t"] < cur[-1]["t"] or r["col"] != cur[-1]["col"]):
            runs.append(cur)
            cur = []
        cur.append(r)
    runs.append(cur)
    return runs


# pour1.jsonl holds nine appended runs; pour1_run3.jsonl duplicates the third, so it is skipped.
runs = load_runs(DATA / "pour1.jsonl") + load_runs(DATA / "pour2.jsonl")


def outcome(run):
    last = run[-1]
    if last["phase"] == "stop":
        return "target reached"
    reason = last["reason"]
    if "overflow" in reason:
        return "overflow"
    if "filling instead" in reason or "should be empty" in reason:
        return "wrong column"
    if "not rising" in reason:
        return "stream missed column"
    if "lost the column" in reason:
        return "camera occluded"
    return reason


rows = []
for i, run in enumerate(runs):
    last = run[-1]
    rows.append(dict(run=i + 1, column=run[0]["col"], duration_s=round(last["t"], 2),
                     n=len(run), rate_hz=round(len(run) / max(last["t"], 1e-6), 1),
                     fill_at_end=round(last["fill"], 3), outcome=outcome(run),
                     reason=last["reason"]))

with open(DATA / "summary.json", "w") as f:
    json.dump(rows, f, indent=2)
for r in rows:
    print(f"run {r['run']:2d}  col {r['column']}  {r['duration_s']:5.1f} s  {r['rate_hz']:4.1f} Hz  "
          f"fill {r['fill_at_end']:5.3f}  {r['outcome']}")

# --- Figure 1: fill vs time for runs that reached the target, and the overflow ---
fig, ax = plt.subplots(figsize=(3.5, 2.3), constrained_layout=True)
ok = [(r, run) for r, run in zip(rows, runs) if r["outcome"] in ("target reached", "overflow")]
greys = ["#1f4e79", "#2e75b6", "#5b9bd5", "#9dc3e6"]
gi = 0
for r, run in ok:
    t = [p["t"] for p in run]
    fill = [100 * p["fill"] for p in run]
    if r["outcome"] == "overflow":
        ax.plot(t, fill, color="#c00000", lw=1.0, label=f"run {r['run']}: overflow abort")
    else:
        ax.plot(t, fill, color=greys[gi % 4], lw=0.9, label=f"run {r['run']}: stop")
        gi += 1
    ax.plot(t[-1], fill[-1], "o", ms=2.5, color=ax.lines[-1].get_color())
ax.axhline(100, color="k", lw=0.6)
ax.axhline(105, color="k", lw=0.5, ls="--")
ax.text(0.2, 96.5, "target", fontsize=7, va="top")
ax.text(0.2, 106.5, "overflow limit (+5%)", fontsize=7)
ax.set_xlabel("time (s)")
ax.set_ylabel("column fill (% of target)")
ax.set_ylim(0, 115)
ax.set_xlim(0, 20)
ax.legend(fontsize=6, frameon=False, loc="lower right")
fig.savefig(FIG / "bench_fill.pdf")
fig.savefig(FIG / "bench_fill.png", dpi=300)

# --- Figure 2: outcome counts ---
order = ["target reached", "overflow", "wrong column", "stream missed column", "camera occluded"]
counts = [sum(r["outcome"] == o for r in rows) for o in order]
fig, ax = plt.subplots(figsize=(3.5, 1.7), constrained_layout=True)
colors = ["#2e75b6", "#c00000", "#7f7f7f", "#7f7f7f", "#7f7f7f"]
ax.barh(order[::-1], counts[::-1], color=colors[::-1], height=0.6)
for y, c in enumerate(counts[::-1]):
    ax.text(c + 0.05, y, str(c), va="center", fontsize=7)
ax.set_xlabel(f"runs (n = {len(rows)})")
ax.set_xlim(0, max(counts) + 1)
ax.tick_params(axis="y", length=0)
fig.savefig(FIG / "bench_outcomes.pdf")
fig.savefig(FIG / "bench_outcomes.png", dpi=300)
