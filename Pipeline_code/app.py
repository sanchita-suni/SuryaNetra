"""SūryaNetra: remote verification of rooftop solar for PM Surya Ghar.

Run:  streamlit run Pipeline_code/app.py
Works without any API key (demo mode, bundled CC BY 4.0 sample images). Set
GOOGLE_MAPS_API_KEY (env var or Streamlit secrets) to verify live coordinates.
"""
import json
import os
import sys
import time

import cv2
import numpy as np
import pandas as pd
import streamlit as st

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CURRENT_DIR)
sys.path.insert(0, CURRENT_DIR)

import detect  # noqa: E402
import fetch_pipeline  # noqa: E402
from i18n import LANG_DICT, LANG_MAP  # noqa: E402
from report import generate_pdf  # noqa: E402

PRED_DIR = os.path.join(BASE_DIR, "Prediction_files")           # batch run output (committed)
RECORDS_DIR = os.path.join(BASE_DIR, "output", "records")       # records created/edited in the app
IMG_DIR = os.path.join(BASE_DIR, "output", "images")
AUDIT_DIR = os.path.join(BASE_DIR, "output", "audits")
UPLOAD_DIR = os.path.join(BASE_DIR, "output", "citizen_uploads")
REPORT_DIR = os.path.join(BASE_DIR, "output", "reports")
DEMO_DIR = os.path.join(BASE_DIR, "demo", "samples")
LIVE_FETCH_LIMIT = 10   # per browser session: a public demo must not drain the owner's Maps quota
for d in (RECORDS_DIR, IMG_DIR, AUDIT_DIR, UPLOAD_DIR, REPORT_DIR):
    os.makedirs(d, exist_ok=True)

st.set_page_config(page_title="SūryaNetra", page_icon="🛰️", layout="wide")

VERDICT_STYLE = {
    detect.VERDICT_VERIFIED: ("#d1e7dd", "#0f5132", "✅"),
    detect.VERDICT_NOT_VERIFIED: ("#f8d7da", "#842029", "❌"),
    detect.VERDICT_APPEAL: ("#fff3cd", "#664d03", "⚖️"),
}
VERDICT_HELP = {
    detect.VERDICT_VERIFIED: "Panels detected with confidence ≥ {:.2f} inside the buffer zone.",
    detect.VERDICT_NOT_VERIFIED: "Clear imagery, and no panels inside the buffer or the 20 m review radius.",
    detect.VERDICT_APPEAL: "The AI cannot decide on its own (dark/occluded imagery, a weak signal, or panels "
                           "just outside the buffer). Routed to the citizen-appeal and auditor workflow.",
}

st.markdown("""<style>
.verdict {padding:18px 22px;border-radius:10px;font-size:28px;font-weight:800;margin-bottom:6px}
.verdict small {display:block;font-size:14px;font-weight:500;margin-top:4px}
</style>""", unsafe_allow_html=True)


# --- helpers -------------------------------------------------------------------------
@st.cache_resource(show_spinner="Loading YOLOv8n model…")
def get_model():
    return detect.load_model()


def load_demo_manifest():
    path = os.path.join(DEMO_DIR, "manifest.json")
    return json.load(open(path)) if os.path.exists(path) else []


def load_records():
    recs = {}
    for folder in (PRED_DIR, RECORDS_DIR):       # app records override batch records
        if os.path.isdir(folder):
            for f in sorted(os.listdir(folder)):
                if f.endswith(".json"):
                    try:
                        r = json.load(open(os.path.join(folder, f)))
                        recs[str(r["sample_id"])] = r
                    except Exception:
                        pass
    return recs


def save_record(rec, overlay=None, raw=None):
    sid = rec["sample_id"]
    with open(os.path.join(RECORDS_DIR, f"{sid}.json"), "w") as f:
        json.dump(rec, f, indent=4)
    if overlay is not None:
        cv2.imwrite(os.path.join(AUDIT_DIR, f"{sid}_audit.jpg"), overlay)
    if raw is not None:
        cv2.imwrite(os.path.join(IMG_DIR, f"{sid}.png"), raw)


def workflow_status(rec):
    trail = rec.get("audit_trail", [])
    return trail[-1]["action"] if trail else "AI_DECISION"


def verdict_banner(rec):
    v = rec.get("verdict") or (detect.VERDICT_VERIFIED if rec.get("has_solar") else detect.VERDICT_NOT_VERIFIED)
    bg, fg, icon = VERDICT_STYLE.get(v, VERDICT_STYLE[detect.VERDICT_APPEAL])
    st.markdown(f'<div class="verdict" style="background:{bg};color:{fg};border:1px solid {fg}">{icon} {v}'
                f'<small>{VERDICT_HELP[v].format(detect.VERIFY_CONF)}</small></div>', unsafe_allow_html=True)


