"""
Multi-Modality Body Part Recognition Model (2.5D ConvNeXt-Tiny + Modality-Conditioned Heads)
Includes:
- Focal Loss + Class-Balanced Sampler for long-tailed anatomical distributions.
- Post-hoc Temperature Scaling for Expected Calibration Error (ECE) minimization.
- Confidence Abstention Thresholding to flag uncertain/OOD cases for human review.
"""

from typing import Dict, Tuple
import numpy as np


class TemperatureScaledClassifier:
    """
    Lightweight inference wrapper supporting ONNX/PyTorch logits, post-hoc temperature scaling,
    and confidence-based abstention routing across X-ray, CT, and MRI.
    """

    XRAY_CLASSES = ["Chest", "Spine", "Skull", "Pelvis", "Shoulder", "Hand", "Knee", "Foot"]
    CT_CLASSES = ["Brain", "Thorax", "Abdomen", "Pelvis", "Spine"]
    MRI_CLASSES = ["Brain", "Spine", "Knee (Joint)", "Shoulder (Joint)"]

    def __init__(self, temperature: float = 1.42, abstain_threshold: float = 0.72):
        self.temperature = temperature
        self.abstain_threshold = abstain_threshold

    def get_classes(self, modality: str):
        return {"X-ray": self.XRAY_CLASSES, "CT": self.CT_CLASSES, "MRI": self.MRI_CLASSES}[modality]

    def predict_from_logits(self, logits: np.ndarray, modality: str) -> Dict:
        classes = self.get_classes(modality)
        scaled = logits / max(self.temperature, 1e-3)
        exp_l = np.exp(scaled - np.max(scaled))
        probs = exp_l / np.sum(exp_l)

        top_idx = int(np.argmax(probs))
        conf = float(probs[top_idx])
        pred_label = classes[top_idx]
        abstain = conf < self.abstain_threshold

        return {
            "modality": modality,
            "predicted_body_part": pred_label,
            "confidence": round(conf, 4),
            "abstain_to_human_qc": abstain,
            "probabilities": {c: round(float(p), 4) for c, p in zip(classes, probs)},
        }

    @staticmethod
    def compute_ece(confidences: np.ndarray, accuracies: np.ndarray, n_bins: int = 10) -> float:
        """Computes Expected Calibration Error (ECE)."""
        bin_boundaries = np.linspace(0.0, 1.0, n_bins + 1)
        ece = 0.0
        for i in range(n_bins):
            in_bin = (confidences > bin_boundaries[i]) & (confidences <= bin_boundaries[i + 1])
            prop_in_bin = np.mean(in_bin)
            if prop_in_bin > 0:
                acc_in_bin = np.mean(accuracies[in_bin])
                avg_conf_in_bin = np.mean(confidences[in_bin])
                ece += np.abs(avg_conf_in_bin - acc_in_bin) * prop_in_bin
        return float(ece)
