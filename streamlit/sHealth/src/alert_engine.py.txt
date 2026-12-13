from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional
import json
import urllib.request

SUBSPECIALTY_MAP: Dict[str, str] = {
    "Brain": "Neuroradiology",
    "Skull": "Neuroradiology",
    "Spine": "Neuroradiology / MSK",
    "Chest": "Thoracic / Body",
    "Thorax": "Thoracic / Body",
    "Abdomen": "Abdominal / Body",
    "Pelvis": "Body / MSK",
    "Shoulder": "Musculoskeletal (MSK)",
    "Shoulder (Joint)": "Musculoskeletal (MSK)",
    "Hand": "Musculoskeletal (MSK)",
    "Knee": "Musculoskeletal (MSK)",
    "Knee (Joint)": "Musculoskeletal (MSK)",
    "Foot": "Musculoskeletal (MSK)",
}


@dataclass
class DoctorAlert:
    alert_id: str
    timestamp: str
    scan_id: str
    modality: str
    severity: str          # CRITICAL, WARNING, INFO
    target_doctor: str     # Subspecialty on-call team
    title: str
    brief_explanation: str
    acknowledged: bool = False


class ClinicalAlertEngine:
    def __init__(self, webhook_url: Optional[str] = None):
        self.webhook_url = webhook_url
        self.alerts: List[DoctorAlert] = []
        self._counter = 0

    def evaluate_scan(self, scan, now: float) -> Optional[DoctorAlert]:
        """Generates a doctor alert with a brief analysis explanation when action is needed."""
        subspecialty = SUBSPECIALTY_MAP.get(scan.predicted_body_part, "General Radiology")
        header_mismatch = scan.dicom_header_tag != scan.predicted_body_part.upper()
        rem_sla = scan.remaining_sla(now)

        severity = None
        title = ""
        explanation = ""

        # 1. Uncertain / OOD Abstention Alert
        if scan.routing_status == "UNCERTAIN_REVIEW":
            severity = "WARNING"
            title = f"Human QC Required: {scan.scan_id} ({scan.modality})"
            reason = "possible metal artifact/OOD view" if scan.is_corrupted_or_ood else "borderline visual features"
            explanation = (
                f"AI predicted '{scan.predicted_body_part}' with calibrated confidence {scan.confidence:.2f} "
                f"(below 0.72 threshold) due to {reason}. DICOM tag read '{scan.dicom_header_tag}'. "
                f"Abstained from auto-routing to prevent silent misrouting; awaiting radiologist verification."
            )
            subspecialty = "Human QC / Lead Radiologist"

        # 2. Urgent SLA / STAT Alert
        elif rem_sla < 35.0 or scan.priority_boosted:
            severity = "CRITICAL"
            title = f"STAT / SLA Risk: {scan.scan_id} -> {scan.predicted_body_part}"
            explanation = (
                f"{scan.modality} scan classified as {scan.predicted_body_part} (Conf {scan.confidence:.2f}). "
                f"Only {max(0.0, rem_sla):.0f}s remaining on SLA window. "
                f"Escalated to top of {subspecialty} worklist for immediate read."
            )

        # 3. Corrupted DICOM Header Override Alert
        elif header_mismatch and scan.routing_status == "AUTO_ROUTED":
            severity = "INFO"
            title = f"DICOM Header Override: {scan.scan_id} -> {scan.predicted_body_part}"
            explanation = (
                f"Incoming DICOM BodyPartExamined tag was '{scan.dicom_header_tag}', which conflicts with "
                f"visual anatomy. Image-first model classified {scan.modality} as {scan.predicted_body_part} "
                f"(Conf {scan.confidence:.2f}) and auto-routed to {subspecialty}."
            )

        if not severity:
            return None

        self._counter += 1
        alert = DoctorAlert(
            alert_id=f"ALT-{self._counter:04d}",
            timestamp=datetime.now().strftime("%H:%M:%S"),
            scan_id=scan.scan_id,
            modality=scan.modality,
            severity=severity,
            target_doctor=f"On-Call {subspecialty}",
            title=title,
            brief_explanation=explanation,
        )
        self.alerts.insert(0, alert)
        self.alerts = self.alerts[:50]  # Keep latest 50 alerts in memory

        if self.webhook_url and severity in ("CRITICAL", "WARNING"):
            self._dispatch_webhook(alert)

        return alert

    def acknowledge(self, alert_id: str):
        for a in self.alerts:
            if a.alert_id == alert_id:
                a.acknowledged = True
                break

    def _dispatch_webhook(self, alert: DoctorAlert):
        """Non-blocking JSON webhook for Slack, MS Teams, or Hospital Pager API."""
        payload = json.dumps({
            "text": f"[{alert.severity}] {alert.title}\nRecipient: {alert.target_doctor}\nAnalysis: {alert.brief_explanation}"
        }).encode("utf-8")
        req = urllib.request.Request(
            self.webhook_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=2)
        except Exception:
            pass