def show_result(rec, raw_bgr=None, overlay_bgr=None, key=""):
    verdict_banner(rec)
    c_img, c_info = st.columns([3, 2])
    with c_img:
        t1, t2 = st.tabs(["AI overlay", "Raw image"])
        if overlay_bgr is not None:
            t1.image(overlay_bgr[:, :, ::-1], width="stretch",
                     caption="Yellow = 1200 sq ft buffer · cyan = 2400 sq ft · grey ring = 20 m review radius · "
                             "green box = evidence · orange = near the pin · grey = below threshold")
        if raw_bgr is not None:
            t2.image(raw_bgr[:, :, ::-1], width="stretch")
    with c_info:
        m1, m2, m3 = st.columns(3)
        if rec["buffer_radius_sqft"]:
            m1.metric("Confidence", f"{rec['confidence']:.2f}")
        else:
            m1.metric("Best detection", f"{rec.get('max_conf_anywhere', 0):.2f}",
                      help="Highest box confidence anywhere in the image (none of it is inside the buffer)")
        demo = "Roboflow" in rec["image_metadata"]["source"]
        m2.metric("Panel area", "n/a" if demo else f"{rec['pv_area_sqm_est']:.0f} m²",
                  help="Demo images are not georeferenced, so no real-world area can be computed." if demo else
                  "Union of the evidence boxes touching the buffer, converted with the latitude-aware scale.")
        m3.metric("Buffer", f"{rec['buffer_radius_sqft']} ft²" if rec["buffer_radius_sqft"] else "none")
        st.caption(f"QC status: **{rec['qc_status']}** · scale {rec.get('meters_per_pixel', '?')} m/px · "
                   f"source: {rec['image_metadata']['source']}")
        for n in rec.get("qc_notes", []):
            st.info(n)
        ok = detect.verify_record(rec)
        st.markdown(f"**Integrity hash** {'🟢 valid' if ok else '🔴 does not match the record'}  \n"
                    f"`{rec['integrity_hash'][:32]}…`")
        st.download_button("⬇️ Download JSON audit record", json.dumps(rec, indent=4),
                           file_name=f"{rec['sample_id']}.json", mime="application/json",
                           type="primary", key=f"dl_{key}")
        with st.expander("Detections"):
            if rec.get("detections"):
                st.dataframe(pd.DataFrame(rec["detections"]), width="stretch", hide_index=True)
            else:
                st.write("No boxes above the display threshold.")


def how_it_works():
    st.markdown(f"""
1. **Fetch.** A 640×640 Google Static Maps tile at zoom 20 is centred on the claimed coordinates
   (demo mode uses bundled sample images instead).
2. **Detect.** A fine-tuned YOLOv8n finds solar panels. Boxes below {detect.VERIFY_CONF} confidence are shown in grey and never count.
3. **Buffer check.** The challenge defines two circular buffers around the pin, of 1200 sq ft (r = {detect.R_1200_M:.2f} m)
   and 2400 sq ft (r = {detect.R_2400_M:.2f} m). A panel counts if **any part** of its box overlaps the buffer, so
   small GPS drift does not cause a miss.
4. **Area.** Pixels are converted to metres with the latitude-aware Web-Mercator scale
   (156543·cos(lat)/2^zoom m/px). Overlapping boxes are merged before the area is measured.
5. **QC verdict.** **VERIFIED** means evidence is inside the buffer. **NOT VERIFIED** means a clear view with nothing nearby.
   **NEEDS APPEAL** covers dark or occluded imagery, a weak signal, or panels within {detect.R_REVIEW_M:.0f} m but outside the buffer.
6. **Audit record.** Every decision is written as JSON with a SHA-256 integrity hash. Later human actions
   (flag, citizen proof, auditor decision) are appended as a hash-chained audit trail.
7. **Citizen appeal.** NEEDS APPEAL cases go to the Citizen Corner for photo proof, then to an auditor.
""")


# --- sidebar -------------------------------------------------------------------------
with st.sidebar:
    native = st.selectbox("Language / भाषा", list(LANG_MAP.keys()))
    L = LANG_DICT[LANG_MAP[native]]
    st.title(f"🛰️ {L['app_name']}")
    st.caption(f"{L['subtitle']} · PM Surya Ghar rooftop-solar verification")
    page = st.radio("Mode", ["🔍 Verify a site", f"📋 {L['mode_audit']}", f"🏡 {L['mode_citizen']}", "ℹ️ How it works"])
    st.divider()
    has_key = bool(fetch_pipeline.get_api_key())
    st.caption("🟢 Live imagery enabled" if has_key else "🟡 Demo mode (no Google Maps API key set)")
    st.caption("Built by Sanchita Sunil · EcoInnovators Ideathon 2026")

