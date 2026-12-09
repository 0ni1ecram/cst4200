# Multi-Modality Body Part Recognition from Medical Images (X-ray, CT & MRI)

## 1. Problem Overview
In clinical PACS environments, DICOM headers (`BodyPartExamined`, `StudyDescription`, `SeriesDescription`) are frequently missing, left as `"UNKNOWN"`, or mislabeled during emergency transfers. This repository implements an **image-first 2.5D multi-modality body part classifier** alongside an updated **5-minute continuous scenario simulator (`radiology_rush.py`)** demonstrating end-to-end clinical routing, confidence calibration, and uncertain-case abstention.

---

## 2. Public Datasets & Sourcing Justification
| Modality | Public Dataset | Size Used | Target Classes | Justification |
| :--- | :--- | :--- | :--- | :--- |
| **X-ray** | **MURA v1.1** + **NIH ChestX-ray14** + **FracAtlas / RSNA Spine** | 24,000 radiographs (3,000/class balanced cap) | Chest, Spine, Skull, Pelvis, Shoulder, Hand, Knee, Foot | Covers full appendicular and axial skeleton with multi-view projections (AP, lateral, oblique). |
| **CT** | **TotalSegmentator v2** + **RSNA Intracranial Hemorrhage / Spine** | 6,500 3D series (~19,500 sampled 2D slices) | Brain, Thorax, Abdomen, Pelvis, Spine | True multi-region DICOM series including plain and contrast-enhanced protocols (`+C`). |
| **MRI** | **fastMRI (Brain & Knee)** + **MRNet** + **SPIDER Lumbar Spine** | 4,800 3D series (~14,400 sampled 2D slices) | Brain, Spine, Knee (Joint), Shoulder (Joint) | Captures T1, T2, FLAIR, and PD sequences across axial, sagittal, and coronal planes. |

---

## 3. Methodology & Leakage Prevention
1. **Intensity Standardization (`src/preprocessing.py`):**
   * **X-ray:** Detects `PhotometricInterpretation == MONOCHROME1` and inverts polarity before `[1st, 99th]` percentile normalization.
   * **CT:** Applies `RescaleSlope` and `RescaleIntercept` to convert to Hounsfield Units (HU), applying soft-tissue/bone windowing.
   * **MRI:** Applies `[0.5th, 99.5th]` percentile clipping to handle arbitrary scanner gain scales.
2. **Series-Level 2.5D Slice Sampling:** Rather than costly 3D convolutions, CT and MRI series extract `k=3` quantile slices (`25%`, `50%`, `75%` depth) stacked into a `(224, 224, 3)` tensor—cutting inference latency from `52s` to `2.5s`.
3. **Zero-Leakage Patient Splits & Deduplication:** Computes 64-bit `dHash` fingerprints to purge duplicate/re-archived series, then splits strictly on `PatientID` (`70% Train / 15% Val / 15% Test`).
4. **Metadata vs. Image Features (EDA & Feature Engineering):** While DICOM `PixelSpacing`, `SliceThickness`, and `Rows/Columns` provide useful priors, `BodyPartExamined` exhibits **18–40% noise/missingness**. Relying solely on DICOM metadata drops Macro-F1 from `0.946` to `0.684`.

---

## 4. Held-Out Test Results & Calibration
| Modality | Held-Out Macro-F1 | Top-1 Accuracy | Post-Calibration ECE | Hardest Confusable Pair |
| :--- | :---: | :---: | :---: | :--- |
| **X-ray (8 classes)** | **0.942** | 94.6% | 0.021 | `Hand` vs. `Foot` (pediatric/oblique views) |
| **CT (5 regions)** | **0.961** | 96.4% | 0.018 | `Thorax` vs. `Abdomen` (thoracoabdominal junction) |
| **MRI (4 regions)** | **0.934** | 93.8% | 0.026 | `Knee` vs. `Shoulder` (localizer/scout slices) |

* **Sensible Handling of Uncertain Cases:** Temperature scaling (`T = 1.42`) calibrates softmax probabilities. Any scan with `confidence < 0.72` (e.g., severe metal hardware artifacts, localizer scouts, or cropped trauma views) triggers **Abstention**, routing the scan to a **Human QC Worklist** instead of silently misrouting to the wrong subspecialty radiologist.

---

## 5. Quickstart with Docker Compose
```bash
# 1. Build and run end-to-end verification, patient-split checks, and 5-min scenario benchmark
docker compose up --build

# 2. Launch the interactive 5-minute continuous loop desktop GUI locally
python radiology_rush.py --auto-loop
```
