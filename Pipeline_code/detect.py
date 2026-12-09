"""SūryaNetra detection + verification logic.

Usage (batch, challenge format):
    python Pipeline_code/detect.py --input input/coordinates.xlsx --images output/images --out output

The same `analyse()` function is used by the Streamlit app, so the batch run and the
UI always produce identical verdicts.
"""
import argparse
import hashlib
import json
import math
import os
from datetime import date, datetime, timezone

import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(BASE_DIR, "Trained_model_file", "best.pt")

# --- Imagery geometry ---------------------------------------------------------
ZOOM_LEVEL = 20            # Google Static Maps zoom used by fetch_pipeline.py
FOOTER_HEIGHT_PX = 50      # Google logo / attribution strip at the bottom of a tile
EDGE_MARGIN_PX = 5         # boxes touching the left/top/right edge are truncated panels
MAX_ASPECT = 4.5           # reject sliver boxes

# --- Thresholds -----------------------------------------------------------------
DETECT_CONF = 0.10         # boxes kept for the audit overlay (shown, but not trusted)
VERIFY_CONF = 0.35         # a box must reach this to count as evidence.
                           # Tuned on the solar-panels-1 *validation* split: max F1 = 0.840 at
                           # conf 0.364 (was 0.40, F1 0.833). The test split was not used.
MIN_VALID_AREA = 1.0       # m²; smaller than one PV module = noise
SHADOW_THRESH = 50         # mean grey level of the centre crop below this = too dark

# Buffer zones from the challenge spec: circles whose AREA is 1200 / 2400 sq ft.
SQFT_TO_SQM = 0.09290304
R_1200_M = math.sqrt(1200 * SQFT_TO_SQM / math.pi)   # 5.96 m
R_2400_M = math.sqrt(2400 * SQFT_TO_SQM / math.pi)   # 8.42 m
# Panels found outside the 2400 sq ft circle but within this distance are routed to
# human review (NEEDS APPEAL), never auto-verified. 20 m is a policy choice that roughly
# matches urban geocoding error; it is not fitted to any evaluation data.
R_REVIEW_M = 20.0

VERDICT_VERIFIED = "VERIFIED"
VERDICT_NOT_VERIFIED = "NOT VERIFIED"
VERDICT_APPEAL = "NEEDS APPEAL"


# --- Helpers ----------------------------------------------------------------------
def get_meters_per_pixel(latitude, zoom=ZOOM_LEVEL):
    """Web-Mercator ground resolution for a 256-px-tile map at `zoom`."""
    return 156543.03392 * math.cos(math.radians(latitude)) / (2 ** zoom)


def generate_trust_hash(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def record_hash(rec):
    """Hash of the AI determination (everything except the hash and the human audit trail)."""
    body = {k: v for k, v in rec.items() if k not in ("integrity_hash", "audit_trail")}
    return generate_trust_hash(body)


def verify_record(rec):
    return rec.get("integrity_hash") == record_hash(rec)


def append_audit_event(rec, actor, action, note=""):
    """Append a hash-chained human action (flag, appeal, auditor decision) to the record."""
    trail = rec.setdefault("audit_trail", [])
    prev = trail[-1]["event_hash"] if trail else rec.get("integrity_hash")
    event = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "actor": actor, "action": action, "note": note, "prev_hash": prev,
    }
    event["event_hash"] = generate_trust_hash(event)
    trail.append(event)
    return rec


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_MODEL = None
_MODEL_SHA = None


def load_model():
    global _MODEL, _MODEL_SHA
    if _MODEL is None:
        from ultralytics import YOLO  # heavy import, deferred
        _MODEL = YOLO(MODEL_PATH)
        _MODEL_SHA = _file_sha256(MODEL_PATH)[:16]
    return _MODEL


def check_image_quality(img):
    h, w = img.shape[:2]
    center = img[int(h * 0.3):int(h * 0.7), int(w * 0.3):int(w * 0.7)]
    level = float(np.mean(cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)))
    if level < SHADOW_THRESH:
        return False, f"Severe shadow / dark imagery at the pin (level {level:.1f} < {SHADOW_THRESH})"
    return True, "Clear"


def box_to_circle_distance_px(box, cx, cy):
    """Distance from the circle centre to the nearest point of the box (0 if it covers the centre)."""
    x1, y1, x2, y2 = box
    nx, ny = max(x1, min(cx, x2)), max(y1, min(cy, y2))
    return math.hypot(cx - nx, cy - ny)


def union_area_px(boxes, w, h):
    """Pixel area of the union of boxes, so overlapping/duplicate boxes are not double counted."""
    if not boxes:
        return 0
    mask = np.zeros((h, w), dtype=np.uint8)
    for x1, y1, x2, y2 in boxes:
        mask[int(max(0, y1)):int(min(h, y2)), int(max(0, x1)):int(min(w, x2))] = 1
    return int(mask.sum())