# --- page: verify ---------------------------------------------------------------------
if page.startswith("🔍"):
    st.title("Verify a rooftop solar claim")
    with st.expander("How it works", expanded=False):
        how_it_works()

    sources = ["Demo samples", "Upload an image", "Live coordinates (Google Maps)"]
    qp_demo = st.query_params.get("demo")   # deep link: ?demo=<sample_id> auto-runs a sample
    src = st.radio("Image source", sources, horizontal=True)
    img, lat, lon, sid, mpp, source_name = None, 0.0, 0.0, None, None, None

    if src == "Demo samples":
        manifest = load_demo_manifest()
        if not manifest:
            st.error("demo/samples/manifest.json is missing.")
        else:
            labels = {f"{m['sample_id']} (expected: {m['expected_verdict']})": m for m in manifest}
            keys = list(labels)
            idx = next((i for i, k in enumerate(keys) if labels[k]["sample_id"] == qp_demo), 0)
            m = labels[st.selectbox("Sample", keys, index=idx)]
            img = cv2.imread(os.path.join(DEMO_DIR, m["file"]))
            sid, mpp = m["sample_id"], m["meters_per_pixel"]
            source_name = f"{m['dataset']}, {m['license']}"
            st.caption(f"Image: [{m['dataset']}]({m['dataset_url']}), {m['license']}. These aerial images are "
                       f"not georeferenced: the buffer is drawn at a nominal {mpp} m/px (Google zoom-20 equivalent), "
                       f"so it shows the decision logic, not real-world distances, and no area is reported.")

    elif src == "Upload an image":
        up = st.file_uploader("Top-down satellite or aerial image (PNG/JPG), centred on the claimed rooftop",
                              type=["png", "jpg", "jpeg"])
        c1, c2 = st.columns(2)
        mpp = c1.number_input("Ground resolution (m/px)", value=0.15, min_value=0.02, max_value=2.0, step=0.01,
                              help="Google zoom-20 tiles are about 0.15 m/px in India.")
        sid = c2.text_input("Sample ID", value=f"upload_{int(time.time()) % 100000}")
        if up:
            img = cv2.imdecode(np.frombuffer(up.getvalue(), np.uint8), cv2.IMREAD_COLOR)
            source_name = "User upload"

    else:
        if not has_key:
            st.warning("Live mode needs a Google Maps Static API key in the `GOOGLE_MAPS_API_KEY` environment "
                       "variable or Streamlit secrets. See the README. Demo samples work without one.")
        c1, c2, c3 = st.columns(3)
        lat = c1.number_input("Latitude", value=28.6139, format="%.6f")
        lon = c2.number_input("Longitude", value=77.2090, format="%.6f")
        sid = c3.text_input("Sample ID", value=f"site_{int(time.time()) % 100000}")
        source_name = "Google Static Maps"

    auto = bool(qp_demo) and src == sources[0] and st.session_state.get("auto_done") != qp_demo
    if auto:
        st.session_state["auto_done"] = qp_demo
    if st.button("Run verification", type="primary", disabled=(src != sources[2] and img is None)
                 or (src == sources[2] and not has_key)) or auto:
        with st.spinner("Analysing…"):
            if src == sources[2]:
                used = st.session_state.get("live_fetches", 0)
                if used >= LIVE_FETCH_LIMIT:
                    st.error(f"This session has used its {LIVE_FETCH_LIMIT} live lookups. Reload the page later, "
                             "or run the app locally with your own key.")
                    st.stop()
                st.session_state["live_fetches"] = used + 1
                path, err = fetch_pipeline.fetch_satellite_image(lat, lon, sid, IMG_DIR)
                img = cv2.imread(path) if path else None
                if img is None:
                    st.error("Could not fetch imagery. " + (err or "The downloaded file could not be read."))
                    st.stop()
            rec, overlay = detect.analyse(img, lat, lon, sid, get_model(), mpp=mpp, source=source_name)
        st.session_state["last"] = (rec, img, overlay)

    if "last" in st.session_state:
        rec, raw, overlay = st.session_state["last"]
        st.divider()
        show_result(rec, raw, overlay, key="verify")
        if rec["verdict"] == detect.VERDICT_APPEAL:
            if st.button("📨 Open a citizen appeal for this site"):
                rec = detect.append_audit_event(dict(rec), "system", "PENDING_CITIZEN_PROOF",
                                                "Routed to citizen appeal: " + rec["qc_notes"][0])
                save_record(rec, overlay, raw)
                st.success(f"Appeal opened. The citizen can upload proof in Citizen Corner using ID **{rec['sample_id']}**.")
        else:
            if st.button("💾 Save to audit queue"):
                save_record(rec, overlay, raw)
                st.success("Saved.")

