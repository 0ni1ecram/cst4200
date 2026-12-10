import time
import pandas as pd
import streamlit as st

from radiology_rush import MultiModalityPipelineSim
from src.alert_engine import ClinicalAlertEngine

st.set_page_config(
    page_title="Radiology AI Enterprise Command Center",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Initialize session state
if "sim" not in st.session_state:
    st.session_state.sim = MultiModalityPipelineSim(auto_loop=True)
if "alert_engine" not in st.session_state:
    st.session_state.alert_engine = ClinicalAlertEngine()
if "alerted_scans" not in st.session_state:
    st.session_state.alerted_scans = set()
if "running" not in st.session_state:
    st.session_state.running = False

sim: MultiModalityPipelineSim = st.session_state.sim
engine: ClinicalAlertEngine = st.session_state.alert_engine

# --- Sidebar Controls ---
with st.sidebar:
    st.title("Enterprise Controls")
    webhook = st.text_input("Doctor Alert Webhook (Optional)", placeholder="https://hooks.slack.com/...")
    engine.webhook_url = webhook.strip() or None

    col_a, col_b = st.columns(2)
    if col_a.button("Start / Resume" if not st.session_state.running else "Pause", use_container_width=True):
        st.session_state.running = not st.session_state.running
        st.rerun()
    if col_b.button("Step +10s", use_container_width=True):
        sim.step(10.0)
        st.rerun()

    if st.button("Next Scenario (5-Min Loop)", use_container_width=True):
        sim.reset(sim.scenario_idx + 1)
        st.session_state.alerted_scans.clear()
        st.rerun()

    st.divider()
    st.subheader("MLOps Pipeline Modules")
    for key, info in sim.upgrades.items():
        if info["purchased"]:
            st.success(f"[ACTIVE] {info['name']}")
        else:
            if st.button(f"Deploy {info['name']} (${info['cost']})", key=f"upg_{key}", use_container_width=True):
                sim.buy_upgrade(key)
                st.rerun()

# Evaluate newly classified scans for doctor alerts
for scan in sim.active_scans:
    if scan.stage == "WORKLIST" and scan.scan_id not in st.session_state.alerted_scans:
        engine.evaluate_scan(scan, sim.now)
        st.session_state.alerted_scans.add(scan.scan_id)

# --- Header & KPIs ---
sc = sim.SCENARIOS[sim.scenario_idx]
st.title("Multi-Modality Radiology AI — Enterprise Command Center")
st.caption(f"Loop #{sim.loop_count} | **{sc['name']}** — {sc['desc']}")

stats = sim.summary_stats()
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Loop Timer", f"{int(sim.now//60):02d}:{int(sim.now%60):02d} / 05:00")
k2.metric("Routing Accuracy", f"{stats['routing_acc']:.1f}%")
k3.metric("Avg Turnaround (TAT)", f"{stats['avg_tat']:.1f}s")
k4.metric("SLA Breaches", stats["breaches"])
k5.metric("Unack. Doctor Alerts", sum(1 for a in engine.alerts if not a.acknowledged))

# --- Main Layout: Worklist + Doctor Alert Feed ---
left, right = st.columns([3, 2])

with left:
    st.subheader("Live Multi-Modality Inference & PACS Queue")
    act1, act2 = st.columns(2)
    if act1.button("Verify All Uncertain Cases (Human QC)", type="primary", use_container_width=True):
        sim.resolve_uncertain_cases()
        st.rerun()

    if sim.active_scans:
        queue_df = pd.DataFrame([
            {
                "Scan ID": s.scan_id,
                "Modality": s.modality,
                "DICOM Tag": s.dicom_header_tag,
                "AI Prediction": s.predicted_body_part,
                "Confidence": f"{s.confidence:.2f}" if s.confidence > 0 else "Pending",
                "Status": s.routing_status,
                "Stage": f"{s.stage} ({int(s.stage_progress*100)}%)",
                "SLA Rem (s)": round(s.remaining_sla(sim.now), 1),
            }
            for s in sim.active_scans
        ])
        st.dataframe(queue_df, use_container_width=True, hide_index=True)

        boost_target = act2.selectbox("STAT Override Scan", [s.scan_id for s in sim.active_scans], label_visibility="collapsed")
        if st.button(f"STAT Boost {boost_target}"):
            sim.boost_scan(boost_target)
            st.rerun()
    else:
        st.info("No active scans in pipeline.")

    # Audit Log Export
    if engine.alerts:
        audit_df = pd.DataFrame([a.__dict__ for a in engine.alerts])
        st.download_button(
            "Download Clinical Alert Audit Log (CSV)",
            data=audit_df.to_csv(index=False).encode("utf-8"),
            file_name="radiology_doctor_alerts_audit.csv",
            mime="text/csv",
        )

with right:
    st.subheader("Doctor Alert Feed & Analysis Explanations")
    if not engine.alerts:
        st.info("No doctor alerts triggered yet. Start the simulation to monitor incoming scans.")
    else:
        for alert in engine.alerts[:8]:
            badge = "🔴" if alert.severity == "CRITICAL" else ("🟠" if alert.severity == "WARNING" else "🔵")
            status_txt = " (Acknowledged)" if alert.acknowledged else ""
            with st.container(border=True):
                st.markdown(f"**{badge} [{alert.severity}] {alert.title}**{status_txt}")
                st.caption(f"{alert.timestamp} | To: **{alert.target_doctor}**")
                st.write(alert.brief_explanation)
                if not alert.acknowledged:
                    if st.button("Acknowledge", key=f"ack_{alert.alert_id}"):
                        engine.acknowledge(alert.alert_id)
                        st.rerun()

# Auto-refresh loop when running
if st.session_state.running:
    time.sleep(1.0)
    sim.step(3.0)
    st.rerun()