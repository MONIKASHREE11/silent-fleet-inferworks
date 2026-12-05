from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import pandas as pd


NEW_COLUMNS = [
    "device_id", "timestamp", "grid_voltage_v", "grid_power_w", "pv_power_w",
    "load_power_w", "battery_voltage_v", "battery_current_a",
    "battery_soc_pct", "battery_soh_pct", "battery_temp_c",
    "cell_imbalance_mv", "battery_status", "fault_code", "cycle_count",
]

FAULT_MAP = {0: "E00", 1: "E01", 2: "E02", 3: "E03", 4: "E04", 5: "E05", 6: "E06"}
PERIOD_START = pd.Timestamp("2025-05-01 00:00:00", tz="Asia/Kolkata")
PERIOD_END = pd.Timestamp("2026-04-30 23:59:59", tz="Asia/Kolkata")
EXPECTED_READINGS = 365 * 24 * 12
IST = "Asia/Kolkata"


def _unit_id_from_old(value: object) -> str:
    digits = str(value).replace("SV", "").replace("-", "")
    return f"SV-{digits.zfill(4)}"


def _count_out_of_order(raw: pd.DataFrame, time_column: str) -> int:
    if time_column == "ts":
        times = pd.to_datetime(raw[time_column], unit="s", utc=True).dt.tz_convert(IST)
    else:
        times = pd.to_datetime(raw[time_column], errors="coerce")
    return int((times.diff() < pd.Timedelta(0)).sum())


def clean_telemetry_file(
    file_path: str | Path,
    devices: Optional[pd.DataFrame] = None,
    include_quality_metadata: bool = False,
) -> pd.DataFrame | Tuple[pd.DataFrame, dict]:
    """Load one old- or new-format CSV and return a unified clean dataframe."""
    file_path = Path(file_path)
    raw = pd.read_csv(file_path)
    duplicate_count = int(raw.duplicated().sum())

    if "ts" in raw.columns and "unit" in raw.columns:
        out_of_order = _count_out_of_order(raw, "ts")
        time = pd.to_datetime(raw["ts"], unit="s", utc=True).dt.tz_convert(IST)
        fault_numbers = pd.to_numeric(raw["err"], errors="coerce")
        unknown_fault_count = int(
            (fault_numbers.notna() & ~fault_numbers.isin(FAULT_MAP.keys())).sum()
        )
        clean = pd.DataFrame({
            "device_id": raw["unit"].map(_unit_id_from_old),
            "timestamp": time,
            "grid_voltage_v": pd.to_numeric(raw["vac_in"], errors="coerce"),
            "grid_power_w": pd.to_numeric(raw["p_grid"], errors="coerce"),
            "pv_power_w": pd.to_numeric(raw["p_pv"], errors="coerce"),
            "load_power_w": pd.to_numeric(raw["p_out"], errors="coerce"),
            "battery_voltage_v": pd.to_numeric(raw["vbat"], errors="coerce"),
            "battery_current_a": -pd.to_numeric(raw["ibat"], errors="coerce"),
            "battery_soc_pct": pd.to_numeric(raw["soc"], errors="coerce"),
            "battery_soh_pct": pd.to_numeric(raw["soh"], errors="coerce"),
            "battery_temp_c": (pd.to_numeric(raw["tbat"], errors="coerce") - 32) * 5 / 9,
            "cell_imbalance_mv": pd.to_numeric(raw["dv_cell"], errors="coerce"),
            "battery_status": raw["state"].astype("string").str.upper().map({
                "CHG": "charging", "DSG": "discharging", "IDLE": "idle"
            }),
            "fault_code": fault_numbers.map(FAULT_MAP).fillna("UNKNOWN"),
            "cycle_count": pd.to_numeric(raw["cyc"], errors="coerce"),
        })
        format_name = "1.x"
    elif "timestamp" in raw.columns and "device_id" in raw.columns:
        out_of_order = _count_out_of_order(raw, "timestamp")
        clean = raw.copy()
        clean["timestamp"] = pd.to_datetime(clean["timestamp"], errors="coerce")
        if clean["timestamp"].dt.tz is None:
            clean["timestamp"] = clean["timestamp"].dt.tz_localize(
                IST, ambiguous="NaT", nonexistent="shift_forward"
            )
        else:
            clean["timestamp"] = clean["timestamp"].dt.tz_convert(IST)
        clean["device_id"] = clean["device_id"].astype("string")
        unknown_fault_count = 0
        format_name = "2.x"
    else:
        raise ValueError(f"Unrecognised telemetry layout in {file_path.name}: {raw.columns.tolist()}")

    clean = clean.drop_duplicates()
    clean = clean.sort_values(["device_id", "timestamp"], kind="stable").reset_index(drop=True)

    if devices is not None:
        registry = devices.set_index("device_id")
        clean["system_type"] = clean["device_id"].map(registry["system_type"])
        clean["firmware"] = clean["device_id"].map(registry["gateway_fw"])

    clean = add_suspicious_flags(clean, devices)
    metadata = {
        "format": format_name,
        "duplicate_rows_removed": duplicate_count,
        "out_of_order_rows": out_of_order,
        "unknown_fault_count": unknown_fault_count,
    }
    return (clean, metadata) if include_quality_metadata else clean


