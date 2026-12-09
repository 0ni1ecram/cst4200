#!/usr/bin/env python3
"""
Radiology Rush: Multi-Modality Body Part Recognition & MLOps Simulator
Supports X-ray, CT, and MRI series-level body part recognition, confidence calibration,
uncertain case abstention routing, and automated 5-minute continuous scenario loops.

Usage:
    python radiology_rush.py              # Launches native desktop GUI (tkinter)
    python radiology_rush.py --cli        # Launches zero-dependency terminal CLI mode
    python radiology_rush.py --auto-loop  # Starts immediately in 5-min continuous scenario loop
"""

import argparse
import os
import random
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass
class MedicalScan:
    scan_id: str
    modality: str          # X-ray, CT, MRI
    true_body_part: str    # Ground-truth anatomical region
    dicom_header_tag: str  # Often missing, noisy, or mislabeled
    is_contrast: bool
    is_corrupted_or_ood: bool
    arrival_time: float
    sla_limit: float = 120.0
    stage: str = "INGESTION"  # INGESTION -> PREPROC -> BODYPART_AI -> WORKLIST -> DONE
    stage_progress: float = 0.0
    predicted_body_part: str = "Pending..."
    confidence: float = 0.0
    routing_status: str = "NORMAL"  # NORMAL, AUTO_ROUTED, UNCERTAIN_REVIEW, STAT_OVERRIDE
    priority_boosted: bool = False
    completed_time: Optional[float] = None
    breached: bool = False
    misrouted: bool = False

    def elapsed(self, now: float) -> float:
        end = self.completed_time if self.completed_time is not None else now
        return max(0.0, end - self.arrival_time)

    def remaining_sla(self, now: float) -> float:
        return self.sla_limit - self.elapsed(now)


