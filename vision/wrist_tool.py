"""Try the ARM camera: live view, rack survey, grasp check, spill check, snapshots.

Run:   python wrist_tool.py --cam 1
Then type commands in TERMINAL (press ENTER after each). Clicks go in the camera window.

  ref      save a picture of the EMPTY rack (arm at the survey pose, gripper empty)
  slots    click the CENTRE of each rack slot in the camera window (right-click = undo)
  survey   turn the live slot check on/off: occupied? cap colour?
  grip     save a picture of the EMPTY gripper (at the pose right after a pick)
  roi      click 2 corners around where a held tube appears (for the grasp check)
  grasp    turn the live grasp check on/off
  clean    save a picture of the clean white towel area (for the spill check)
  towel    click 2 corners around the towel area
  spill    run one spill check now
  snap     save a JPEG (for Claude)
  q        quit

Everything you set up is saved in wrist_calib.json and the *_ref.png files,
so it is still there next time you run the tool.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import threading
import time

import cv2

from cameras import LatestFrame, open_camera
import wrist

WIN = "Laminar arm camera"
CALIB = "wrist_calib.json"


def load_calib():
    if os.path.exists(CALIB):
        with open(CALIB) as f:
            return json.load(f)
    return {}


def save_calib(c):
    with open(CALIB, "w") as f:
        json.dump(c, f, indent=2)


def load_img(name):
    return cv2.imread(name) if os.path.exists(name) else None


def terminal_reader(q):
    while True:
        try:
            q.put(input().strip().lower())
        except EOFError:
            return


class Clicker:
    def __init__(self):
        self.points, self.want = [], 0

    def start(self, n):
        self.points, self.want = [], n

    def busy(self):
        return self.want and len(self.points) < self.want

    def on_mouse(self, event, x, y, *_):
        if not self.want:
            return
        if event == cv2.EVENT_LBUTTONDOWN and len(self.points) < self.want:
            self.points.append((x, y))
        elif event == cv2.EVENT_RBUTTONDOWN and self.points:
            self.points.pop()


def two_corners(p):
    (x1, y1), (x2, y2) = p
    return [min(x1, x2), min(y1, y2), max(4, abs(x2 - x1)), max(4, abs(y2 - y1))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cam", default="1")
    ap.add_argument("--slots", type=int, default=4, help="number of rack slots")
    ap.add_argument("--radius", type=int, default=18, help="slot check radius in pixels")
    ap.add_argument("--dye", default="blue", help="dye colour for the spill check")
    a = ap.parse_args()

    cam = LatestFrame(open_camera(int(a.cam) if a.cam.isdigit() else a.cam)).start()
    calib = load_calib()
    rack_ref, grip_ref, clean_ref = (load_img(n) for n in
                                     ("rack_ref.png", "grip_ref.png", "towel_ref.png"))
    q = queue.Queue()
    threading.Thread(target=terminal_reader, args=(q,), daemon=True).start()
    clk = Clicker()
    cv2.namedWindow(WIN)
    cv2.setMouseCallback(WIN, clk.on_mouse)
    mode_click, survey_on, grasp_on = None, False, False
    status = "type a command in Terminal (see list printed there)"
    print(__doc__)

    while True:
        frame, _ = cam.read()
        view = frame.copy()

        # finish a click task
        if mode_click and not clk.busy():
            if mode_click == "slots":
                calib["slots"] = {str(i + 1): list(p) for i, p in enumerate(clk.points)}
                calib["radius"] = a.radius
            elif mode_click == "roi":
                calib["grasp_roi"] = two_corners(clk.points)
            elif mode_click == "towel":
                calib["towel_roi"] = two_corners(clk.points)
            save_calib(calib)
            print(f"  saved {mode_click} -> {CALIB}")
            status, mode_click, clk.want = f"{mode_click} saved", None, 0

        # commands from Terminal
        while not q.empty():
            cmd = q.get()
            if cmd == "q":
                cam.stop()
                cv2.destroyAllWindows()
                return
            elif cmd == "ref":
                rack_ref = cam.average(10)
                cv2.imwrite("rack_ref.png", rack_ref)
                status = "empty-rack reference saved"
            elif cmd == "slots":
                clk.start(a.slots)
                mode_click, status = "slots", f"click the centre of slots 1..{a.slots}"
            elif cmd == "survey":
                survey_on = not survey_on
                status = f"survey {'ON' if survey_on else 'OFF'}"
            elif cmd == "grip":
                grip_ref = cam.average(10)
                cv2.imwrite("grip_ref.png", grip_ref)
                status = "empty-gripper reference saved"
            elif cmd == "roi":
                clk.start(2)
                mode_click, status = "roi", "click 2 corners around where a held tube appears"
            elif cmd == "grasp":
                grasp_on = not grasp_on
                status = f"grasp check {'ON' if grasp_on else 'OFF'}"
            elif cmd == "clean":
                clean_ref = cam.average(10)
                cv2.imwrite("towel_ref.png", clean_ref)
                status = "clean-towel reference saved"
            elif cmd == "towel":
                clk.start(2)
                mode_click, status = "towel", "click 2 corners around the towel area"
            elif cmd == "spill":
                if clean_ref is None or "towel_roi" not in calib:
                    status = "need 'clean' and 'towel' first"
                else:
                    spill, blobs = wrist.spill_check(frame, clean_ref, calib["towel_roi"], a.dye)
                    status = f"SPILL: {len(blobs)} drop(s)" if spill else "no spill"
                    print(" ", status, blobs)
            elif cmd == "snap":
                path = time.strftime("snap_%H%M%S.jpg")
                wrist.snapshot(frame, path)
                status = f"saved {path}"
            elif cmd:
                status = f"unknown command: {cmd}"
            print(" ", status)

        # live overlays
        if survey_on:
            if rack_ref is None or "slots" not in calib:
                cv2.putText(view, "need 'ref' and 'slots' first", (10, 50),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
            else:
                res = wrist.survey_rack(frame, rack_ref,
                                        {k: tuple(v) for k, v in calib["slots"].items()},
                                        calib.get("radius", a.radius))
                for k, v in res.items():
                    c = tuple(calib["slots"][k])
                    col = (0, 200, 0) if v["occupied"] else (160, 160, 160)
                    cv2.circle(view, c, calib.get("radius", a.radius), col, 2)
                    label = f"{k}:{v['color'] or ('tube' if v['occupied'] else 'empty')}"
                    cv2.putText(view, label, (c[0] - 20, c[1] - 24),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1)
        if grasp_on:
            if grip_ref is None or "grasp_roi" not in calib:
                cv2.putText(view, "need 'grip' and 'roi' first", (10, 75),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
            else:
                ok, score = wrist.grasp_ok(frame, grip_ref, calib["grasp_roi"])
                x, y, w, h = calib["grasp_roi"]
                col = (0, 200, 0) if ok else (0, 0, 255)
                cv2.rectangle(view, (x, y), (x + w, y + h), col, 2)
                cv2.putText(view, f"{'HOLDING' if ok else 'EMPTY'} ({score:.0f})", (x, y - 6),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1)
        for p in clk.points if mode_click else []:
            cv2.circle(view, p, 4, (0, 0, 255), -1)
        cv2.putText(view, status, (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2)
        cv2.putText(view, f"{cam.fps_measured:.0f} fps", (view.shape[1] - 70, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)
        cv2.imshow(WIN, view)
        cv2.waitKey(15)


if __name__ == "__main__":
    main()
