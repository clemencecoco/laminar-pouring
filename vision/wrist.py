"""Arm (wrist) camera: everything that happens while things are standing still.

The arm parks at taught poses, so the camera sees the same view every time:
- SURVEY pose (above the rack, gripper empty): which slots hold a tube, cap colour = vial ID
- after PICK: is a tube really in the gripper?
- STATION_PRE pose (above the reservoir): is the right column under the spout?
- SURVEY again at the end: any dye drops on the white towel? (spill check)
- snapshot(): JPEGs for Claude's plan-time and report-time photo checks

Pixel -> bench mm uses ONE AprilTag (36h11) taped flat on the bench at a measured spot.
Because the survey pose repeats, you can also skip the tag and just store pixel positions
of each slot from a reference image; the tag makes it robust to small drifts.
"""
from __future__ import annotations

import cv2
import numpy as np

# Hue ranges in OpenCV HSV (H: 0-179). Tune on your real caps and dyes.
COLORS = {
    "red":    [(0, 10), (170, 179)],
    "orange": [(10, 22)],
    "yellow": [(22, 35)],
    "green":  [(35, 85)],
    "blue":   [(90, 130)],
    "purple": [(130, 165)],
}


# ---------- calibration: pixels <-> bench millimetres ----------

def _aruco_detector():
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    return cv2.aruco.ArucoDetector(d, cv2.aruco.DetectorParameters())


def tag_homography(img, tag_id: int, tag_size_mm: float, tag_center_mm: tuple[float, float]):
    """Return H (3x3) mapping image pixels -> bench (x, y) mm, or None if the tag isn't seen.

    Assumes the tag's edges are aligned with the bench x/y axes (tape it square to the arm).
    """
    corners, ids, _ = _aruco_detector().detectMarkers(img)
    if ids is None or tag_id not in ids.flatten():
        return None
    c = corners[list(ids.flatten()).index(tag_id)][0]          # TL, TR, BR, BL in pixels
    cx, cy, s = tag_center_mm[0], tag_center_mm[1], tag_size_mm / 2
    bench = np.array([[cx - s, cy + s], [cx + s, cy + s],
                      [cx + s, cy - s], [cx - s, cy - s]], np.float32)
    H, _ = cv2.findHomography(c.astype(np.float32), bench)
    return H


def pix_to_bench(H, uv):
    p = cv2.perspectiveTransform(np.array([[uv]], np.float32), H)[0, 0]
    return float(p[0]), float(p[1])


def bench_to_pix(H, xy):
    p = cv2.perspectiveTransform(np.array([[xy]], np.float32), np.linalg.inv(H))[0, 0]
    return int(round(p[0])), int(round(p[1]))


# ---------- small helpers ----------

def _disk_mask(shape, center, r):
    m = np.zeros(shape[:2], np.uint8)
    cv2.circle(m, tuple(int(v) for v in center), int(r), 255, -1)
    return m


def _color_fraction(img, mask, ranges, s_min=80, v_min=50):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hit = np.zeros(img.shape[:2], bool)
    for lo, hi in ranges:
        hit |= (hsv[..., 0] >= lo) & (hsv[..., 0] <= hi)
    hit &= (hsv[..., 1] >= s_min) & (hsv[..., 2] >= v_min)
    sel = mask > 0
    return float(hit[sel].mean()) if sel.any() else 0.0


# ---------- survey: rack occupancy and vial ID ----------

def slot_occupied(img, ref_empty, center_px, radius_px, thr=30.0):
    """Compare a slot to the same slot in an image of the EMPTY rack. Returns (bool, score)."""
    m = _disk_mask(img.shape, center_px, radius_px) > 0
    d = np.linalg.norm(img.astype(np.float32) - ref_empty.astype(np.float32), axis=2)
    score = float(d[m].mean())
    return score > thr, score


def cap_color(img, center_px, radius_px, min_frac=0.25):
    """Dominant cap colour in a slot (vial ID), or None."""
    m = _disk_mask(img.shape, center_px, radius_px)
    best, frac = None, 0.0
    for name, ranges in COLORS.items():
        f = _color_fraction(img, m, ranges)
        if f > frac:
            best, frac = name, f
    return (best if frac >= min_frac else None), frac


def survey_rack(img, ref_empty, slots_px: dict[str, tuple[int, int]], radius_px: int):
    """{slot: {"occupied": bool, "color": str|None}} for get_bench_state()."""
    out = {}
    for slot, c in slots_px.items():
        occ, score = slot_occupied(img, ref_empty, c, radius_px)
        color = cap_color(img, c, radius_px)[0] if occ else None
        out[slot] = {"occupied": occ, "color": color, "score": round(score, 1)}
    return out


# ---------- grasp check, alignment, spills ----------

def grasp_ok(img, ref_empty_gripper, roi, thr=25.0):
    """After pick, the tube fills a fixed region of the wrist image. Compare to an
    image of the empty gripper at the same pose. Returns (bool, score)."""
    x, y, w, h = roi
    d = np.linalg.norm(img[y:y+h, x:x+w].astype(np.float32)
                       - ref_empty_gripper[y:y+h, x:x+w].astype(np.float32), axis=2)
    score = float(d.mean())
    return score > thr, score


def column_under_spout(img, ref_good, roi, max_shift_px=6):
    """At STATION_PRE, the reservoir should look the same as when the pose was taught.
    Template-match a patch of the taught view; returns (ok, (dx, dy) in px)."""
    x, y, w, h = roi
    tpl = cv2.cvtColor(ref_good[y:y+h, x:x+w], cv2.COLOR_BGR2GRAY)
    pad = max_shift_px * 4
    x0, y0 = max(0, x - pad), max(0, y - pad)
    area = cv2.cvtColor(img[y0:y+h+pad, x0:x+w+pad], cv2.COLOR_BGR2GRAY)
    res = cv2.matchTemplate(area, tpl, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    dx, dy = loc[0] + x0 - x, loc[1] + y0 - y
    return (score > 0.6 and abs(dx) <= max_shift_px and abs(dy) <= max_shift_px), (dx, dy)


def spill_check(img, ref_clean, roi, dye="blue", min_blob_px=30):
    """New dye-coloured blobs on the white towel vs the clean reference.
    Returns (spill: bool, blobs: list of (x, y, area))."""
    x, y, w, h = roi
    cur, ref = img[y:y+h, x:x+w], ref_clean[y:y+h, x:x+w]

    def mask(im):
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        m = np.zeros(im.shape[:2], np.uint8)
        for lo, hi in COLORS[dye]:
            m |= cv2.inRange(hsv, (lo, 60, 40), (hi, 255, 255))
        return m

    new = cv2.bitwise_and(mask(cur), cv2.bitwise_not(mask(ref)))
    new = cv2.morphologyEx(new, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, _, stats, cents = cv2.connectedComponentsWithStats(new)
    blobs = [(int(cents[i][0]) + x, int(cents[i][1]) + y, int(stats[i, cv2.CC_STAT_AREA]))
             for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_blob_px]
    return bool(blobs), blobs


def snapshot(img, path, max_side=1024):
    """Save a JPEG small enough to send to Claude."""
    h, w = img.shape[:2]
    s = min(1.0, max_side / max(h, w))
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)))
    cv2.imwrite(path, img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return path
