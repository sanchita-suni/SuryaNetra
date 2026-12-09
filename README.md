# 🛰️ SūryaNetra: remote verification of rooftop solar for PM Surya Ghar

**Author:** Sanchita Sunil · EcoInnovators Ideathon 2026 · [MIT License](LICENSE)

**Live demo:** **[suryanetra.streamlit.app](https://suryanetra.streamlit.app/)** · demo mode needs no API key · try a case directly: [verified](https://suryanetra.streamlit.app/?demo=demo_verified_1) · [needs appeal](https://suryanetra.streamlit.app/?demo=demo_appeal_1)
**Video walkthrough:** [Google Drive](https://drive.google.com/file/d/1WTkHUNNKU_nXKkVvq3th43Rs0rbY_zj8/view?usp=sharing)

| VERIFIED: panels inside the buffer | NEEDS APPEAL: panels 14 m from the pin |
| :---: | :---: |
| ![Verified sample](Artefacts/screenshots/app_demo_verified_1.png) | ![Needs-appeal sample](Artefacts/screenshots/app_demo_appeal_1.png) |

---

## 1. Problem

*PM Surya Ghar: Muft Bijli Yojana* subsidises rooftop solar for one crore households. Before a subsidy is
released, someone has to confirm that panels were actually installed at the claimed address. Field
inspections are slow, expensive and uneven across DISCOMs. The challenge asks one question for each
coordinate: **"Has a rooftop solar system actually been installed here?"** The answer must be
auditable, not just accurate.

Two things make it hard:

- **GPS / geocoding drift.** The claimed coordinates often land on the street or a neighbour's roof, not the
  centre of the right roof.
- **Imagery conditions.** Tree cover, shadows, water tanks and low resolution hide or imitate panels.

## 2. Pipeline

```mermaid
flowchart LR
    A["Coordinates<br/>(xlsx or single lat/lon)"] --> B["Tile fetch<br/>Google Static Maps, z20, 640×640"]
    B --> C["YOLOv8n detection<br/>conf ≥ 0.10 shown, ≥ 0.35 counts"]
    C --> D{"Box overlaps<br/>1200 / 2400 sq ft buffer?"}
    D -- yes --> E["Area estimate<br/>latitude-aware m/px,<br/>overlapping boxes merged"]
    D -- "no, but panels ≤ 20 m" --> G
    D -- "no panels nearby" --> F
    E --> F["QC verdict<br/>VERIFIED / NOT VERIFIED / NEEDS APPEAL"]
    F --> H["JSON audit record<br/>+ SHA-256 integrity hash"]
    G["NEEDS APPEAL<br/>(drift, shadow, weak signal)"] --> H
    H --> I["Citizen appeal<br/>photo proof → auditor decision<br/>(hash-chained audit trail)"]
```

| Step | What it does | Code |
| :--- | :--- | :--- |
| Fetch | 640×640 satellite tile at zoom 20 around the pin. The API key comes from `GOOGLE_MAPS_API_KEY` (env var or Streamlit secrets). | [`fetch_pipeline.py`](Pipeline_code/fetch_pipeline.py) |
| Detect | Fine-tuned YOLOv8n, one class `solarpanel`. Boxes in the Google footer strip, edge-truncated boxes and slivers are dropped. | [`detect.py`](Pipeline_code/detect.py) |
| Buffer check | The spec defines circles of **area** 1200 sq ft (r = 5.96 m) and 2400 sq ft (r = 8.42 m). A panel counts if **any part** of its box overlaps the circle, which absorbs small drift. Only boxes that reach the 0.35 threshold themselves count. | `analyse()` |
| Area | Web-Mercator scale `156543.03392 · cos(lat) / 2^zoom` m/px (≈0.131 m/px in Delhi, ≈0.147 m/px in Kochi). Uses the union of the evidence boxes touching the selected buffer, so duplicate boxes are not double counted. | `analyse()` |
| QC verdict | **VERIFIED**: evidence inside a buffer. **NOT VERIFIED**: clear view, nothing within 20 m. **NEEDS APPEAL**: dark/occluded imagery, a weak in-buffer signal, or panels 8.4–20 m away (likely drift). The challenge's `qc_status` (`VERIFIABLE` / `NOT_VERIFIABLE`) and `has_solar` are kept too. | `analyse()` |
| Audit record | Challenge-schema JSON plus all detections, scale, model hash and thresholds, sealed with a SHA-256 `integrity_hash`. Later human actions are appended as a hash-chained `audit_trail`, so tampering with either is detectable. | [`Prediction_files/`](Prediction_files) |
| Citizen appeal | NEEDS APPEAL cases go to *Citizen Corner* for photo proof, then to an auditor who accepts or rejects. | [`app.py`](Pipeline_code/app.py) |

## 3. Data

| Dataset | Use | Licence |
| :--- | :--- | :--- |
| [solar-panels-1](https://universe.roboflow.com/sanchita-atuwz/solar-panels-ba8ty-auypg/dataset/1) (Roboflow Universe fork): 1,101 train / 162 val / 171 test images, 640×640 | **Training and evaluation of the shipped model**; demo images come from its test split | CC BY 4.0 |
| [LSGI547 Project](https://universe.roboflow.com/sanchita-atuwz/lsgi547-project-dec5v/dataset/1) (challenge Source 2) | Downloaded, not used by the shipped checkpoint | CC BY 4.0 |
| [Custom Workflow Object Detection](https://universe.roboflow.com/sanchita-atuwz/custom-workflow-object-detection-tgnqc-dw1wd/dataset/1) | Downloaded, not used by the shipped checkpoint | CC BY 4.0 |
| Google Maps Static API | Live imagery at inference time only | [Google Maps Platform Terms](https://cloud.google.com/maps-platform/terms): imagery is fetched per request with your own key. © Google and imagery providers |

The challenge lists three Roboflow sources (Alfred Weber Institute of Economics, LSGI547 Project, Piscinas Y
Tenistable). The checkpoint's own `train_args` show that the shipped `best.pt` was trained on
**solar-panels-1 only**. The Roboflow export pre-processing (stretch to 640×640) and offline augmentation
(3× copies with ±25° rotation and 0–2 px Gaussian blur) were applied to the train split only.

**Demo images.** Google's terms don't allow redistributing cached Static Maps tiles, and Esri World Imagery
tiles are licensed for use inside ArcGIS. So the bundled demo images are five crops from the
**solar-panels-1 test split (CC BY 4.0)**, listed with source file and crop window in
[`demo/samples/manifest.json`](demo/samples/manifest.json). They are not georeferenced. The buffer is drawn at a
nominal 0.15 m/px to show the decision logic, and no area is reported for them.

## 4. Training

- **Model:** YOLOv8n (3.0 M parameters, 8.1 GFLOPs), COCO-pretrained `yolov8n.pt`, single class `solarpanel`, imgsz 640, batch 16.
- **Schedule:** 30 epochs, run as two sessions because training was paused and resumed from `last.pt`:
  - epochs 1–12: [`results_epochs_01-12.csv`](Model_training_logs/results_epochs_01-12.csv)
  - epochs 13–30: [`results_epochs_13-30.csv`](Model_training_logs/results_epochs_13-30.csv). Ultralytics' resumed run only logs the epochs it trained, which is why the original `results.csv` started at epoch 13.
- **Augmentation (online):** rotation ±25°, HSV value 0.4 / saturation 0.7, horizontal flip 0.5, mosaic 1.0. Script: [`train.py`](Pipeline_code/train.py).
- **Hardware:** single laptop. Training curves: [`results.png`](Model_training_logs/results.png).

## 5. Results

### 5.1 Detector (box-level, `yolo val`, imgsz 640, IoU 0.7)

| Split | Images | Boxes | Precision | Recall | mAP@0.5 | mAP@0.5:0.95 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Validation (used for model selection and threshold tuning) | 162 | 780 | 0.893 | 0.788 | 0.856 | 0.493 |
| **Test (held out, never used for tuning)** | 171 | 605 | **0.928** | **0.871** | **0.904** | **0.483** |

The validation row reproduces the metrics stored in the checkpoint (epoch 30 of the resumed run) exactly.
*The model card PDF quotes P 0.884 / R 0.796. Those figures don't match any epoch in the logs and can't be
reproduced from `best.pt`. The table above supersedes them.* Test mAP@0.5 is higher than validation; with
fewer than 200 images per split, expect a few points of noise either way. Neither split contains images
without panels, so these numbers say nothing about false alarms on empty roofs.

**Verification threshold.** On the validation split, F1 peaks at 0.840 at conf 0.364 (0.833 at the old 0.40),
so `VERIFY_CONF` is set to **0.35**.

### 5.2 End-to-end site verification (whole pipeline)

> ⚠️ **Tiny set: 7 sites.** These are the challenge sample coordinates. The ground truth is my own visual
> inspection of each tile (not field data), and these same sites were used while debugging.
> Treat this table as a sanity check, not an accuracy estimate.

| Site | What the tile actually shows | Expected | Pipeline (v2) | v1 (submitted) |
| :--- | :--- | :--- | :--- | :--- |
| site_solar_1 | Airport taxiway (Kochi). **No panels anywhere in the tile** | NOT VERIFIED | NOT VERIFIED ✅ | has_solar = false |
| site_solar_2 | Pin on a road edge; panels on the roof 12.7 m north | NEEDS APPEAL | NEEDS APPEAL ✅ | has_solar = **true**, for the wrong reason (see §6) |
| site_solar_3 | Pin on a blue roof; panels 12.1 m south-east | NEEDS APPEAL | NEEDS APPEAL ✅ | has_solar = false |
| site_empty_1 | Monument, no panels | NOT VERIFIED | NOT VERIFIED ✅ | false |
| site_empty_2 | Road junction | NOT VERIFIED | NOT VERIFIED ✅ | false |
| site_shadow | Dense tree canopy (mean brightness 34) | NEEDS APPEAL | NEEDS APPEAL ✅ | NOT_VERIFIABLE |
| site_appeal | Open ground under tree shadow | NOT VERIFIED | NOT VERIFIED ✅ | false |

The verdict matches the visual label at **7/7** sites. **None of the 7 pins has panels inside the
buffer**, so this set has no true positives and cannot measure recall or F1. A real end-to-end estimate needs a
few hundred coordinates of field-verified installations and non-installations.

## 6. What changed in v2 (investigation of the failed "solar" sites)

- **site_solar_1 was a data problem, not a model problem.** The coordinate (10.1518, 76.4020) lands on a taxiway
  at Cochin International Airport. The zoom-20 tile contains no panels. The strongest raw detection
  (conf 0.05) sits on the Google attribution text. "No solar" was the correct answer.
- **site_solar_3 was a policy outcome.** The detector found the panels (0.70), but 12.1 m from the pin, outside
  the 8.42 m radius of the 2400 sq ft buffer the challenge mandates. The old code returned a flat "no". v2 adds
  **NEEDS APPEAL** for verified panels within 20 m of the pin. These cases go to a human and are never
  auto-verified. 20 m is a policy choice about typical urban geocoding error, not a value fitted to data.
  These sites motivated the rule, so the 7-site table above doesn't validate it.
- **Logic bug: site_solar_2's "pass" was spurious.** The confidence gate used the image-wide maximum (0.64),
  while the buffer test accepted any box ≥ 0.10. A 0.12-confidence box touching the buffer "verified" the site,
  even though the real panels are 12.7 m away. v2 makes each box pass the threshold on its own before it can count.
- **Area bug.** v1 summed every box in the image, including overlapping duplicates and low-confidence boxes,
  which gave 1,109 m² for site_solar_2. v2 measures the union of the evidence boxes touching the selected buffer,
  as the spec asks.
- **Threshold** retuned on the validation split (0.40 → 0.35, see §5.1).
- **Robustness:** sites missing from the coordinates file are skipped instead of silently scaled at India's
  centroid. Overlay colours are fixed (OpenCV is BGR). The model's SHA-256 and thresholds are written into
  every record.

## 7. Run it locally

```bash
git clone https://github.com/sanchita-suni/SuryaNetra.git
cd SuryaNetra
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt                         # Python 3.11, CPU-only PyTorch
streamlit run Pipeline_code/app.py
```

The app starts in **demo mode**. To verify live coordinates, add a Google Maps Static API key, using either:

```bash
export GOOGLE_MAPS_API_KEY="..."                         # Windows: set GOOGLE_MAPS_API_KEY=...
# or: cp .streamlit/secrets.toml.example .streamlit/secrets.toml and edit it (git-ignored)
```

Key setup in Google Cloud Console:
- Enable the **Maps Static API** and billing on the project.
- Under *API restrictions*, allow only the Maps Static API.
- Leave *Application restrictions* on **None**. HTTP-referrer restrictions block server-side calls.

On a public deployment, also set a daily request quota for the Maps Static API. The app limits live lookups to
10 per browser session, but a reload resets that limit, so the quota is what actually protects your billing. If
a lookup fails, the app shows Google's own error message with a suggested fix.

**Batch run (challenge format):** an xlsx with `sample_id, latitude, longitude`. Writes JSON to `Prediction_files/` and overlays to `output/audits/`.

```bash
python Pipeline_code/fetch_pipeline.py --input input/coordinates.xlsx --images output/images
python Pipeline_code/detect.py        --input input/coordinates.xlsx --images output/images --out output
```

**Reproduce the detector metrics** (with the Roboflow export unpacked locally):

```bash
yolo val model=Trained_model_file/best.pt data=path/to/solar-panels-1/data.yaml split=val  imgsz=640
yolo val model=Trained_model_file/best.pt data=path/to/solar-panels-1/data.yaml split=test imgsz=640
```

Deep link to a demo case: `…/?demo=demo_appeal_1`.

## 8. Limitations

- **Tree cover and shadow lower recall.** Occluded panels are missed. Dark tiles are routed to appeal (brightness check), but partial canopy is not detected.
- **Tile resolution.** About 0.13–0.15 m/px at zoom 20 across India, so one PV module is roughly 7×12 px. Small 1–2 kW systems sit near the detection limit, and Google imagery can be months or years old (capture date unknown).
- **Box-based area** overestimates tilted or diagonal arrays, because the bounding box includes gaps between rows. A segmentation model would fix this.
- **Fixed buffer geometry.** The 1200/2400 sq ft circles fit single houses. Large institutional roofs and apartment blocks put panels outside them, and those cases rely on the appeal path.
- **Domain gap.** Training and test images come from one Roboflow dataset of dense urban rooftops, largely non-Indian. Sloped tiled roofs (e.g. Mangalore tiles) and rural India are under-represented, and there are no negative-only images.
- **Small end-to-end evaluation** (7 sites, no in-buffer positives). See §5.2.
- **Demo persistence.** On Streamlit Cloud, appeals and records live on an ephemeral disk and reset when the app restarts.

## 9. Repository layout

```
Pipeline_code/        app.py (Streamlit UI), detect.py (verification logic), fetch_pipeline.py, report.py (PDF), train.py, i18n.py
Trained_model_file/   best.pt (YOLOv8n, 6 MB)
Model_training_logs/  per-epoch CSVs (1–12, 13–30), curves, confusion matrices
Model_card/           Model_card.pdf
Prediction_files/     JSON audit records for the 7 sample sites (v2 logic)
Artefacts/            UI screenshots and pipeline figures
demo/samples/         CC BY 4.0 demo images + manifest (source, crop, licence)
Environment_details/  requirements.txt, environment.yml, python_version.txt
input/                coordinates.xlsx (sample sites)
```

## 10. Credits

- **Sanchita Sunil**: design, model training, pipeline and app.
- Datasets: Roboflow Universe contributors (CC BY 4.0), as listed in §3. Detector: [Ultralytics YOLOv8](https://github.com/ultralytics/ultralytics) (AGPL-3.0).
- Problem statement: EcoInnovators Ideathon 2026.

> **Licence note:** this repository's code is MIT. The Ultralytics library and the `best.pt` weights derived from it are
> AGPL-3.0, so redistributing a modified detector as a network service carries AGPL obligations.
