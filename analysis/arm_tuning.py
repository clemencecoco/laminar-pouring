"""Joint tracking before and after motion tuning on the reBot B601-RS (Cal Hacks, Oct 24 2026).

Data: Tiger Data export in ../data/robot (arm_trace at 100 Hz per joint, lw_arm_tuning summary).
Same pour path (B2b) run twice: baseline, then with the retimed trajectory.

Run: python3 arm_tuning.py  ->  ../figures/arm_tuning.pdf
"""
import csv
from datetime import datetime
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
TIGER = ROOT / "data" / "robot"
plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.linewidth": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False})

RUNS = {"baseline": "run-20261024-184019-3cb7", "tuned": "run-20261024-184344-84be"}
COLORS = {"baseline": "#a6a6a6", "tuned": "#1f4e79"}


def load_trace(run_id, joint):
    t, err = [], []
    with open(TIGER / f"trace_{run_id}.csv") as f:
        for r in csv.DictReader(f):
            if int(r["joint"]) == joint and r["err_deg"]:
                t.append(datetime.fromisoformat(r["ts"]).timestamp())
                err.append(float(r["err_deg"]))
    t = np.array(t)
    return t - t[0], np.array(err)


tuning = {}
with open(TIGER / "arm_tuning.csv") as f:
    for r in csv.DictReader(f):
        tuning[(int(r["joint"]), r["metric"])] = (float(r["baseline"]), float(r["improved"]))

fig, (ax0, ax1) = plt.subplots(1, 2, figsize=(7.0, 2.2), constrained_layout=True,
                               gridspec_kw={"width_ratios": [1.6, 1]})
for name, rid in RUNS.items():
    t, e = load_trace(rid, 2)
    ax0.plot(t, e, color=COLORS[name], lw=0.6,
             label=f"{name}: RMS {np.sqrt(np.mean(e ** 2)):.2f}$^\\circ$")
ax0.set_xlabel("time (s)")
ax0.set_ylabel("J2 tracking error (deg)")
ax0.legend(fontsize=6.5, frameon=False, loc="lower right")

joints = range(1, 7)
x = np.arange(len(joints))
for k, (name, off) in enumerate((("baseline", -0.2), ("tuned", 0.2))):
    vals = [tuning[(j, "peak_acc")][k] for j in joints]
    ax1.bar(x + off, vals, width=0.4, color=COLORS[name], label=name)
ax1.set_xticks(x)
ax1.set_xticklabels([f"J{j}" for j in joints])
ax1.set_ylabel(r"peak acceleration (deg/s$^2$)")
ax1.legend(fontsize=6.5, frameon=False)
fig.savefig(ROOT / "figures" / "arm_tuning.pdf")
fig.savefig(ROOT / "figures" / "arm_tuning.png", dpi=300)

for j in joints:
    b, a = tuning[(j, "rms_error")]
    pb, pa = tuning[(j, "peak_acc")]
    print(f"J{j}: RMS error {b:.2f} -> {a:.2f} deg, peak acc {pb:.0f} -> {pa:.0f} deg/s^2 "
          f"({100 * (pa - pb) / pb:+.0f}%)")