class MultiModalityPipelineSim:
    UPGRADES: Dict[str, Dict] = {
        "streaming_cstore": {
            "name": "Streaming C-STORE",
            "cost": 150,
            "desc": "Series-level triggers + RAM disk (cuts ingestion 30s -> 4s)",
            "purchased": False,
        },
        "gpu_voi_preproc": {
            "name": "GPU VOI LUT & Slice Sampler",
            "cost": 200,
            "desc": "MONOCHROME1 fix, HU windowing & k-slice sampling (22s -> 3s)",
            "purchased": False,
        },
        "tensorrt_multimodal": {
            "name": "TensorRT Multi-Modal Net",
            "cost": 300,
            "desc": "FP16 ConvNeXt/Swin body-part classifier (cuts inference 55s -> 2.5s)",
            "purchased": False,
        },
        "temp_scaling": {
            "name": "Temperature Scaling + Abstain",
            "cost": 160,
            "desc": "Calibrates ECE <0.03; routes conf <0.72 to Human QC instead of misrouting",
            "purchased": False,
        },
        "metadata_fusion": {
            "name": "Image-First Override",
            "cost": 140,
            "desc": "Ignores noisy/missing DICOM BodyPartExamined tags; trusts visual features",
            "purchased": False,
        },
        "async_pacs_router": {
            "name": "Async PACS Subspecialty Router",
            "cost": 180,
            "desc": "Auto-routes Neuro/MSK/Body queues; speeds up radiologist reads by 45%",
            "purchased": False,
        },
    }

    SCENARIOS = [
        {
            "name": "1. Baseline Unoptimized Shift",
            "desc": "High DICOM header noise (40% missing/wrong tags), uncalibrated AI, slow CPU pipeline.",
            "upgrades": [],
            "noise_rate": 0.40,
            "ood_rate": 0.12,
            "spawn_interval": (10.0, 16.0),
        },
        {
            "name": "2. DICOM Metadata Corruption Surge",
            "desc": "Emergency trauma transfer with 75% missing/corrupted DICOM BodyPartExamined headers.",
            "upgrades": ["metadata_fusion", "streaming_cstore"],
            "noise_rate": 0.75,
            "ood_rate": 0.15,
            "spawn_interval": (9.0, 14.0),
        },
        {
            "name": "3. Uncertain / OOD & Artifact Stress Test",
            "desc": "Heavy metal implants, pediatric/scout views & contrast scans testing confidence abstention.",
            "upgrades": ["temp_scaling", "gpu_voi_preproc"],
            "noise_rate": 0.45,
            "ood_rate": 0.35,
            "spawn_interval": (9.0, 15.0),
        },
        {
            "name": "4. Full Production MLOps Deployment",
            "desc": "All 6 upgrades active: TensorRT FP16, calibrated abstention, image-first routing (<35s TAT).",
            "upgrades": list(UPGRADES.keys()),
            "noise_rate": 0.50,
            "ood_rate": 0.18,
            "spawn_interval": (7.5, 12.0),
        },
    ]

    MODALITY_SPECS = [
        # (Modality, True Body Part, Has Contrast Prob, SLA)
        ("X-ray", "Chest", 0.0, 90.0),
        ("X-ray", "Spine", 0.0, 110.0),
        ("X-ray", "Skull", 0.0, 90.0),
        ("X-ray", "Pelvis", 0.0, 110.0),
        ("X-ray", "Shoulder", 0.0, 120.0),
        ("X-ray", "Hand", 0.0, 120.0),
        ("X-ray", "Knee", 0.0, 120.0),
        ("X-ray", "Foot", 0.0, 120.0),
        ("CT", "Brain", 0.15, 90.0),
        ("CT", "Thorax", 0.45, 110.0),
        ("CT", "Abdomen", 0.55, 110.0),
        ("CT", "Pelvis", 0.50, 120.0),
        ("CT", "Spine", 0.10, 110.0),
        ("MRI", "Brain", 0.40, 120.0),
        ("MRI", "Spine", 0.30, 120.0),
        ("MRI", "Knee (Joint)", 0.10, 140.0),
        ("MRI", "Shoulder (Joint)", 0.15, 140.0),
    ]

    def __init__(self, seed: Optional[int] = None, auto_loop: bool = True):
        self.rng = random.Random(seed)
        self.auto_loop = auto_loop
        self.scenario_idx = 0
        self.loop_count = 1
        self.reset(scenario_idx=0)

    def reset(self, scenario_idx: Optional[int] = None):
        if scenario_idx is not None:
            self.scenario_idx = scenario_idx % len(self.SCENARIOS)
        sc = self.SCENARIOS[self.scenario_idx]

        self.now: float = 0.0
        self.shift_duration: float = 300.0  # 5-minute (300s) loop per scenario
        self.budget: int = 300
        self.score: int = 0
        self.misroute_fatigue: float = 0.0
        self.scan_counter: int = 2000
        self.next_spawn_in: float = 0.5
        self.active_scans: List[MedicalScan] = []
        self.completed_scans: List[MedicalScan] = []
        self.logs: List[str] = [
            f"[00:00] LOOP #{self.loop_count} | SCENARIO: {sc['name']}",
            f"[00:00] {sc['desc']}",
        ]
        self.upgrades = {k: {**v, "purchased": (k in sc["upgrades"])} for k, v in self.UPGRADES.items()}
        self._spawn_scan()
        self._spawn_scan()

    def log(self, msg: str):
        mins = int(self.now // 60)
        secs = int(self.now % 60)
        self.logs.append(f"[{mins:02d}:{secs:02d}] {msg}")
        if len(self.logs) > 50:
            self.logs = self.logs[-50:]

    def has_upgrade(self, key: str) -> bool:
        return self.upgrades[key]["purchased"]

    def buy_upgrade(self, key: str) -> bool:
        if key not in self.upgrades:
            return False
        u = self.upgrades[key]
        if u["purchased"]:
            return False
        if self.budget < u["cost"]:
            self.log(f"Insufficient budget for {u['name']} (${u['cost']}).")
            return False
        self.budget -= u["cost"]
        u["purchased"] = True
        self.log(f"DEPLOYED: {u['name']} (-${u['cost']}).")
        return True

    def boost_scan(self, scan_id: str) -> bool:
        for s in self.active_scans:
            if s.scan_id == scan_id and not s.priority_boosted:
                s.priority_boosted = True
                s.routing_status = "STAT_OVERRIDE"
                self.log(f"STAT OVERRIDE: {s.scan_id} bumped to top of subspecialty queue.")
                return True
        return False

    def resolve_uncertain_cases(self) -> int:
        resolved = 0
        for s in self.active_scans:
            if s.stage == "WORKLIST" and s.routing_status == "UNCERTAIN_REVIEW":
                s.predicted_body_part = s.true_body_part
                s.routing_status = "QC_VERIFIED"
                s.misrouted = False
                resolved += 1
        if resolved > 0:
            self.misroute_fatigue = max(0.0, self.misroute_fatigue - 6.0 * resolved)
            self.score += 30 * resolved
            self.log(f"HUMAN QC: Verified {resolved} uncertain scan(s) -> routed cleanly (+{30*resolved} pts).")
        else:
            self.log("HUMAN QC: No uncertain scans awaiting manual verification.")
        return resolved

    def _stage_duration(self, stage: str, modality: str) -> float:
        mod_factor = 0.6 if modality == "X-ray" else 1.0
        if stage == "INGESTION":
            base = 4.0 if self.has_upgrade("streaming_cstore") else 28.0
            return base * mod_factor
        if stage == "PREPROC":
            # Series-level k-slice sampling + VOI LUT windowing
            base = 3.0 if self.has_upgrade("gpu_voi_preproc") else 22.0
            return base * mod_factor
        if stage == "BODYPART_AI":
            base = 2.5 if self.has_upgrade("tensorrt_multimodal") else 52.0
            return base * mod_factor
        if stage == "WORKLIST":
            base = 10.0 if self.has_upgrade("async_pacs_router") else 20.0
            penalty = 1.0 + (self.misroute_fatigue / 100.0) * 1.3
            return base * penalty
        return 1.0

    def _spawn_scan(self):
        sc = self.SCENARIOS[self.scenario_idx]
        self.scan_counter += 1
        mod, body_part, contrast_prob, sla = self.rng.choice(self.MODALITY_SPECS)
        is_contrast = self.rng.random() < contrast_prob
        is_ood = self.rng.random() < sc["ood_rate"]

        # Simulate realistic DICOM metadata noise (missing, 'UNKNOWN', or wrong body part)
        if self.rng.random() < sc["noise_rate"]:
            wrong_parts = [p[1] for p in self.MODALITY_SPECS if p[1] != body_part]
            dicom_tag = self.rng.choice(["MISSING", "UNKNOWN", "PORTABLE", self.rng.choice(wrong_parts)])
        else:
            dicom_tag = body_part.upper()

        prefix = {"X-ray": "XR", "CT": "CT", "MRI": "MR"}[mod]
        scan = MedicalScan(
            scan_id=f"{prefix}-{self.scan_counter}",
            modality=mod,
            true_body_part=body_part,
            dicom_header_tag=dicom_tag,
            is_contrast=is_contrast,
            is_corrupted_or_ood=is_ood,
            arrival_time=self.now,
            sla_limit=sla,
        )
        self.active_scans.append(scan)
        c_tag = "+C" if is_contrast else "Plain"
        ood_tag = " [ARTIFACT/OOD]" if is_ood else ""
        self.log(f"INCOMING: {scan.scan_id} ({mod} {c_tag}) | DICOM Tag: '{dicom_tag}'{ood_tag}")

    def step(self, dt: float = 1.0):
        if self.is_finished():
            if self.auto_loop:
                self.loop_count += 1
                self.reset(scenario_idx=self.scenario_idx + 1)
            return

        sc = self.SCENARIOS[self.scenario_idx]
        dt = min(dt, self.shift_duration - self.now)
        self.now += dt
        self.misroute_fatigue = max(0.0, self.misroute_fatigue - 0.3 * dt)

        self.next_spawn_in -= dt
        if self.next_spawn_in <= 0:
            self._spawn_scan()
            low, high = sc["spawn_interval"]
            self.next_spawn_in = self.rng.uniform(low, high)

        worklist_scans = [s for s in self.active_scans if s.stage == "WORKLIST"]
        worklist_scans.sort(
            key=lambda s: (
                0 if s.priority_boosted else 1,
                0 if s.routing_status == "UNCERTAIN_REVIEW" else 1,
                s.arrival_time,
            )
        )
        rad_capacity = 2 if self.has_upgrade("async_pacs_router") else 1
        active_readers = {s.scan_id for s in worklist_scans[:rad_capacity]}

        for scan in list(self.active_scans):
            if scan.stage == "WORKLIST" and scan.scan_id not in active_readers:
                continue

            dur = self._stage_duration(scan.stage, scan.modality)
            scan.stage_progress += dt / dur

            if scan.stage_progress >= 1.0:
                scan.stage_progress = 0.0
                if scan.stage == "INGESTION":
                    scan.stage = "PREPROC"
                elif scan.stage == "PREPROC":
                    scan.stage = "BODYPART_AI"
                elif scan.stage == "BODYPART_AI":
                    scan.stage = "WORKLIST"
                    self._run_bodypart_inference(scan)
                elif scan.stage == "WORKLIST":
                    self._complete_scan(scan)

    def _run_bodypart_inference(self, scan: MedicalScan):
        has_cal = self.has_upgrade("temp_scaling")
        has_img_first = self.has_upgrade("metadata_fusion")

        # Determine base model accuracy and confidence
        if scan.is_corrupted_or_ood:
            acc_prob = 0.58
            raw_conf = self.rng.uniform(0.42, 0.68) if has_cal else self.rng.uniform(0.76, 0.94)
        else:
            # If relying on noisy DICOM metadata without Image-First Override, accuracy drops
            header_corrupt = scan.dicom_header_tag != scan.true_body_part.upper()
            if header_corrupt and not has_img_first:
                acc_prob = 0.72
                raw_conf = self.rng.uniform(0.68, 0.89)
            else:
                acc_prob = 0.965
                raw_conf = self.rng.uniform(0.86, 0.99)

        scan.confidence = raw_conf
        correct = self.rng.random() < acc_prob

        if correct:
            scan.predicted_body_part = scan.true_body_part
        else:
            same_mod_parts = [p[1] for p in self.MODALITY_SPECS if p[0] == scan.modality and p[1] != scan.true_body_part]
            scan.predicted_body_part = self.rng.choice(same_mod_parts)

        # Calibrated Abstention vs Silent Misrouting
        if has_cal and scan.confidence < 0.72:
            scan.routing_status = "UNCERTAIN_REVIEW"
            self.log(
                f"ABSTAIN (Conf {scan.confidence:.2f}): {scan.scan_id} -> '{scan.predicted_body_part}?' routed to Human QC."
            )
        else:
            scan.routing_status = "AUTO_ROUTED"
            if not correct:
                scan.misrouted = True
                self.misroute_fatigue = min(100.0, self.misroute_fatigue + 14.0)
                self.log(
                    f"MISROUTE ERROR: {scan.scan_id} (True: {scan.true_body_part}) sent to {scan.predicted_body_part} (Conf {scan.confidence:.2f})!"
                )
            else:
                self.log(
                    f"AI ROUTED: {scan.scan_id} -> {scan.modality} {scan.predicted_body_part} (Conf {scan.confidence:.2f})."
                )

    def _complete_scan(self, scan: MedicalScan):
        scan.stage = "DONE"
        scan.completed_time = self.now
        self.active_scans.remove(scan)
        self.completed_scans.append(scan)

        tat = scan.elapsed(self.now)
        if scan.misrouted:
            self.score = max(0, self.score - 80)
            self.log(f"WRONG WORKLIST: {scan.scan_id} bounced by radiologist (True: {scan.true_body_part}) [-80 pts].")
        elif tat > scan.sla_limit:
            scan.breached = True
            self.score = max(0, self.score - 60)
            self.log(f"SLA BREACH: {scan.scan_id} completed in {tat:.1f}s > {scan.sla_limit:.0f}s [-60 pts].")
        else:
            self.score += 75
            self.budget += 45
            self.log(f"CLEARED: {scan.scan_id} ({scan.modality} {scan.true_body_part}) read in {tat:.1f}s (+$45, +75 pts).")

    def is_finished(self) -> bool:
        return self.now >= self.shift_duration

    def summary_stats(self) -> Dict:
        total = len(self.completed_scans)
        breaches = sum(1 for s in self.completed_scans if s.breached)
        misroutes = sum(1 for s in self.completed_scans if s.misrouted)
        correct = sum(1 for s in self.completed_scans if not s.misrouted)
        acc = (correct / total * 100.0) if total > 0 else 100.0
        avg_tat = (sum(s.elapsed(self.now) for s in self.completed_scans) / total) if total > 0 else 0.0
        return {
            "completed": total,
            "breaches": breaches,
            "misroutes": misroutes,
            "routing_acc": acc,
            "avg_tat": avg_tat,
            "score": self.score,
            "budget": self.budget,
            "fatigue": self.misroute_fatigue,
        }


def run_gui(auto_loop: bool = True):
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        run_cli(auto_loop=auto_loop)
        return

    sim = MultiModalityPipelineSim(auto_loop=auto_loop)
    root = tk.Tk()
    root.title("Radiology Rush: Multi-Modality Body Part Recognition (5-Min Scenario Loop)")
    root.geometry("1200x760")
    root.configure(bg="#0f172a")

    style = ttk.Style()
    style.theme_use("clam")
    style.configure("TFrame", background="#0f172a")
    style.configure("Card.TFrame", background="#1e293b")
    style.configure("TLabel", background="#0f172a", foreground="#f8fafc", font=("Helvetica", 10))
    style.configure("Card.TLabel", background="#1e293b", foreground="#f8fafc", font=("Helvetica", 10))
    style.configure("Header.TLabel", background="#0f172a", foreground="#38bdf8", font=("Helvetica", 15, "bold"))
    style.configure("Treeview", background="#1e293b", foreground="#f8fafc", fieldbackground="#1e293b", rowheight=25)
    style.configure("Treeview.Heading", background="#334155", foreground="#f8fafc", font=("Helvetica", 9, "bold"))

    top = ttk.Frame(root, padding=10)
    top.pack(fill="x")
    ttk.Label(top, text="MULTI-MODALITY BODY PART RECOGNITION PIPELINE (X-RAY / CT / MRI)", style="Header.TLabel").pack(anchor="w")

    scen_var = tk.StringVar()
    ttk.Label(top, textvariable=scen_var, foreground="#fbbf24", font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(2, 6))

    kpi_frame = ttk.Frame(top)
    kpi_frame.pack(fill="x")
    kpis = {
        "clock": tk.StringVar(),
        "budget": tk.StringVar(),
        "acc": tk.StringVar(),
        "tat": tk.StringVar(),
        "breaches": tk.StringVar(),
        "score": tk.StringVar(),
    }
    for i, (k, v) in enumerate(kpis.items()):
        tk.Label(kpi_frame, textvariable=v, bg="#1e293b", fg="#38bdf8", font=("Helvetica", 10, "bold"), padx=10, pady=5).grid(
            row=0, column=i, padx=(0, 6), sticky="ew"
        )
        kpi_frame.columnconfigure(i, weight=1)

    body = ttk.Frame(root, padding=(10, 0, 10, 10))
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=3)
    body.columnconfigure(1, weight=2)
    body.rowconfigure(0, weight=3)
    body.rowconfigure(1, weight=2)

    q_card = ttk.Frame(body, style="Card.TFrame", padding=8)
    q_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 8))

    qh = ttk.Frame(q_card, style="Card.TFrame")
    qh.pack(fill="x", pady=(0, 5))
    ttk.Label(qh, text="LIVE MULTI-MODALITY INFERENCE & ROUTING QUEUE", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(side="left")

    tk.Button(qh, text="Verify Uncertain (QC)", command=lambda: (sim.resolve_uncertain_cases(), refresh()), bg="#10b981", fg="#0f172a", relief="flat", padx=8).pack(side="right", padx=(4, 0))
    tk.Button(qh, text="STAT Boost", command=lambda: (sim.boost_scan(tree.item(tree.selection()[0], "values")[0]) if tree.selection() else None, refresh()), bg="#0284c7", fg="white", relief="flat", padx=8).pack(side="right")

    cols = ("id", "mod", "dicom", "pred", "conf", "stage", "sla")
    tree = ttk.Treeview(q_card, columns=cols, show="headings", height=9)
    for c, h, w in [
        ("id", "Scan ID", 70),
        ("mod", "Modality", 65),
        ("dicom", "DICOM Tag", 95),
        ("pred", "AI Predicted Part", 130),
        ("conf", "Conf / Status", 120),
        ("stage", "Stage", 95),
        ("sla", "SLA Rem", 65),
    ]:
        tree.heading(c, text=h)
        tree.column(c, width=w, anchor="center")
    tree.pack(fill="both", expand=True)

    u_card = ttk.Frame(body, style="Card.TFrame", padding=8)
    u_card.grid(row=0, column=1, sticky="nsew", pady=(0, 8))
    ttk.Label(u_card, text="MODEL & PIPELINE MODULES", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(0, 5))

    u_btns = {}
    for k, info in sim.UPGRADES.items():
        rf = ttk.Frame(u_card, style="Card.TFrame")
        rf.pack(fill="x", pady=2)
        b = tk.Button(rf, text=f"{info['name']} (${info['cost']})", command=lambda key=k: (sim.buy_upgrade(key), refresh()), bg="#0ea5e9", fg="#0f172a", font=("Helvetica", 8, "bold"), relief="flat", width=25, anchor="w", padx=5)
        b.pack(side="left")
        u_btns[k] = b
        tk.Label(rf, text=info["desc"], bg="#1e293b", fg="#cbd5e1", font=("Helvetica", 8), wraplength=210, justify="left").pack(side="left", padx=(5, 0))

    l_card = ttk.Frame(body, style="Card.TFrame", padding=8)
    l_card.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
    ttk.Label(l_card, text="TELEMETRY & CALIBRATION AUDIT LOG", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(anchor="w")
    log_box = tk.Text(l_card, bg="#0b1120", fg="#e2e8f0", font=("Courier", 9), height=8, relief="flat", state="disabled")
    log_box.pack(fill="both", expand=True)

    c_card = ttk.Frame(body, style="Card.TFrame", padding=8)
    c_card.grid(row=1, column=1, sticky="nsew")
    ttk.Label(c_card, text="5-MINUTE SCENARIO LOOP CONTROLS", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(0, 6))

    paused = {"v": False}
    tk.Button(c_card, text="Next Scenario (5-Min Loop)", command=lambda: (sim.reset(sim.scenario_idx + 1), refresh()), bg="#8b5cf6", fg="white", font=("Helvetica", 9, "bold"), relief="flat", pady=5).pack(fill="x", pady=3)
    tk.Button(c_card, text="Fast-Forward +30s", command=lambda: (sim.step(30.0), refresh()), bg="#334155", fg="white", font=("Helvetica", 9), relief="flat", pady=5).pack(fill="x", pady=3)
    p_btn = tk.Button(c_card, text="Pause Loop", command=lambda: (paused.update({"v": not paused["v"]}), p_btn.config(text="Resume Loop" if paused["v"] else "Pause Loop")), bg="#f59e0b", fg="#0f172a", font=("Helvetica", 9, "bold"), relief="flat", pady=5)
    p_btn.pack(fill="x", pady=3)

    def refresh():
        st = sim.summary_stats()
        sc = sim.SCENARIOS[sim.scenario_idx]
        scen_var.set(f"Loop #{sim.loop_count} | {sc['name']} — {sc['desc']}")
        kpis["clock"].set(f"Loop Timer: {int(sim.now//60):02d}:{int(sim.now%60):02d} / 05:00")
        kpis["budget"].set(f"Budget: ${st['budget']}")
        kpis["acc"].set(f"Routing Acc: {st['routing_acc']:.1f}%")
        kpis["tat"].set(f"Avg TAT: {st['avg_tat']:.1f}s")
        kpis["breaches"].set(f"SLA Breaches: {st['breaches']}")
        kpis["score"].set(f"Score: {st['score']}")

        for item in tree.get_children():
            tree.delete(item)
        for s in sim.active_scans:
            conf_str = f"{s.confidence:.2f} ({s.routing_status})" if s.confidence > 0 else "Pending"
            tree.insert("", "end", values=(s.scan_id, s.modality, s.dicom_header_tag, s.predicted_body_part, conf_str, f"{s.stage} {int(s.stage_progress*100)}%", f"{s.remaining_sla(sim.now):.0f}s"))

        for k, b in u_btns.items():
            u = sim.upgrades[k]
            if u["purchased"]:
                b.config(text=f"[ACTIVE] {u['name']}", bg="#10b981", state="disabled")
            else:
                b.config(text=f"{u['name']} (${u['cost']})", bg="#0ea5e9", state="normal")

        log_box.config(state="normal")
        log_box.delete("1.0", "end")
        log_box.insert("end", "\n".join(sim.logs[-11:]))
        log_box.see("end")
        log_box.config(state="disabled")

    def tick():
        if not paused["v"]:
            sim.step(1.0)
            refresh()
        root.after(400, tick)

    refresh()
    root.after(400, tick)
    root.mainloop()


def run_cli(auto_loop: bool = True):
    sim = MultiModalityPipelineSim(auto_loop=auto_loop)
    print("Running 5-Minute Scenario Loop in CLI Mode (Press Ctrl+C to exit)...")
    try:
        while True:
            sim.step(15.0)
            st = sim.summary_stats()
            sc = sim.SCENARIOS[sim.scenario_idx]
            print(f"[{int(sim.now):03d}s/300s] {sc['name']} | Completed: {st['completed']} | Acc: {st['routing_acc']:.1f}% | Avg TAT: {st['avg_tat']:.1f}s | Breaches: {st['breaches']}")
            if sim.now == 0.0:
                print("-" * 78)
    except KeyboardInterrupt:
        print("\nSimulation stopped.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--no-loop", action="store_true")
    args = parser.parse_args()
    if args.cli:
        run_cli(auto_loop=not args.no_loop)
    else:
        run_gui(auto_loop=not args.no_loop)