# --- Core -------------------------------------------------------------------------
def analyse(img, lat, lon, sample_id, model=None, mpp=None, source="Google Static Maps",
            capture_date=None):
    """Run detection + buffer logic on one BGR image.

    Returns (record: dict, overlay: BGR ndarray).
    `mpp` (metres per pixel) overrides the latitude-derived scale, e.g. for demo images
    whose ground resolution is not a Google zoom-20 tile.
    """
    model = model or load_model()
    h, w = img.shape[:2]
    cx, cy = w / 2, h / 2
    scale = float(mpp) if mpp else get_meters_per_pixel(lat)
    r1200, r2400, r_review = R_1200_M / scale, R_2400_M / scale, R_REVIEW_M / scale

    usable, quality_note = check_image_quality(img)

    res = model.predict(img, conf=DETECT_CONF, verbose=False)[0]
    candidates = []
    for b, c in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist()):
        x1, y1, x2, y2 = b
        if y2 > h - FOOTER_HEIGHT_PX:
            continue
        if x1 < EDGE_MARGIN_PX or y1 < EDGE_MARGIN_PX or x2 > w - EDGE_MARGIN_PX:
            continue
        bw, bh = x2 - x1, y2 - y1
        if min(bw, bh) <= 0 or max(bw, bh) / min(bw, bh) > MAX_ASPECT:
            continue
        d = box_to_circle_distance_px(b, cx, cy)
        candidates.append({
            "box": [round(v, 1) for v in b], "conf": round(float(c), 3),
            "area_sqm": round(bw * bh * scale ** 2, 2), "dist_m": round(d * scale, 2),
            "verified": float(c) >= VERIFY_CONF and bw * bh * scale ** 2 >= MIN_VALID_AREA,
        })

    # Only boxes that pass VERIFY_CONF on their own count as evidence for a zone.
    # (Bug fix: previously the *image-wide* max confidence gated the decision while the
    # zone test used every box >= 0.10, so a 0.12 box could "verify" a site.)
    strong = [c for c in candidates if c["verified"]]
    in_1200 = [c for c in strong if c["dist_m"] <= R_1200_M]
    in_2400 = [c for c in strong if c["dist_m"] <= R_2400_M]
    near = [c for c in strong if R_2400_M < c["dist_m"] <= R_REVIEW_M]
    weak_in_zone = [c for c in candidates if not c["verified"] and c["dist_m"] <= R_2400_M]

    zone, zone_boxes = 0, []
    if in_1200:
        zone, zone_boxes = 1200, in_1200
    elif in_2400:
        zone, zone_boxes = 2400, in_2400

    # Area: union of the verified boxes touching the selected zone (spec: area of the
    # panel(s) overlapping the buffer), de-duplicated with a mask.
    pv_area = round(union_area_px([c["box"] for c in zone_boxes], w, h) * scale ** 2, 2)

    notes = []
    has_solar = False
    if not usable:
        qc_status, verdict = "NOT_VERIFIABLE", VERDICT_APPEAL
        notes.append(quality_note)
    elif zone:
        qc_status, verdict, has_solar = "VERIFIABLE", VERDICT_VERIFIED, True
        notes.append(f"Solar confirmed inside the {zone} sq ft buffer")
    elif near:
        qc_status, verdict = "VERIFIABLE", VERDICT_APPEAL
        d = min(c["dist_m"] for c in near)
        notes.append(f"Panels detected {d:.1f} m from the pin, outside the 2400 sq ft buffer "
                     f"(r = {R_2400_M:.2f} m). Possible geocoding drift: route to review.")
    elif weak_in_zone:
        qc_status, verdict = "NOT_VERIFIABLE", VERDICT_APPEAL
        notes.append(f"Weak signal in the buffer (max conf {max(c['conf'] for c in weak_in_zone):.2f} "
                     f"< {VERIFY_CONF}). Needs a human look.")
    else:
        qc_status, verdict = "VERIFIABLE", VERDICT_NOT_VERIFIED
        notes.append("Clear view: no panels within the buffer or the review radius")

    conf = max((c["conf"] for c in zone_boxes), default=0.0)
    rec = {
        "sample_id": str(sample_id), "lat": float(lat), "lon": float(lon),
        "has_solar": has_solar, "confidence": round(conf, 2),
        "pv_area_sqm_est": pv_area, "buffer_radius_sqft": zone,
        "qc_status": qc_status, "qc_notes": notes, "verdict": verdict,
        "bbox_or_mask": json.dumps([c["box"] for c in zone_boxes]),
        "detections": candidates,
        "max_conf_anywhere": round(max((c["conf"] for c in candidates), default=0.0), 2),
        "meters_per_pixel": round(scale, 4),
        "image_metadata": {"source": source, "capture_date": capture_date or str(date.today()),
                           "width": w, "height": h},
        "model": {"file": "best.pt", "sha256_16": _MODEL_SHA, "detect_conf": DETECT_CONF,
                  "verify_conf": VERIFY_CONF},
    }
    rec["integrity_hash"] = record_hash(rec)
    return rec, draw_overlay(img, rec, r1200, r2400, r_review)


