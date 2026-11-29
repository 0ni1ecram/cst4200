#!/usr/bin/env python3
"""
Radiology Rush: Rescue the Queue
Zero-dependency native GUI & CLI edition (runs on Python standard library only).

Usage:
    python radiology_rush.py          # Launches native desktop GUI (tkinter)
    python radiology_rush.py --cli    # Launches zero-dependency terminal CLI mode
"""

import argparse
import os
import random
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class CTScan:
    scan_id: str
    protocol: str
    has_pathology: bool
    arrival_time: float
    sla_limit: float = 120.0
    stage: str = "INGESTION"  # INGESTION -> PREPROC -> INFERENCE -> WORKLIST -> DONE
    stage_progress: float = 0.0
    ai_flagged: bool = False
    is_false_positive: bool = False
    priority_boosted: bool = False
    completed_time: Optional[float] = None
    breached: bool = False

    def elapsed(self, now: float) -> float:
        end = self.completed_time if self.completed_time is not None else now
        return max(0.0, end - self.arrival_time)

    def remaining_sla(self, now: float) -> float:
        return self.sla_limit - self.elapsed(now)


class RadiologyPipelineSim:
    UPGRADES: Dict[str, Dict] = {
        "streaming_cstore": {
            "name": "Streaming C-STORE",
            "cost": 150,
            "desc": "Series-level triggers + RAM disk (cuts ingestion 35s -> 4s)",
            "purchased": False,
        },
        "gpu_preproc": {
            "name": "GPU cuCIM / MONAI",
            "cost": 200,
            "desc": "VRAM HU windowing & resampling (cuts preproc 22s -> 3s)",
            "purchased": False,
        },
        "tensorrt_fp16": {
            "name": "TensorRT FP16 + Triton",
            "cost": 300,
            "desc": "Half-precision engine on Triton (cuts inference 65s -> 2.5s)",
            "purchased": False,
        },
        "pixel_gatekeeper": {
            "name": "2D Pixel Gatekeeper",
            "cost": 120,
            "desc": "Rejects Scouts & Contrast scans in <50ms before 3D pipeline",
            "purchased": False,
        },
        "shadow_calibration": {
            "name": "Shadow-Mode Calibration",
            "cost": 180,
            "desc": "Tunes site thresholds; cuts false-positive alert fatigue by 75%",
            "purchased": False,
        },
        "async_priors": {
            "name": "Async Prior Prefetch",
            "cost": 160,
            "desc": "Decouples PACS C-MOVE queries; speeds up radiologist reads by 45%",
            "purchased": False,
        },
    }

    PROTOCOLS = [
        ("NCCT Head (Acute Trauma)", True, 0.32),
        ("Thin Bone Kernel (<=1.25mm)", True, 0.25),
        ("Scout / Localizer View", False, 0.0),
        ("Contrast-Enhanced Delayed", False, 0.0),
    ]

    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)
        self.reset()

    def reset(self):
        self.now: float = 0.0
        self.shift_duration: float = 300.0  # 5-minute acute ED surge
        self.budget: int = 250
        self.score: int = 0
        self.alert_fatigue: float = 0.0  # 0 to 100%
        self.scan_counter: int = 1000
        self.next_spawn_in: float = 1.0
        self.active_scans: List[CTScan] = []
        self.completed_scans: List[CTScan] = []
        self.logs: List[str] = ["[00:00] ED Trauma Shift started. Target SLA: < 120s per acute scan."]
        self.upgrades = {
            k: {**v, "purchased": False} for k, v in self.UPGRADES.items()
        }
        # Spawn initial 2 scans immediately
        self._spawn_scan()
        self._spawn_scan()

    def log(self, msg: str):
        mins = int(self.now // 60)
        secs = int(self.now % 60)
        self.logs.append(f"[{mins:02d}:{secs:02d}] {msg}")
        if len(self.logs) > 40:
            self.logs = self.logs[-40:]

    def has_upgrade(self, key: str) -> bool:
        return self.upgrades[key]["purchased"]

    def buy_upgrade(self, key: str) -> bool:
        if key not in self.upgrades:
            return False
        u = self.upgrades[key]
        if u["purchased"]:
            self.log(f"{u['name']} is already active.")
            return False
        if self.budget < u["cost"]:
            self.log(f"Insufficient budget for {u['name']} (${u['cost']} required).")
            return False
        self.budget -= u["cost"]
        u["purchased"] = True
        self.log(f"DEPLOYED: {u['name']} (-${u['cost']}).")
        return True

    def boost_scan(self, scan_id: str) -> bool:
        for s in self.active_scans:
            if s.scan_id == scan_id and not s.priority_boosted:
                s.priority_boosted = True
                self.log(f"STAT OVERRIDE: {s.scan_id} bumped to top of radiologist queue.")
                return True
        return False

    def dismiss_false_positive(self) -> int:
        cleared = 0
        for s in self.active_scans:
            if s.stage == "WORKLIST" and s.is_false_positive and s.ai_flagged:
                s.ai_flagged = False
                cleared += 1
        if cleared > 0:
            self.alert_fatigue = max(0.0, self.alert_fatigue - 8.0 * cleared)
            self.log(f"QC FILTER: Cleared {cleared} false-positive alert(s) (-{8*cleared}% fatigue).")
        else:
            self.log("QC FILTER: No active false-positive alerts on worklist.")
        return cleared

    def _stage_duration(self, stage: str) -> float:
        if stage == "INGESTION":
            return 4.0 if self.has_upgrade("streaming_cstore") else 32.0
        if stage == "PREPROC":
            return 3.0 if self.has_upgrade("gpu_preproc") else 22.0
        if stage == "INFERENCE":
            return 2.5 if self.has_upgrade("tensorrt_fp16") else 60.0
        if stage == "WORKLIST":
            base = 11.0 if self.has_upgrade("async_priors") else 22.0
            fatigue_penalty = 1.0 + (self.alert_fatigue / 100.0) * 1.25
            return base * fatigue_penalty
        return 1.0

    def _spawn_scan(self):
        self.scan_counter += 1
        weights = [0.48, 0.27, 0.13, 0.12]
        proto, is_valid_acute, path_prob = self.rng.choices(self.PROTOCOLS, weights=weights, k=1)[0]
        has_path = is_valid_acute and (self.rng.random() < path_prob)
        scan = CTScan(
            scan_id=f"CT-{self.scan_counter}",
            protocol=proto,
            has_pathology=has_path,
            arrival_time=self.now,
            sla_limit=120.0 if is_valid_acute else 180.0,
        )
        self.active_scans.append(scan)
        tag = " [CRITICAL PATHOLOGY]" if has_path else ""
        self.log(f"INCOMING: {scan.scan_id} | {proto}{tag}")

    def step(self, dt: float = 1.0):
        if self.is_finished():
            return

        dt = min(dt, self.shift_duration - self.now)
        self.now += dt

        # Passive alert fatigue recovery
        self.alert_fatigue = max(0.0, self.alert_fatigue - 0.35 * dt)

        # Spawn logic (ramps up slightly mid-shift)
        self.next_spawn_in -= dt
        if self.next_spawn_in <= 0:
            self._spawn_scan()
            surge_factor = 0.75 if self.now > 140.0 else 1.0
            self.next_spawn_in = self.rng.uniform(9.0, 16.0) * surge_factor

        # Radiologist can read 1 scan at a time (2 attending slots if Async Priors active)
        worklist_scans = [s for s in self.active_scans if s.stage == "WORKLIST"]
        # Sort worklist: STAT override -> AI flagged -> arrival time
        worklist_scans.sort(
            key=lambda s: (
                0 if s.priority_boosted else 1,
                0 if s.ai_flagged else 1,
                s.arrival_time,
            )
        )
        rad_capacity = 2 if self.has_upgrade("async_priors") else 1
        active_readers = {s.scan_id for s in worklist_scans[:rad_capacity]}

        for scan in list(self.active_scans):
            # Gatekeeper instant rejection for non-acute protocols
            if scan.stage == "INGESTION" and self.has_upgrade("pixel_gatekeeper"):
                if "Scout" in scan.protocol or "Contrast" in scan.protocol:
                    scan.stage = "DONE"
                    scan.completed_time = self.now
                    self.active_scans.remove(scan)
                    self.completed_scans.append(scan)
                    self.budget += 20
                    self.score += 15
                    self.log(f"GATEKEEPER: Auto-rejected {scan.scan_id} ({scan.protocol}) in 40ms (+$20).")
                    continue

            if scan.stage == "WORKLIST" and scan.scan_id not in active_readers:
                continue

            dur = self._stage_duration(scan.stage)
            scan.stage_progress += dt / dur

            if scan.stage_progress >= 1.0:
                scan.stage_progress = 0.0
                if scan.stage == "INGESTION":
                    scan.stage = "PREPROC"
                elif scan.stage == "PREPROC":
                    scan.stage = "INFERENCE"
                elif scan.stage == "INFERENCE":
                    scan.stage = "WORKLIST"
                    self._evaluate_ai_output(scan)
                elif scan.stage == "WORKLIST":
                    self._complete_scan(scan)

    def _evaluate_ai_output(self, scan: CTScan):
        if scan.has_pathology:
            # High sensitivity detection
            if self.rng.random() < 0.96:
                scan.ai_flagged = True
                self.log(f"AI TRIAGE ALERT: {scan.scan_id} flagged positive -> prioritized!")
        else:
            fp_rate = 0.06 if self.has_upgrade("shadow_calibration") else 0.28
            if self.rng.random() < fp_rate:
                scan.ai_flagged = True
                scan.is_false_positive = True
                fatigue_hit = 6.0 if self.has_upgrade("shadow_calibration") else 16.0
                self.alert_fatigue = min(100.0, self.alert_fatigue + fatigue_hit)
                self.log(
                    f"FALSE POSITIVE: {scan.scan_id} flagged on artifact/calcification (+{fatigue_hit:.0f}% fatigue)."
                )

    def _complete_scan(self, scan: CTScan):
        scan.stage = "DONE"
        scan.completed_time = self.now
        self.active_scans.remove(scan)
        self.completed_scans.append(scan)

        tat = scan.elapsed(self.now)
        if tat > scan.sla_limit:
            scan.breached = True
            penalty = 120 if scan.has_pathology else 50
            self.score = max(0, self.score - penalty)
            self.log(f"SLA BREACH: {scan.scan_id} finished in {tat:.1f}s (limit {scan.sla_limit:.0f}s) [-{penalty} pts].")
        else:
            bonus = 100 if scan.has_pathology else 45
            cash = 65 if scan.has_pathology else 35
            self.score += bonus
            self.budget += cash
            self.log(f"CLEARED: {scan.scan_id} read in {tat:.1f}s (+${cash}, +{bonus} pts).")

    def is_finished(self) -> bool:
        return self.now >= self.shift_duration

    def summary_stats(self) -> Dict:
        total = len(self.completed_scans)
        breaches = sum(1 for s in self.completed_scans if s.breached)
        avg_tat = (
            sum(s.elapsed(self.now) for s in self.completed_scans) / total
            if total > 0
            else 0.0
        )
        return {
            "completed": total,
            "in_flight": len(self.active_scans),
            "breaches": breaches,
            "avg_tat": avg_tat,
            "score": self.score,
            "budget": self.budget,
            "fatigue": self.alert_fatigue,
        }


# ==============================================================================
# NATIVE GUI MODE (TKINTER - ZERO EXTERNAL DEPENDENCIES)
# ==============================================================================
def run_gui():
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        print("Tkinter not available in this Python build. Falling back to CLI mode...")
        run_cli()
        return

    sim = RadiologyPipelineSim()

    root = tk.Tk()
    root.title("Radiology Rush: Rescue the Queue (Native Edition)")
    root.geometry("1120x740")
    root.configure(bg="#0f172a")

    style = ttk.Style()
    style.theme_use("clam")
    style.configure("TFrame", background="#0f172a")
    style.configure("Card.TFrame", background="#1e293b", relief="flat")
    style.configure("TLabel", background="#0f172a", foreground="#f8fafc", font=("Helvetica", 10))
    style.configure("Card.TLabel", background="#1e293b", foreground="#f8fafc", font=("Helvetica", 10))
    style.configure("Header.TLabel", background="#0f172a", foreground="#38bdf8", font=("Helvetica", 16, "bold"))
    style.configure("Sub.TLabel", background="#0f172a", foreground="#94a3b8", font=("Helvetica", 10))
    style.configure("Treeview", background="#1e293b", foreground="#f8fafc", fieldbackground="#1e293b", rowheight=26)
    style.configure("Treeview.Heading", background="#334155", foreground="#f8fafc", font=("Helvetica", 9, "bold"))

    # Top Header & Telemetry Bar
    top_frame = ttk.Frame(root, padding=12)
    top_frame.pack(fill="x")

    ttk.Label(top_frame, text="RADIOLOGY RUSH: RESCUE THE QUEUE", style="Header.TLabel").pack(anchor="w")
    ttk.Label(
        top_frame,
        text="Keep emergency head CT turnaround times < 120s. Upgrade your MLOps pipeline before trauma volume overwhelms the reading room.",
        style="Sub.TLabel",
    ).pack(anchor="w", pady=(2, 8))

    kpi_frame = ttk.Frame(top_frame)
    kpi_frame.pack(fill="x")

    kpi_vars = {
        "clock": tk.StringVar(value="Shift: 00:00 / 05:00"),
        "budget": tk.StringVar(value="Budget: $250"),
        "score": tk.StringVar(value="Score: 0"),
        "fatigue": tk.StringVar(value="Alert Fatigue: 0%"),
        "tat": tk.StringVar(value="Avg TAT: 0.0s"),
        "breaches": tk.StringVar(value="SLA Breaches: 0"),
    }

    for idx, (k, var) in enumerate(kpi_vars.items()):
        lbl = tk.Label(
            kpi_frame,
            textvariable=var,
            bg="#1e293b",
            fg="#38bdf8" if k in ("clock", "budget") else "#f8fafc",
            font=("Helvetica", 11, "bold"),
            padx=12,
            pady=6,
        )
        lbl.grid(row=0, column=idx, padx=(0, 8), sticky="ew")
        kpi_frame.columnconfigure(idx, weight=1)

    # Main Split Body
    body_frame = ttk.Frame(root, padding=(12, 0, 12, 12))
    body_frame.pack(fill="both", expand=True)
    body_frame.columnconfigure(0, weight=3)
    body_frame.columnconfigure(1, weight=2)
    body_frame.rowconfigure(0, weight=3)
    body_frame.rowconfigure(1, weight=2)

    # Left Top: Active CT Queue Table
    queue_card = ttk.Frame(body_frame, style="Card.TFrame", padding=10)
    queue_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 8))

    q_header = ttk.Frame(queue_card, style="Card.TFrame")
    q_header.pack(fill="x", pady=(0, 6))
    ttk.Label(q_header, text="LIVE EMERGENCY CT QUEUE", style="Card.TLabel", font=("Helvetica", 11, "bold")).pack(side="left")

    def on_boost_selected():
        sel = tree.selection()
        if sel:
            scan_id = tree.item(sel[0], "values")[0]
            sim.boost_scan(scan_id)
            refresh_ui()

    def on_clear_fp():
        sim.dismiss_false_positive()
        refresh_ui()

    tk.Button(
        q_header,
        text="Clear False Positives",
        command=on_clear_fp,
        bg="#475569",
        fg="white",
        relief="flat",
        padx=8,
        pady=3,
    ).pack(side="right", padx=(4, 0))

    tk.Button(
        q_header,
        text="STAT Boost Selected",
        command=on_boost_selected,
        bg="#0284c7",
        fg="white",
        relief="flat",
        padx=8,
        pady=3,
    ).pack(side="right")

    cols = ("id", "protocol", "stage", "progress", "ai", "sla")
    tree = ttk.Treeview(queue_card, columns=cols, show="headings", height=9)
    tree.heading("id", text="Scan ID")
    tree.heading("protocol", text="CT Protocol")
    tree.heading("stage", text="Pipeline Stage")
    tree.heading("progress", text="Stage %")
    tree.heading("ai", text="AI Status")
    tree.heading("sla", text="SLA Rem.")

    tree.column("id", width=75, anchor="center")
    tree.column("protocol", width=190)
    tree.column("stage", width=105, anchor="center")
    tree.column("progress", width=70, anchor="center")
    tree.column("ai", width=110, anchor="center")
    tree.column("sla", width=80, anchor="center")
    tree.pack(fill="both", expand=True)

    # Right Top: MLOps Upgrades Panel
    upg_card = ttk.Frame(body_frame, style="Card.TFrame", padding=10)
    upg_card.grid(row=0, column=1, sticky="nsew", pady=(0, 8))
    ttk.Label(upg_card, text="MLOPS & LATENCY UPGRADES", style="Card.TLabel", font=("Helvetica", 11, "bold")).pack(anchor="w", pady=(0, 6))

    upg_buttons: Dict[str, tk.Button] = {}
    for key, info in sim.UPGRADES.items():
        row_f = ttk.Frame(upg_card, style="Card.TFrame")
        row_f.pack(fill="x", pady=3)

        btn = tk.Button(
            row_f,
            text=f"{info['name']} (${info['cost']})",
            command=lambda k=key: (sim.buy_upgrade(k), refresh_ui()),
            bg="#0ea5e9",
            fg="#0f172a",
            font=("Helvetica", 9, "bold"),
            relief="flat",
            width=24,
            anchor="w",
            padx=6,
        )
        btn.pack(side="left")
        upg_buttons[key] = btn

        desc_lbl = tk.Label(
            row_f,
            text=info["desc"],
            bg="#1e293b",
            fg="#cbd5e1",
            font=("Helvetica", 8),
            wraplength=210,
            justify="left",
        )
        desc_lbl.pack(side="left", padx=(6, 0))

    # Bottom Left: Telemetry Log
    log_card = ttk.Frame(body_frame, style="Card.TFrame", padding=10)
    log_card.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
    ttk.Label(log_card, text="PIPELINE TELEMETRY & AUDIT LOG", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(0, 4))

    log_text = tk.Text(log_card, bg="#0b1120", fg="#e2e8f0", font=("Courier", 9), height=8, relief="flat", state="disabled")
    log_text.pack(fill="both", expand=True)

    # Bottom Right: Simulation Controls
    ctrl_card = ttk.Frame(body_frame, style="Card.TFrame", padding=10)
    ctrl_card.grid(row=1, column=1, sticky="nsew")
    ttk.Label(ctrl_card, text="SIMULATION CONTROLS", style="Card.TLabel", font=("Helvetica", 10, "bold")).pack(anchor="w", pady=(0, 8))

    paused = {"value": False}

    def toggle_pause():
        paused["value"] = not paused["value"]
        pause_btn.config(text="Resume Shift" if paused["value"] else "Pause Shift")

    def reset_shift():
        sim.reset()
        paused["value"] = False
        pause_btn.config(text="Pause Shift")
        refresh_ui()

    pause_btn = tk.Button(
        ctrl_card,
        text="Pause Shift",
        command=toggle_pause,
        bg="#f59e0b",
        fg="#0f172a",
        font=("Helvetica", 10, "bold"),
        relief="flat",
        pady=6,
    )
    pause_btn.pack(fill="x", pady=4)

    tk.Button(
        ctrl_card,
        text="Step +10s Manually",
        command=lambda: (sim.step(10.0), refresh_ui()),
        bg="#334155",
        fg="white",
        font=("Helvetica", 10),
        relief="flat",
        pady=6,
    ).pack(fill="x", pady=4)

    tk.Button(
        ctrl_card,
        text="Restart New Shift",
        command=reset_shift,
        bg="#ef4444",
        fg="white",
        font=("Helvetica", 10, "bold"),
        relief="flat",
        pady=6,
    ).pack(fill="x", pady=4)

    def refresh_ui():
        stats = sim.summary_stats()
        m_now, s_now = int(sim.now // 60), int(sim.now % 60)
        m_tot, s_tot = int(sim.shift_duration // 60), int(sim.shift_duration % 60)
        kpi_vars["clock"].set(f"Shift: {m_now:02d}:{s_now:02d} / {m_tot:02d}:{s_tot:02d}")
        kpi_vars["budget"].set(f"Budget: ${stats['budget']}")
        kpi_vars["score"].set(f"Score: {stats['score']}")
        kpi_vars["fatigue"].set(f"Alert Fatigue: {stats['fatigue']:.0f}%")
        kpi_vars["tat"].set(f"Avg TAT: {stats['avg_tat']:.1f}s")
        kpi_vars["breaches"].set(f"SLA Breaches: {stats['breaches']}")

        # Update Treeview
        selected_id = None
        if tree.selection():
            selected_id = tree.item(tree.selection()[0], "values")[0]

        for item in tree.get_children():
            tree.delete(item)

        for s in sim.active_scans:
            rem = s.remaining_sla(sim.now)
            ai_str = "STAT BOOST" if s.priority_boosted else ("FLAGGED (!)" if s.ai_flagged else "Normal")
            iid = tree.insert(
                "",
                "end",
                values=(
                    s.scan_id,
                    s.protocol,
                    s.stage,
                    f"{min(100, int(s.stage_progress * 100))}%",
                    ai_str,
                    f"{rem:.0f}s",
                ),
            )
            if s.scan_id == selected_id:
                tree.selection_set(iid)

        # Update Upgrade Buttons
        for key, btn in upg_buttons.items():
            u = sim.upgrades[key]
            if u["purchased"]:
                btn.config(text=f"[ACTIVE] {u['name']}", bg="#10b981", fg="#0f172a", state="disabled")
            elif sim.budget >= u["cost"]:
                btn.config(text=f"{u['name']} (${u['cost']})", bg="#0ea5e9", fg="#0f172a", state="normal")
            else:
                btn.config(text=f"{u['name']} (${u['cost']})", bg="#334155", fg="#94a3b8", state="normal")

        # Update Logs
        log_text.config(state="normal")
        log_text.delete("1.0", "end")
        log_text.insert("end", "\n".join(sim.logs[-12:]))
        log_text.see("end")
        log_text.config(state="disabled")

    def tick():
        if not paused["value"] and not sim.is_finished():
            sim.step(0.5)
            refresh_ui()
        root.after(500, tick)

    refresh_ui()
    root.after(500, tick)
    root.mainloop()


# ==============================================================================
# ZERO-DEPENDENCY TERMINAL CLI MODE
# ==============================================================================
def run_cli():
    sim = RadiologyPipelineSim()
    upgrade_keys = list(sim.UPGRADES.keys())

    while not sim.is_finished():
        os.system("cls" if os.name == "nt" else "clear")
        stats = sim.summary_stats()
        print("=" * 78)
        print(f" RADIOLOGY RUSH: RESCUE THE QUEUE | Time: {sim.now:5.1f}s / {sim.shift_duration:.0f}s")
        print(
            f" Budget: ${stats['budget']} | Score: {stats['score']} | Fatigue: {stats['fatigue']:.0f}% | "
            f"Avg TAT: {stats['avg_tat']:.1f}s | Breaches: {stats['breaches']}"
        )
        print("=" * 78)
        print(" ACTIVE CT QUEUE:")
        if not sim.active_scans:
            print("   (Queue clear)")
        for s in sim.active_scans:
            rem = s.remaining_sla(sim.now)
            flag = "[AI FLAGGED]" if s.ai_flagged else ""
            print(
                f"   {s.scan_id:<8} | {s.protocol:<27} | {s.stage:<9} ({int(s.stage_progress*100):>2}%) | "
                f"SLA Rem: {rem:>5.1f}s {flag}"
            )

        print("-" * 78)
        print(" UPGRADES (Type 1-6 to purchase):")
        for idx, k in enumerate(upgrade_keys, start=1):
            u = sim.upgrades[k]
            status = "[ACTIVE]" if u["purchased"] else f"${u['cost']}"
            print(f"   [{idx}] {u['name']:<24} {status:<9} - {u['desc']}")

        print("-" * 78)
        print(" RECENT LOGS:")
        for line in sim.logs[-5:]:
            print(f"   {line}")
        print("=" * 78)

        cmd = input("Command ([Enter]=+5s, [1-6]=Buy Upgrade, [c]=Clear FPs, [q]=Quit): ").strip().lower()
        if cmd == "q":
            print("Shift aborted.")
            return
        elif cmd == "c":
            sim.dismiss_false_positive()
        elif cmd in {"1", "2", "3", "4", "5", "6"}:
            sim.buy_upgrade(upgrade_keys[int(cmd) - 1])
        else:
            sim.step(5.0)

    stats = sim.summary_stats()
    print("\n" + "=" * 78)
    print(" SHIFT COMPLETE! FINAL TELEMETRY REPORT")
    print("=" * 78)
    print(f" Scans Completed : {stats['completed']}")
    print(f" SLA Breaches    : {stats['breaches']}")
    print(f" Average TAT     : {stats['avg_tat']:.2f}s (Target < 120s)")
    print(f" Final Score     : {stats['score']}")
    print("=" * 78)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Radiology Rush: Rescue the Queue")
    parser.add_argument("--cli", action="store_true", help="Run in terminal CLI mode instead of GUI")
    args = parser.parse_args()

    if args.cli:
        run_cli()
    else:
        run_gui()
