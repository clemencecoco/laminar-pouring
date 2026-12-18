"""Turn the Tiger Data logs into numbers we can use: pitch metrics, pour tuning, Mana import.

Reads the team's Tiger (TimescaleDB) service, read-only. Nothing is written.

    pip install "psycopg[binary]"
    export TIGER_DATABASE_URL="postgres://tsdbadmin:...@....tsdb.cloud.timescale.com:5432/tsdb?sslmode=require"
    python tiger_insights.py                    # last 24 h -> prints a report, writes tiger_insights.json
    python tiger_insights.py --hours 3
    python tiger_insights.py --discover         # list event types + one example payload each

What it computes
  runs           one row per finished run (status, duration) from the `runs` view
  pours          per run: final mL, max tilt, pour seconds, mean flow (from pour_1s / pour_samples)
  settle lag     per run: seconds from the start of tilt-back to the level stopping
                 -> this is `lag_s` in sense/pour_guide.py, the number that controls overshoot
  camera noise   mL standard deviation while nothing is pouring (flow ~ 0, tilt low)
                 -> the smallest change the camera can trust
  arm tracking   per joint: mean / max |error| and loop rate (from arm_tracking_1s)
The JSON file can be pasted into the Mana Lab Console ("Import results").
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
from collections import defaultdict


def connect():
    dsn = os.environ.get("TIGER_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set TIGER_DATABASE_URL first (ask the teammate who set up Tiger).")
    import psycopg
    return psycopg.connect(dsn, autocommit=True)


def q(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


# ---------------------------------------------------------------- analysis (pure functions, testable)

def settle_lag(samples: list[dict], settle_frac: float = 0.98) -> float | None:
    """samples: one run's pour_samples ordered by time, each with t (s), tilt, ml.
    Lag = time from the tilt peak (tilt-back starts) until mL reaches settle_frac of its final value."""
    s = [x for x in samples if x.get("t") is not None and x.get("tilt") is not None and x.get("ml") is not None]
    if len(s) < 5:
        return None
    tmax = max(x["tilt"] for x in s)
    # tilt-back starts at the LAST sample still at (about) the maximum tilt
    i_peak = max(i for i, x in enumerate(s) if x["tilt"] >= 0.99 * tmax)
    final = max(x["ml"] for x in s[-5:])              # settled level at the end of the run
    if final <= 0:
        return None
    for x in s[i_peak:]:
        if x["ml"] >= settle_frac * final:
            return round(max(0.0, x["t"] - s[i_peak]["t"]), 3)
    return None


def camera_noise(samples: list[dict], flow_eps: float = 0.02) -> float | None:
    """Std of mL over samples where nothing should be changing (|flow| tiny and tilt below half its max)."""
    s = [x for x in samples if x.get("ml") is not None]
    if not s:
        return None
    tmax = max((x.get("tilt") or 0) for x in s) or 1.0
    # contiguous "still" stretches (before and after the pour are separate levels, so never mix them)
    segs, cur = [], []
    for x in s:
        if abs(x.get("flow") or 0) < flow_eps and (x.get("tilt") or 0) < 0.5 * tmax:
            cur.append(x["ml"])
        elif cur:
            segs.append(cur); cur = []
    if cur:
        segs.append(cur)
    stds = [statistics.pstdev(g) for g in segs if len(g) >= 5]
    return round(statistics.median(stds), 4) if stds else None


def summarize(runs, pour_rows, arm_rows):
    by_run = defaultdict(list)
    for r in pour_rows:
        by_run[r["run_id"]].append(r)
    pours = []
    for run_id, s in by_run.items():
        s.sort(key=lambda x: x["ts"])
        flows = [x["flow"] for x in s if x.get("flow") is not None and x["flow"] > 0.01]
        pours.append({
            "run_id": run_id,
            "final_ml": round(max(x["ml"] for x in s[-5:] if x.get("ml") is not None), 3)
                        if any(x.get("ml") is not None for x in s[-5:]) else None,
            "max_tilt": round(max((x.get("tilt") or 0) for x in s), 2),
            "pour_seconds": round((s[-1]["ts"] - s[0]["ts"]).total_seconds(), 2) if len(s) > 1 else 0,
            "mean_flow_ml_s": round(statistics.mean(flows), 3) if flows else None,
            "settle_lag_s": settle_lag(s),
            "camera_noise_ml": camera_noise(s),
        })
    lags = [p["settle_lag_s"] for p in pours if p["settle_lag_s"] is not None]
    noise = [p["camera_noise_ml"] for p in pours if p["camera_noise_ml"] is not None]
    done = [r for r in runs if (r.get("status") or "").lower() in ("ok", "done", "success", "completed")]
    return {
        "runs": {"total": len(runs), "completed": len(done),
                 "completion_rate": round(len(done) / len(runs), 3) if runs else None,
                 "median_duration_s": round(statistics.median([r["duration_s"] for r in runs
                                            if r.get("duration_s") is not None]), 1)
                 if any(r.get("duration_s") is not None for r in runs) else None},
        "pours": pours,
        "recommended_lag_s": round(statistics.median(lags), 2) if lags else None,
        "camera_noise_ml_median": round(statistics.median(noise), 4) if noise else None,
        "arm_tracking": arm_rows,
    }


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--out", default="tiger_insights.json")
    a = ap.parse_args()
    conn = connect()

    if a.discover:
        for r in q(conn, """SELECT event, count(*) AS n, max(ts) AS last FROM laminar_events
                            GROUP BY event ORDER BY n DESC"""):
            ex = q(conn, "SELECT data FROM laminar_events WHERE event = %s ORDER BY ts DESC LIMIT 1",
                   (r["event"],))
            print(f"{r['event']:<28} n={r['n']:<7} last={r['last']}  example={json.dumps(ex[0]['data'])[:160]}")
        return

    win = (a.hours * 60,)
    runs = q(conn, "SELECT ts, run_id, status, duration_s FROM runs "
                   "WHERE ts > now() - %s * INTERVAL '1 minute' ORDER BY ts", win)
    pour_rows = q(conn, "SELECT ts, run_id, t, tilt, ml, flow, state FROM pour_samples "
                        "WHERE ts > now() - %s * INTERVAL '1 minute' ORDER BY run_id, ts", win)
    arm_rows = q(conn, """SELECT joint, round(avg(mean_abs_err)::numeric, 2)::float AS mean_abs_err_deg,
                                 round(max(max_abs_err)::numeric, 2)::float AS max_abs_err_deg,
                                 round(avg(err_std)::numeric, 2)::float AS err_std_deg,
                                 round(avg(loop_hz)::numeric, 1)::float AS loop_hz
                          FROM arm_tracking_1s WHERE bucket > now() - %s * INTERVAL '1 minute'
                          GROUP BY joint ORDER BY joint""", win)
    out = summarize(runs, pour_rows, arm_rows)
    out["window_hours"] = a.hours

    r = out["runs"]
    print(f"\nRuns (last {a.hours:g} h): {r['total']} total, {r['completed']} completed "
          f"({(r['completion_rate'] or 0):.0%}), median {r['median_duration_s']} s")
    print(f"Pours analysed: {len(out['pours'])}")
    for p in out["pours"][-10:]:
        print(f"  {p['run_id']}: {p['final_ml']} mL, tilt {p['max_tilt']}, flow {p['mean_flow_ml_s']} mL/s, "
              f"lag {p['settle_lag_s']} s, noise {p['camera_noise_ml']} mL")
    print(f"\n-> recommended lag_s for pour_guide: {out['recommended_lag_s']} s")
    print(f"-> camera noise floor: {out['camera_noise_ml_median']} mL "
          f"(changes smaller than ~3x this are not trustworthy)")
    print("\nArm tracking per joint (deg):")
    for j in arm_rows:
        print(f"  J{j['joint']}: mean |err| {j['mean_abs_err_deg']}, max {j['max_abs_err_deg']}, "
              f"std {j['err_std_deg']}, loop {j['loop_hz']} Hz")
    with open(a.out, "w") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"\nSaved {a.out} (paste into Mana's Import, or use for the metrics slide)")


if __name__ == "__main__":
    main()