def draw_overlay(img, rec, r1200, r2400, r_review):
    h, w = img.shape[:2]
    c = (w // 2, h // 2)
    plot = img.copy()
    shade = plot.copy()
    cv2.circle(shade, c, int(r2400), (255, 255, 0), -1)
    cv2.circle(shade, c, int(r1200), (0, 255, 255), -1)
    plot = cv2.addWeighted(shade, 0.18, plot, 0.82, 0)
    cv2.circle(plot, c, int(r_review), (200, 200, 200), 1, cv2.LINE_AA)
    cv2.circle(plot, c, int(r2400), (255, 255, 0), 2, cv2.LINE_AA)    # cyan  = 2400 sq ft
    cv2.circle(plot, c, int(r1200), (0, 255, 255), 2, cv2.LINE_AA)    # yellow = 1200 sq ft
    cv2.drawMarker(plot, c, (255, 255, 255), cv2.MARKER_CROSS, 12, 1)
    for d in rec["detections"]:
        x1, y1, x2, y2 = map(int, d["box"])
        if not d["verified"]:
            col = (150, 150, 150)                  # grey: below VERIFY_CONF
        elif d["dist_m"] <= R_2400_M:
            col = (0, 200, 0)                      # green: evidence inside the buffer
        elif d["dist_m"] <= R_REVIEW_M:
            col = (0, 165, 255)                    # orange: near the pin, needs review
        else:
            col = (0, 0, 255)                      # red: someone else's roof
        cv2.rectangle(plot, (x1, y1), (x2, y2), col, 2)
        cv2.putText(plot, f"{d['conf']:.2f}", (x1, max(12, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
    banner = {VERDICT_VERIFIED: (0, 160, 0), VERDICT_APPEAL: (0, 140, 255)}.get(rec["verdict"], (0, 0, 200))
    cv2.rectangle(plot, (0, 0), (w, 30), banner, -1)
    cv2.putText(plot, rec["verdict"], (10, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)
    return plot


# --- Batch entry point (challenge format) ---------------------------------------------
def run_pipeline(input_xlsx=None, image_dir=None, out_dir=None, json_dir=None):
    import pandas as pd

    input_xlsx = input_xlsx or os.path.join(BASE_DIR, "input", "coordinates.xlsx")
    image_dir = image_dir or os.path.join(BASE_DIR, "output", "images")
    out_dir = out_dir or os.path.join(BASE_DIR, "output")
    json_dir = json_dir or os.path.join(BASE_DIR, "Prediction_files")
    audit_dir = os.path.join(out_dir, "audits")
    os.makedirs(json_dir, exist_ok=True)
    os.makedirs(audit_dir, exist_ok=True)

    df = pd.read_excel(input_xlsx)
    model = load_model()
    records = []
    for _, row in df.iterrows():
        sid = str(row["sample_id"])
        path = next((os.path.join(image_dir, sid + e) for e in (".png", ".jpg")
                     if os.path.exists(os.path.join(image_dir, sid + e))), None)
        img = cv2.imread(path) if path else None
        if img is None:
            print(f"   ! {sid}: no image in {image_dir}, skipped (run fetch_pipeline first)")
            continue
        rec, overlay = analyse(img, row["latitude"], row["longitude"], sid, model)
        with open(os.path.join(json_dir, f"{sid}.json"), "w") as f:
            json.dump(rec, f, indent=4)
        cv2.imwrite(os.path.join(audit_dir, f"{sid}_audit.jpg"), overlay)
        print(f"   {sid:<14} {rec['verdict']:<13} zone={rec['buffer_radius_sqft']:<5} "
              f"conf={rec['confidence']:.2f} area={rec['pv_area_sqm_est']} m²  | {rec['qc_notes'][0]}")
        records.append(rec)
    return records


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="SūryaNetra batch verification")
    ap.add_argument("--input", help="xlsx with sample_id, latitude, longitude")
    ap.add_argument("--images", help="folder of <sample_id>.png tiles")
    ap.add_argument("--out", help="output folder (audit overlays go to <out>/audits)")
    ap.add_argument("--json", help="folder for JSON records (default Prediction_files/)")
    a = ap.parse_args()
    run_pipeline(a.input, a.images, a.out, a.json)
