from pathlib import Path

import numpy as np
import pandas as pd

from src.cleaning import IST, PERIOD_START, PERIOD_END


def out_of_period_table(clean: pd.DataFrame) -> pd.DataFrame:
    out = clean.loc[~clean["in_period"]].copy()
    rows = []
    for device_id, group in out.groupby("device_id", sort=True):
        timestamps = group["timestamp"].sort_values()
        if len(timestamps):
            differences = timestamps.diff().dropna()
            spacing = differences.dt.total_seconds().div(60).median()
            min_ts, max_ts = timestamps.min(), timestamps.max()
            in_period_count = int(
                clean.loc[clean["device_id"] == device_id, "in_period"].sum()
            )
        else:
            spacing = np.nan
            min_ts = max_ts = pd.NaT
            in_period_count = int(
                clean.loc[clean["device_id"] == device_id, "in_period"].sum()
            )
        rows.append({
            "device_id": device_id,
            "out_of_period_rows": len(group),
            "first_out_of_period": min_ts,
            "last_out_of_period": max_ts,
            "median_spacing_minutes": spacing,
            "in_period_rows": in_period_count,
        })
    return pd.DataFrame(rows)


def overload_tables(
    clean: pd.DataFrame,
    devices: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    registry = devices.set_index("device_id")
    values = clean.loc[clean["overload_candidate"]].copy()
    rows = []
    for threshold in [100, 120, 150, 300]:
        ratio = pd.to_numeric(values["load_power_w"], errors="coerce") / values["device_id"].map(
            registry["rated_w"]
        )
        count = int((ratio > threshold / 100).sum())
        rows.append({"threshold_pct_of_rated_w": threshold, "candidate_row_count": count})
    threshold_table = pd.DataFrame(rows)

    ratio = pd.to_numeric(clean["load_power_w"], errors="coerce") / clean["device_id"].map(
        registry["rated_w"]
    )
    top = (
        clean.assign(load_ratio=ratio)
        .loc[lambda frame: frame["overload_candidate"]]
        .groupby("device_id", sort=False)
        .agg(
            overload_candidate_rows=("overload_candidate", "sum"),
            max_load_ratio=("load_ratio", "max"),
            e01_rows=("fault_code", lambda values: int((values == "E01").sum())),
        )
        .reset_index()
        .sort_values(["overload_candidate_rows", "max_load_ratio"], ascending=False)
        .head(10)
    )
    return threshold_table, top


def overload_cross_table(clean: pd.DataFrame) -> pd.DataFrame:
    candidates = clean.loc[clean["overload_candidate"]]
    e01 = clean.loc[clean["fault_code"] == "E01"]
    return pd.DataFrame([{
        "overload_candidate_rows": len(candidates),
        "candidate_rows_with_e01": int((candidates["fault_code"] == "E01").sum()),
        "share_candidate_with_e01_pct": (
            100 * (candidates["fault_code"] == "E01").mean() if len(candidates) else 0
        ),
        "e01_rows": len(e01),
        "e01_rows_with_overload_candidate": int(e01["overload_candidate"].sum()),
        "share_e01_with_candidate_pct": (
            100 * e01["overload_candidate"].mean() if len(e01) else 0
        ),
        "negative_load_rows": int((clean["load_power_w"] < 0).sum()),
        "above_15000w_rows": int((clean["load_power_w"] > 15000).sum()),
    }])


def suspicious_temperature_soc_tables(
    clean: pd.DataFrame,
    telemetry_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    temperature = clean.loc[clean["suspicious_battery_temp_c"]].copy()
    soc = clean.loc[clean["suspicious_battery_soc_pct"]].copy()

    temperature_counts = (
        temperature.groupby(["device_id", "firmware"])
        .size()
        .rename("count")
        .reset_index()
        .assign(check="suspicious_temperature")
    )
    soc_counts = (
        soc.groupby(["device_id", "firmware"])
        .size()
        .rename("count")
        .reset_index()
        .assign(check="suspicious_soc")
    )
    per_unit = pd.concat(
        [temperature_counts, soc_counts],
        ignore_index=True,
    ).sort_values(["device_id", "check"])

    raw_values = []
    for path in sorted(telemetry_dir.glob("SV-*.csv")):
        raw = pd.read_csv(path)
        if "ts" not in raw.columns:
            continue
        device_id = path.stem
        if "tbat" in raw:
            for value, count in raw["tbat"].value_counts(dropna=False).items():
                raw_values.append({
                    "device_id": device_id,
                    "raw_column": "tbat",
                    "raw_value": value,
                    "count": int(count),
                })
        if "soc" in raw:
            for value, count in raw["soc"].value_counts(dropna=False).items():
                raw_values.append({
                    "device_id": device_id,
                    "raw_column": "soc",
                    "raw_value": value,
                    "count": int(count),
                })

    suspicious = pd.concat([
        temperature.assign(value_type="temperature_c", value=temperature["battery_temp_c"]),
        soc.assign(value_type="soc_pct", value=soc["battery_soc_pct"]),
    ], ignore_index=True)
    by_sentinel = (
        suspicious.groupby(["value_type", "value"], dropna=False)
        .agg(
            count=("value", "size"),
            units=("device_id", "nunique"),
            e06_rows=("fault_code", lambda values: int((values == "E06").sum())),
        )
        .reset_index()
    )
    raw_table = pd.DataFrame(raw_values)
    repeated_raw = raw_table.loc[raw_table["count"] > 1].copy()
    return per_unit, pd.concat([
        repeated_raw.assign(summary="repeated_raw_value"),
        by_sentinel.assign(summary="converted_suspicious_value"),
    ], ignore_index=True)


def battery_current_sign_table(clean: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    firmware = clean["firmware"].astype(str).map(
        lambda value: "1.x" if value.startswith("1.") else "2.x"
    )
    rows = []
    for (system_type, fw), group in clean.assign(firmware_format=firmware).groupby(
        ["system_type", "firmware_format"], sort=True
    ):
        for status in ["charging", "discharging", "idle"]:
            subset = group.loc[group["battery_status"] == status]
            median = subset["battery_current_a"].median()
            if status == "charging":
                disagreement = int((subset["battery_current_a"] >= 0).sum())
            elif status == "discharging":
                disagreement = int((subset["battery_current_a"] <= 0).sum())
            else:
                disagreement = 0
            pct = 100 * disagreement / len(subset) if len(subset) else 0
            rows.append({
                "system_type": system_type,
                "firmware_format": fw,
                "battery_status": status,
                "row_count": len(subset),
                "median_battery_current_a": median,
                "sign_disagreement_rows": disagreement,
                "sign_disagreement_pct": pct,
            })

    summary = pd.DataFrame(rows)
    fixed = clean.copy()
    fixed["battery_status_sign_fixed"] = (
        ((fixed["battery_status"] == "charging") & (fixed["battery_current_a"] >= 0))
        | ((fixed["battery_status"] == "discharging") & (fixed["battery_current_a"] <= 0))
    )
    return summary, fixed


def solar_hour_table(
    clean: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    solar = clean.loc[
        (clean["system_type"] == "solar_hybrid")
        & clean["in_period"]
    ].copy()
    solar["firmware_format"] = solar["firmware"].astype(str).map(
        lambda value: "1.x" if value.startswith("1.") else "2.x"
    )
    solar["hour"] = solar["timestamp"].dt.hour
    hourly = (
        solar.groupby(["firmware_format", "hour"], as_index=False)["pv_power_w"]
        .mean()
        .rename(columns={"pv_power_w": "average_pv_power_w"})
    )
    peaks = hourly.loc[
        hourly.groupby("firmware_format")["average_pv_power_w"].idxmax()
    ][["firmware_format", "hour", "average_pv_power_w"]].reset_index(drop=True)
    return hourly, peaks


def duplicate_tables(
    telemetry_dir: Path,
    parquet_path: Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    exact_removed = []
    conflicting_keys = []
    parquet = pd.read_parquet(parquet_path)
    for path in sorted(telemetry_dir.glob("SV-*.csv")):
        raw = pd.read_csv(path)
        duplicate_count = int(raw.duplicated().sum())
        parquet_duplicate_count = 0
        if "ts" not in raw:
            subset = raw.copy()
            subset["timestamp"] = pd.to_datetime(subset["timestamp"], errors="coerce")
            duplicate_mask = subset.duplicated(keep=False)
            duplicate_rows = subset.loc[duplicate_mask]
            if len(parquet):
                pq_subset = parquet.loc[
                    parquet["device_id"].astype(str) == path.stem
                ].copy()
                pq_subset["timestamp"] = pd.to_datetime(
                    pq_subset["timestamp"], errors="coerce"
                )
                pq_subset = pq_subset[
                    ["timestamp"] + [c for c in pq_subset if c != "timestamp"]
                ]
                parquet_duplicate_count = int(
                    pq_subset.duplicated().sum()
                )
        exact_removed.append({
            "device_id": path.stem,
            "exact_duplicate_rows_removed": duplicate_count,
            "duplicates_present_in_parquet": (
                parquet_duplicate_count if "ts" not in raw else None
            ),
        })
        if "timestamp" in raw:
            subset = raw.copy()
            subset["timestamp"] = pd.to_datetime(subset["timestamp"], errors="coerce")
            key_counts = subset.groupby(["device_id", "timestamp"], dropna=False).size()
            conflicting = key_counts[key_counts > 1].index
            differing = 0
            for device_id, timestamp in conflicting:
                group = subset.loc[
                    (subset["device_id"] == device_id)
                    & (subset["timestamp"] == timestamp)
                ].drop(columns=["device_id", "timestamp"])
                if len(group.drop_duplicates()) > 1:
                    differing += 1
            if differing:
                conflicting_keys.append({
                    "device_id": path.stem,
                    "same_key_different_value_count": differing,
                })

    exact_removed_df = pd.DataFrame(exact_removed).sort_values(
        "exact_duplicate_rows_removed", ascending=False
    )
    conflicting_df = pd.DataFrame(conflicting_keys)
    return exact_removed_df, conflicting_df


def gap_and_grid_voltage_table(
    clean: pd.DataFrame,
    devices: pd.DataFrame,
) -> pd.DataFrame:
    registry = devices.set_index("device_id")
    rows = []
    for device_id, group in clean.groupby("device_id", sort=True):
        in_period = group.loc[
            group["in_period"]
        ].drop_duplicates("timestamp").sort_values("timestamp")
        differences = in_period["timestamp"].diff().dropna()
        gaps = differences[differences > pd.Timedelta(minutes=5)]
        minor = int(((gaps > pd.Timedelta(minutes=5)) & (gaps <= pd.Timedelta(minutes=15))).sum())
        notable = int(((gaps > pd.Timedelta(minutes=15)) & (gaps <= pd.Timedelta(minutes=60))).sum())
        major = int((gaps > pd.Timedelta(minutes=60)).sum())
        longest = float(gaps.max() / pd.Timedelta(minutes=1)) if len(gaps) else 0.0
        voltage = pd.to_numeric(group["grid_voltage_v"], errors="coerce")
        total = int(voltage.notna().sum())
        below_50 = int((voltage < 50).sum())
        from_50_to_180 = int(((voltage >= 50) & (voltage <= 180)).sum())
        above_260 = int((voltage > 260).sum())
        rows.append({
            "device_id": device_id,
            "system_type": registry.loc[device_id, "system_type"],
            "minor_gaps_5_to_15_min": minor,
            "notable_gaps_15_to_60_min": notable,
            "major_gaps_over_60_min": major,
            "longest_gap_minutes": longest,
            "grid_voltage_rows": total,
            "share_below_50_pct": 100 * below_50 / total if total else 0,
            "share_50_to_180_pct": 100 * from_50_to_180 / total if total else 0,
            "share_above_260_pct": 100 * above_260 / total if total else 0,
        })
    return pd.DataFrame(rows)


def undocumented_err_table(
    telemetry_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    values = []
    examples = []
    for path in sorted(telemetry_dir.glob("SV-*.csv")):
        raw = pd.read_csv(path)
        if "err" not in raw:
            continue
        err = pd.to_numeric(raw["err"], errors="coerce")
        undocumented = err.notna() & ~err.isin([0, 1, 2, 3, 4, 5, 6])
        for value, count in err.loc[undocumented].value_counts().items():
            values.append({
                "device_id": path.stem,
                "undocumented_err_value": value,
                "count": int(count),
            })
        moments = raw.loc[undocumented].head(5)
        for _, row in moments.iterrows():
            examples.append({
                "device_id": path.stem,
                "undocumented_err_value": row["err"],
                "soc": row["soc"],
                "battery_status": row["state"],
                "load_power_w": row["p_out"],
                "grid_voltage_v": row["vac_in"],
            })
    return pd.DataFrame(values), pd.DataFrame(examples)


def missing_reading_top10(quality: pd.DataFrame) -> pd.DataFrame:
    return quality.sort_values(
        "percent_readings_missing", ascending=False
    )[[
        "device_id", "system_type", "firmware", "number_of_rows",
        "in_period_rows", "out_of_period_rows",
        "percent_readings_missing",
    ]].head(10).reset_index(drop=True)