def add_suspicious_flags(frame: pd.DataFrame, devices: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """Add explicit data-quality flags; never delete the flagged rows."""
    out = frame.copy()
    registry = devices.set_index("device_id") if devices is not None else None

    def numeric(name: str) -> pd.Series:
        return pd.to_numeric(out[name], errors="coerce")

    out["suspicious_timestamp"] = (
        out["timestamp"].isna()
        | (out["timestamp"] < PERIOD_START)
        | (out["timestamp"] > PERIOD_END)
    )
    out["suspicious_grid_voltage_v"] = numeric("grid_voltage_v").notna() & (
        (numeric("grid_voltage_v") < 0) | (numeric("grid_voltage_v") > 300)
    )
    out["suspicious_grid_power_w"] = numeric("grid_power_w").notna() & (
        (numeric("grid_power_w") < -15000) | (numeric("grid_power_w") > 15000)
    )
    out["suspicious_pv_power_w"] = numeric("pv_power_w").notna() & (
        (numeric("pv_power_w") < 0) | (numeric("pv_power_w") > 10000)
    )
    out["suspicious_load_power_w"] = numeric("load_power_w").notna() & (
        (numeric("load_power_w") < 0) | (numeric("load_power_w") > 15000)
    )
    out["suspicious_battery_voltage_v"] = numeric("battery_voltage_v").notna() & (
        (numeric("battery_voltage_v") < 5) | (numeric("battery_voltage_v") > 70)
    )
    out["suspicious_battery_current_a"] = numeric("battery_current_a").notna() & (
        (numeric("battery_current_a") < -1000) | (numeric("battery_current_a") > 1000)
    )
    out["suspicious_battery_soc_pct"] = numeric("battery_soc_pct").notna() & (
        (numeric("battery_soc_pct") < 0) | (numeric("battery_soc_pct") > 100)
    )
    out["suspicious_battery_soh_pct"] = numeric("battery_soh_pct").notna() & (
        (numeric("battery_soh_pct") < 0) | (numeric("battery_soh_pct") > 100)
    )
    out["suspicious_battery_temp_c"] = numeric("battery_temp_c").notna() & (
        (numeric("battery_temp_c") < -20) | (numeric("battery_temp_c") > 85)
    )
    out["suspicious_cell_imbalance_mv"] = numeric("cell_imbalance_mv").notna() & (
        (numeric("cell_imbalance_mv") < 0) | (numeric("cell_imbalance_mv") > 500)
    )
    out["suspicious_cycle_count"] = numeric("cycle_count").notna() & (
        (numeric("cycle_count") < 0) | (numeric("cycle_count") > 100000)
    )

    if registry is not None:
        rated_w = out["device_id"].map(registry["rated_w"])
        pv_capacity = out["device_id"].map(registry["pv_capacity_wp"])
        out["overload_candidate"] = (
            numeric("load_power_w").notna()
            & rated_w.notna()
            & (numeric("load_power_w") > rated_w)
        )
        out["load_above_150pct_rated_w"] = (
            numeric("load_power_w").notna() & rated_w.notna()
            & (numeric("load_power_w") > 1.5 * rated_w)
        )
        out["pv_above_150pct_rated_wp"] = (
            numeric("pv_power_w").notna() & pv_capacity.notna()
            & (numeric("pv_power_w") > 1.5 * pv_capacity)
        )
    else:
        out["overload_candidate"] = False
        out["load_above_150pct_rated_w"] = False
        out["pv_above_150pct_rated_wp"] = False

    out["battery_temp_c_original"] = numeric("battery_temp_c").copy()
    out["battery_soc_pct_original"] = numeric("battery_soc_pct").copy()
    out["battery_temp_c_clean"] = numeric("battery_temp_c").mask(
        numeric("battery_temp_c") == -40
    )
    out["battery_soc_pct_clean"] = numeric("battery_soc_pct").mask(
        numeric("battery_soc_pct") == 255
    )

    out["in_period"] = (
        out["timestamp"].notna()
        & (out["timestamp"] >= PERIOD_START)
        & (out["timestamp"] <= PERIOD_END)
    )

    flag_columns = [column for column in out.columns if column.startswith("suspicious_")]
    flag_columns += ["load_above_150pct_rated_w", "pv_above_150pct_rated_wp"]
    out["is_valid"] = ~out[flag_columns].fillna(False).any(axis=1)
    return out


def gap_summary(frame: pd.DataFrame) -> tuple[int, float]:
    times = frame["timestamp"].dropna()
    times = times[(times >= PERIOD_START) & (times <= PERIOD_END)]
    times = times.drop_duplicates().sort_values()
    if len(times) < 2:
        return 0, 0.0
    differences = times.diff().dropna()
    gaps = differences[differences > pd.Timedelta(minutes=5)]
    missing_intervals = int(sum(
        max(0, int(gap / pd.Timedelta(minutes=5)) - 1) for gap in gaps
    ))
    longest_gap = float(gaps.max() / pd.Timedelta(minutes=1)) if len(gaps) else 0.0
    return missing_intervals, longest_gap


def data_quality_row(frame: pd.DataFrame, metadata: dict, registry_row: pd.Series) -> dict:
    device_id = str(frame["device_id"].iloc[0])
    missing_intervals, longest_gap = gap_summary(frame)
    timestamps = frame["timestamp"].dropna()
    number_of_rows = len(frame)
    in_period_rows = int(frame["in_period"].fillna(False).sum()) if "in_period" in frame else number_of_rows
    percent_missing = max(
        0.0, 100 * (EXPECTED_READINGS - in_period_rows) / EXPECTED_READINGS
    )

    row = {
        "device_id": device_id,
        "system_type": registry_row["system_type"],
        "firmware": registry_row["gateway_fw"],
        "number_of_rows": number_of_rows,
        "in_period_rows": int(frame["in_period"].fillna(False).sum()) if "in_period" in frame else number_of_rows,
        "out_of_period_rows": int((~frame["in_period"].fillna(False)).sum()) if "in_period" in frame else 0,
        "first_timestamp": timestamps.min() if len(timestamps) else pd.NaT,
        "last_timestamp": timestamps.max() if len(timestamps) else pd.NaT,
        "expected_readings": EXPECTED_READINGS,
        "percent_readings_missing": round(percent_missing, 4),
        "duplicate_rows_removed": metadata["duplicate_rows_removed"],
        "out_of_order_rows": metadata["out_of_order_rows"],
        "5_minute_gaps": missing_intervals,
        "longest_gap_minutes": longest_gap,
        "undocumented_err_values": metadata["unknown_fault_count"],
    }
    for column in frame.columns:
        if column.startswith("suspicious_"):
            row[column.replace("suspicious_", "suspicious_count_")] = int(
                frame[column].fillna(False).sum()
            )
    row["load_above_150pct_rated_w_count"] = int(
        frame["load_above_150pct_rated_w"].fillna(False).sum()
    )
    row["pv_above_150pct_rated_wp_count"] = int(
        frame["pv_above_150pct_rated_wp"].fillna(False).sum()
    )
    return row


def load_all_telemetry(
    telemetry_dir: str | Path,
    devices_path: str | Path,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    telemetry_dir = Path(telemetry_dir)
    devices = pd.read_csv(devices_path)
    registry = devices.set_index("device_id")
    frames = []
    quality_rows = []

    for file_path in sorted(telemetry_dir.glob("SV-*.csv")):
        device_id = file_path.stem
        if device_id not in registry.index:
            raise ValueError(f"Telemetry file has no devices.csv entry: {device_id}")
        frame, metadata = clean_telemetry_file(
            file_path, devices=devices, include_quality_metadata=True
        )
        frames.append(frame)
        quality_rows.append(data_quality_row(frame, metadata, registry.loc[device_id]))

    combined = pd.concat(frames, ignore_index=True)
    quality = pd.DataFrame(quality_rows).sort_values("device_id").reset_index(drop=True)
    return combined, quality


def compare_csv_to_parquet(
    telemetry_dir: str | Path,
    parquet_path: str | Path,
    devices: pd.DataFrame,
    sample_size: int = 5,
) -> pd.DataFrame:
    """Compare sampled fw 2.x CSV units with all_devices.parquet."""
    parquet = pd.read_parquet(parquet_path)
    parquet["timestamp"] = pd.to_datetime(parquet["timestamp"], errors="coerce")
    if parquet["timestamp"].dt.tz is None:
        parquet["timestamp"] = parquet["timestamp"].dt.tz_localize(
            IST, ambiguous="NaT", nonexistent="shift_forward"
        )
    else:
        parquet["timestamp"] = parquet["timestamp"].dt.tz_convert(IST)

    fw2_ids = devices.loc[
        devices["gateway_fw"].astype(str).str.startswith("2."),
        "device_id",
    ].tolist()[:sample_size]
    results = []
    numeric_columns = [
        "grid_voltage_v", "grid_power_w", "pv_power_w", "load_power_w",
        "battery_voltage_v", "battery_current_a", "battery_soc_pct",
        "battery_soh_pct", "battery_temp_c", "cell_imbalance_mv", "cycle_count",
    ]

    for device_id in fw2_ids:
        csv_clean = clean_telemetry_file(
            Path(telemetry_dir) / f"{device_id}.csv", devices=devices
        )
        pq = parquet.loc[parquet["device_id"].astype(str) == device_id].copy()
        pq = pq.sort_values("timestamp").reset_index(drop=True)
        csv_clean = csv_clean.sort_values("timestamp").reset_index(drop=True)

        merged = csv_clean.merge(
            pq,
            on=["device_id", "timestamp"],
            how="outer",
            suffixes=("_csv", "_pq"),
            indicator=True,
        )
        mismatches = 0
        for column in numeric_columns:
            csv_values = np.array([
                np.nan if pd.isna(value) else float(value)
                for value in pd.to_numeric(merged[f"{column}_csv"], errors="coerce")
            ], dtype=float)
            pq_values = np.array([
                np.nan if pd.isna(value) else float(value)
                for value in pd.to_numeric(merged[f"{column}_pq"], errors="coerce")
            ], dtype=float)
            mismatches += int(
                (~np.isclose(csv_values, pq_values, rtol=1e-9, atol=1e-6, equal_nan=True)).sum()
            )

        for column in ["battery_status", "fault_code"]:
            mismatches += int(
                (merged[f"{column}_csv"].fillna("<empty>")
                 != merged[f"{column}_pq"].fillna("<empty>")).sum()
            )

        results.append({
            "device_id": device_id,
            "csv_rows": len(csv_clean),
            "parquet_rows": len(pq),
            "row_counts_match": len(csv_clean) == len(pq),
            "timestamp_or_value_mismatches": mismatches,
        })
    return pd.DataFrame(results)
