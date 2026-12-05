import sys
from pathlib import Path

import pandas as pd

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

clean = pd.read_parquet("data_clean/telemetry_clean.parquet")
devices = pd.read_csv("data/devices.csv")

peenya_ids = devices.loc[
    devices["area"] == "Peenya Industrial Area", "device_id"
]
durations = []
for device_id in peenya_ids:
    group = clean.loc[
        (clean["device_id"] == device_id)
        & clean["in_period"].fillna(False)
        & clean["is_valid"].fillna(False)
    ].sort_values("timestamp")
    low = group.loc[
        pd.to_numeric(group["grid_voltage_v"], errors="coerce") < 50
    ].copy()
    if not len(low):
        continue
    low["_new"] = (
        (low["timestamp"].diff() > pd.Timedelta(minutes=5)).fillna(True)
    )
    low["_run"] = low["_new"].cumsum()
    for _, run in low.groupby("_run"):
        durations.append({
            "device_id": device_id,
            "duration_minutes": len(run) * 5.0,
        })

events = pd.DataFrame(durations)
events.to_csv("reports/peenya_cut_events.csv", index=False)

summary = pd.DataFrame([{
    "area": "Peenya Industrial Area",
    "cut_event_count": len(events),
    "median_cut_minutes": float(events["duration_minutes"].median()),
    "p75_cut_minutes": float(events["duration_minutes"].quantile(0.75)),
    "p95_cut_minutes": float(events["duration_minutes"].quantile(0.95)),
    "longest_cut_minutes": float(events["duration_minutes"].max()),
}])
summary.to_csv("reports/peenya_cut_summary.csv", index=False)

print(summary.to_string(index=False))
