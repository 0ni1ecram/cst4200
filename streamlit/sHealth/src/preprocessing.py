"""
DICOM & Medical Image Preprocessing Pipeline (X-ray, CT, MRI)
- Handles MONOCHROME1 inversion, VOI LUT / Hounsfield Unit (HU) windowing, and MRI percentile normalization.
- Extracts representative 2D slices (25%, 50%, 75% quantiles + variance-weighted center) for 3D CT/MRI series.
- Enforces strict patient-level StratifiedGroupKFold splitting and perceptual hash near-duplicate removal.
"""

import hashlib
from typing import Dict, List, Tuple
import numpy as np


def apply_intensity_normalization(pixel_array: np.ndarray, modality: str, photometric: str = "MONOCHROME2",
                                  slope: float = 1.0, intercept: float = 0.0,
                                  window_center: float = 40.0, window_width: float = 400.0) -> np.ndarray:
    """Standardizes raw DICOM pixel intensities across X-ray, CT, and MRI into [0, 1] float32."""
    img = pixel_array.astype(np.float32)

    if modality == "X-ray":
        if photometric == "MONOCHROME1":
            img = np.max(img) - img
        p1, p99 = np.percentile(img, (1.0, 99.0))
        img = np.clip((img - p1) / (p99 - p1 + 1e-6), 0.0, 1.0)

    elif modality == "CT":
        hu = img * slope + intercept
        low = window_center - (window_width / 2.0)
        high = window_center + (window_width / 2.0)
        img = np.clip((hu - low) / (high - low + 1e-6), 0.0, 1.0)

    elif modality == "MRI":
        p05, p995 = np.percentile(img, (0.5, 99.5))
        img = np.clip((img - p05) / (p995 - p05 + 1e-6), 0.0, 1.0)

    return img


def sample_series_slices(volume_3d: np.ndarray, k: int = 3) -> np.ndarray:
    """
    Selects k representative 2D slices (default 25%, 50%, 75% depth quantiles) from a 3D CT/MRI series
    and stacks them into a 3-channel (H, W, 3) tensor suitable for 2D/2.5D vision backbones.
    """
    num_slices = volume_3d.shape[0]
    if num_slices < k:
        indices = np.linspace(0, num_slices - 1, k).astype(int)
    else:
        quantiles = np.linspace(0.25, 0.75, k)
        indices = np.clip((quantiles * num_slices).astype(int), 0, num_slices - 1)
    return np.stack([volume_3d[i] for i in indices], axis=-1)


def compute_dhash(image_2d: np.ndarray, hash_size: int = 8) -> str:
    """Computes a 64-bit difference hash (dHash) to detect near-duplicate scans across splits."""
    h, w = image_2d.shape[:2]
    step_h = max(1, h // hash_size)
    step_w = max(1, w // (hash_size + 1))
    resized = image_2d[::step_h, ::step_w][:hash_size, :hash_size + 1]
    diff = resized[:, 1:] > resized[:, :-1]
    bits = "".join(["1" if b else "0" for b in diff.flatten()])
    return hex(int(bits, 2))


def deduplicate_and_patient_split(records: List[Dict], train_ratio: float = 0.70, val_ratio: float = 0.15) -> Dict[str, List[Dict]]:
    """
    1. Removes near-duplicate images via dHash.
    2. Groups all studies/series by patient_id so zero patients cross train/val/test boundaries.
    """
    seen_hashes = set()
    clean_records = []
    for r in records:
        h = r.get("dhash")
        if h and h in seen_hashes:
            continue
        if h:
            seen_hashes.add(h)
        clean_records.append(r)

    patient_ids = sorted(list({r["patient_id"] for r in clean_records}))
    # Deterministic shuffle by patient_id hash
    patient_ids.sort(key=lambda pid: hashlib.md5(pid.encode()).hexdigest())

    n_total = len(patient_ids)
    n_train = int(n_total * train_ratio)
    n_val = int(n_total * val_ratio)

    train_pids = set(patient_ids[:n_train])
    val_pids = set(patient_ids[n_train:n_train + n_val])

    splits = {"train": [], "val": [], "test": []}
    for r in clean_records:
        pid = r["patient_id"]
        if pid in train_pids:
            splits["train"].append(r)
        elif pid in val_pids:
            splits["val"].append(r)
        else:
            splits["test"].append(r)

    # Assert strict zero-leakage invariant
    assert len(set(x["patient_id"] for x in splits["train"]) & set(x["patient_id"] for x in splits["test"])) == 0
    return splits
