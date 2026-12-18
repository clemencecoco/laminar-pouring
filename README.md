# Laminar: camera-guided liquid pouring on a low-cost robot arm

Laminar is a pick-carry-pour system built in 36 hours at Cal Hacks 13.0 (October 2026) on a
Seeed reBot B601-RS, a seven-joint arm driven directly over CAN. A side camera measures the
liquid level in a multi-channel reservoir, and the pour stops on measured volume rather than
on a fixed tilt angle. A web console plans each run, checks it before the arm moves, and asks
a person to approve it. Every joint sample and run event is logged to a time-series database.

This repository collects the vision code, the logged data, and an analysis of what the system
did and did not achieve. The full team codebase is at
[Omm2005/laminar](https://github.com/Omm2005/laminar).

![Live bench: joint angles and both cameras streamed from the real arm (4x speed)](media/demo_live_bench.gif)

## System

| Component | Implementation |
| --- | --- |
| Arm | reBot B601-RS, 7 RobStride joints on a 1 Mbit/s CAN bus, joint loop at 100 Hz |
| Pour | wrist roll only; the other joints hold taught poses |
| Level sensing | side webcam behind the reservoir, per-channel ROI, pixel-to-mL calibration curve, ~37 Hz |
| Stop rule | slow down at 50, 75 and 90% of target; stop when `fill + rate × lag ≥ target` (lag = 0.3 s) |
| Safety checks | abort on wrong channel filling, liquid in a channel that must stay empty, no rise within 2 s, camera occlusion, overflow > 5% |
| Planning | language request → task plan → static checks (tube volume, well capacity) → human approval → execution |
| Telemetry | joint command, position, error, velocity and torque per joint at 100 Hz, stored in TimescaleDB |

## Results

All numbers below come from the logs in `data/` and are reproduced by the scripts in `analysis/`.

| Test | n | Result |
| --- | --- | --- |
| Vision-guided bench pours (hand-poured, guide computing the arm command) | 10 | 4 reached target; stop reading 96–105% of target (mean 99.5%) |
| | | 1 overflow abort, 5 stopped by the safety checks |
| Robot pour episodes | 40 | 21 completed, 5 hardware faults (lost CAN feedback, joint fault, timeout), 14 interrupted |
| Robot pours with a measured delivered volume | 1 | 1.70 mL delivered for a 1.5 mL target (+13%) |
| Trajectory retiming, same pour path before and after | 2 runs | J2 tracking error 2.17° → 0.28° RMS; peak joint acceleration −41% to −73% |
| Console runs | 77 submitted | 35 approved, 10 refused by the pre-motion checks, 13 aborted |

### Vision loop on bench pours

<img src="figures/bench_fill.png" width="420"> <img src="figures/bench_outcomes.png" width="420">

Column fill during the bench pours that reached the stop or overflow condition. Run 5 shows a
reading spike to 110% followed by a drop to 88%, consistent with a splash crossing the region
of interest; the guide aborted on it. These logs end at the stop command and do not record
where the level settled.

### Joint tracking after trajectory retiming

![Joint tracking before and after retiming](figures/arm_tuning.png)

The same pour path executed with the original and the retimed trajectory (100 Hz joint traces).
Shoulder (J2) error fell by a factor of eight. J3 and J4 tracking error did not change
(2.4° and 2.2° RMS), although their peak accelerations fell by 44% and 73%.

### Checks before motion

![A plan refused before the arm moved](media/refused_plan.jpg)

The console rejected this plan because the source tube held 1.1 mL while the plan needed 4.0 mL,
and one well would have exceeded its 3.0 mL capacity.

## Limitations

- **Delivered volume was measured for only one robot pour.** Five other console runs recorded
  0.0 mL because they stopped before any liquid moved (no camera frame, tray not found). The
  project website's "±0.2 mL" figure came from simulated
  runs (91 of the 97 rows in `data/robot/pours.csv` have `source = sim`) and is not a measured
  result.
- **Liquid that arrives after the stop was not measured.** The bench logs stop at the stop
  command, and the robot logs contain joint data but no level time series.
- **Water only.** All pours used dyed water.
- **Hardware reliability.** 5 of 40 pour episodes ended on CAN feedback loss or a joint fault.

## Next steps

The main open problem is the volume still in transit when the tilt-back starts: liquid in
free fall, liquid clinging to the lip, and the film draining from the tube wall. It grows with
viscosity and at millilitre targets can be comparable to the target itself. Follow-up work on
a UR16e at Arizona State University measures it gravimetrically across liquids from water to
glycerol and develops a stop rule that accounts for it.

## Repository layout

```
vision/        level sensing, pour guide, wrist-camera checks, telemetry summary
analysis/      scripts that produce every figure from data/
data/
  bench_pours/ vision-guided bench pours (jsonl at ~37 Hz) and their summaries
  robot/       export from the run database: pours, runs, console events,
               joint traces for the two tuning runs and one complete pour episode
figures/       PNG and PDF versions of the figures above
media/         demo clip and screenshots from the live console
```

## Reproducing the figures

```
pip install numpy matplotlib
cd analysis
python3 bench_pours.py
python3 arm_tuning.py
```

## Running the vision code

```
cd vision
pip install -r requirements.txt
python cameras.py                      # list cameras
python calibrate_level.py --cam 0      # draw channel boxes, calibrate pixels to mL
python level.py --cam 0                # live level readout
python pour_guide.py --cam 0 --log run.jsonl --result run.json   # guide a hand pour
```

`level_calib.json` is the calibration used at the event and will not match a different
camera position.

## Team

Built at Cal Hacks 13.0 by Hema, Avery, Amogh and Om. Operator names in
`data/robot/console_events.csv` are replaced with `operator`.