# --- page: auditor ---------------------------------------------------------------------
elif page.startswith("📋"):
    st.title("Auditor queue")
    recs = load_records()
    if not recs:
        st.info("No records yet. Run a verification first.")
        st.stop()
    rows = [{"sample_id": k, "verdict": r.get("verdict", "—"), "workflow": workflow_status(r),
             "qc_status": r["qc_status"], "confidence": r["confidence"], "area_m2": r["pv_area_sqm_est"],
             "zone_sqft": r["buffer_radius_sqft"], "hash_ok": detect.verify_record(r)} for k, r in recs.items()]
    df = pd.DataFrame(rows)
    pend = df["workflow"].eq("CITIZEN_PROOF_SUBMITTED").sum()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Sites", len(df))
    c2.metric("Verified", int((df["verdict"] == detect.VERDICT_VERIFIED).sum()))
    c3.metric("Needs appeal", int((df["verdict"] == detect.VERDICT_APPEAL).sum()))
    c4.metric("Proof awaiting review", int(pend))
    st.dataframe(df.sort_values("workflow", key=lambda s: s.ne("CITIZEN_PROOF_SUBMITTED")),
                 width="stretch", hide_index=True)

    sid = st.selectbox("Inspect record", list(recs))
    rec = recs[sid]
    raw_p, ov_p = os.path.join(IMG_DIR, f"{sid}.png"), os.path.join(AUDIT_DIR, f"{sid}_audit.jpg")
    show_result(rec, cv2.imread(raw_p) if os.path.exists(raw_p) else None,
                cv2.imread(ov_p) if os.path.exists(ov_p) else None, key="audit")

    st.subheader("Workflow")
    proof = os.path.join(UPLOAD_DIR, f"{sid}_proof.jpg")
    status = workflow_status(rec)
    if status == "CITIZEN_PROOF_SUBMITTED" and os.path.exists(proof):
        st.image(proof, caption="Citizen-submitted proof", width=360)
        b1, b2 = st.columns(2)
        if b1.button("✅ Accept: solar installed"):
            save_record(detect.append_audit_event(rec, "auditor", "AUDITOR_ACCEPTED", "Solar confirmed from citizen proof"))
            st.rerun()
        if b2.button("❌ Reject proof"):
            save_record(detect.append_audit_event(rec, "auditor", "AUDITOR_REJECTED", "Proof insufficient"))
            st.rerun()
    elif status == "AI_DECISION" and rec.get("verdict") != detect.VERDICT_VERIFIED:
        if st.button("🚩 Flag for citizen proof"):
            save_record(detect.append_audit_event(rec, "auditor", "PENDING_CITIZEN_PROOF", "Flagged by auditor"))
            st.rerun()
    else:
        st.write(f"Current state: **{status}**")
    if rec.get("audit_trail"):
        st.dataframe(pd.DataFrame(rec["audit_trail"]), width="stretch", hide_index=True)

    pdf_path = os.path.join(REPORT_DIR, f"{sid}_audit.pdf")
    generate_pdf(rec, pdf_path)
    with open(pdf_path, "rb") as f:
        st.download_button("⬇️ Download PDF report", f, file_name=f"{sid}_audit.pdf")

# --- page: citizen ---------------------------------------------------------------------
elif page.startswith("🏡"):
    st.title(f"🏡 {L['mode_citizen']}")
    cid = st.text_input("Consumer / sample ID", placeholder="e.g. site_solar_3")
    if cid:
        recs = load_records()
        if cid not in recs:
            st.warning("ID not found.")
            st.stop()
        rec = recs[cid]
        verdict_banner(rec)
        status = workflow_status(rec)
        if rec.get("verdict") == detect.VERDICT_VERIFIED or status == "AUDITOR_ACCEPTED":
            st.success("Your installation is verified. No action needed.")
        elif status == "CITIZEN_PROOF_SUBMITTED":
            st.info("Your proof was received and is waiting for an auditor.")
        else:
            st.write("Reason: " + (rec.get("qc_notes") or ["—"])[0])
            proof = st.file_uploader(L["upload_label"], type=["jpg", "jpeg", "png"])
            if proof and st.button("Submit appeal", type="primary"):
                img = cv2.imdecode(np.frombuffer(proof.getvalue(), np.uint8), cv2.IMREAD_COLOR)
                cv2.imwrite(os.path.join(UPLOAD_DIR, f"{cid}_proof.jpg"), img)
                save_record(detect.append_audit_event(rec, "citizen", "CITIZEN_PROOF_SUBMITTED", "Photo proof uploaded"))
                st.success("Appeal filed. An auditor will review it.")

# --- page: about -------------------------------------------------------------------------
else:
    st.title("How SūryaNetra works")
    how_it_works()
    st.markdown("Source and evaluation: [github.com/sanchita-suni/SuryaNetra](https://github.com/sanchita-suni/SuryaNetra)")
