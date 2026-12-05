from pathlib import Path

import numpy as np
import pandas as pd


def fw_format(value: object) -> str:
    text = str(value)
    return "1.x" if text.startswith("1.") else "2.x"


def solar_timing_tables(clean: pd.DataFrame, devices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    solar = clean.loc[clean["system_type"].isin(["solar_hybrid", "grid_tie_solar"])].copy()
    solar["firmware_format"] = solar["firmware"].map(fw_format)
    solar["hour"] = solar["timestamp"].dt.hour
    solar["pv_capacity_wp"] = solar["device_id"].map(
        devices.set_index("device_id")["pv_capacity_wp"]
    )
    solar["battery_capacity_ah"] = solar["device_id"].map(
        devices.set_index("device_id")["battery_capacity_ah"]
    )

    curve = (
        solar.groupby(["firmware_format", "system_type", "hour"], as_index=False)["pv_power_w"]
        .mean()
        .rename(columns={"pv_power_w": "average_pv_power_w"})
    )

    peak_rows = []
    for (device_id, system_type, firmware_format, pv_capacity, battery_capacity), group in solar.groupby(
        ["device_id", "system_type", "firmware_format", "pv_capacity_wp", "battery_capacity_ah"],
        sort=True,
    ):
        peak_hour = int(
            group.groupby("hour")["pv_power_w"].mean().idxmax()
        )
        peak_rows.append({
            "device_id": device_id,
            "system_type": system_type,
            "firmware": firmware_format,
            "pv_capacity_wp": pv_capacity,
            "battery_capacity_ah": battery_capacity,
            "peak_hour": peak_hour,
        })
    peaks = pd.DataFrame(peak_rows)

    sunny = solar.copy()
    sunny["date"] = sunny["timestamp"].dt.date
    daily_best = sunny.groupby("device_id")["pv_power_w"].transform(
        lambda values: values.max()
    )
    daily_max = sunny.groupby(["device_id", "date"])["pv_power_w"].transform("max")
    unit_best = sunny.groupby("device_id")["pv_power_w"].transform(
        lambda values: values.max()
    )
    sunny = sunny.loc[daily_max >= 0.70 * unit_best].copy()
    sunny_curve = (
        sunny.groupby(["firmware_format", "system_type", "hour"], as_index=False)["pv_power_w"]
        .mean()
        .rename(columns={"pv_power_w": "average_sunny_pv_power_w"})
    )
    return curve, peaks, sunny_curve


def solar_soc_profile(clean: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    hybrid = clean.loc[
        (clean["system_type"] == "solar_hybrid")
        & (clean["firmware"].astype(str).str.startswith("2."))
        & clean["in_period"]
    ].copy()
    hybrid["hour"] = hybrid["timestamp"].dt.hour
    hybrid["date"] = hybrid["timestamp"].dt.date

    hourly_soc = (
        hybrid.groupby("hour", as_index=False)["battery_soc_pct_clean"]
        .mean()
        .rename(columns={"battery_soc_pct_clean": "average_battery_soc_pct"})
    )

    first95 = []
    for (device_id, date), group in hybrid.groupby(["device_id", "date"], sort=True):
        reached = group.loc[group["battery_soc_pct_clean"] >= 95].sort_values("timestamp")
        first95.append({
            "device_id": device_id,
            "date": date,
            "first_95_hour": reached["timestamp"].dt.hour.iloc[0] if len(reached) else np.nan,
        })
    first95_df = pd.DataFrame(first95)
    average_first95 = (
        first95_df["first_95_hour"].mean()
        if len(first95_df) and first95_df["first_95_hour"].notna().any()
        else np.nan
    )
    first100 = []
    for (device_id, date), group in hybrid.groupby(["device_id", "date"], sort=True):
        reached = group.loc[group["battery_soc_pct_clean"] >= 100].sort_values("timestamp")
        first100.append({
            "device_id": device_id,
            "date": date,
            "first_100_hour": reached["timestamp"].dt.hour.iloc[0] if len(reached) else np.nan,
        })
    first100_df = pd.DataFrame(first100)
    avg100 = first100_df["first_100_hour"].mean() if len(first100_df) else np.nan
    return hourly_soc, pd.DataFrame([{
        "average_unit_day_first_95_hour": average_first95,
        "days_reaching_95pct_or_more": int(first95_df["first_95_hour"].notna().sum()),
        "average_unit_day_first_100_hour": avg100,
        "days_reaching_100pct_or_more": int(first100_df["first_100_hour"].notna().sum()),
    }])


def voltage_distribution(clean: pd.DataFrame) -> pd.DataFrame:
    rows = []
    voltage = pd.to_numeric(clean["grid_voltage_v"], errors="coerce")
    clean = clean.assign(_grid_voltage=voltage)
    for (system_type, firmware), group in clean.groupby(
        ["system_type", "firmware"], sort=True
    ):
        values = pd.to_numeric(group["_grid_voltage"], errors="coerce").dropna()
        percentiles = values.quantile([0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99])
        rows.append({
            "system_type": system_type,
            "firmware": fw_format(firmware),
            "n_readings": len(values),
            "p01": percentiles.loc[0.01],
            "p05": percentiles.loc[0.05],
            "p25": percentiles.loc[0.25],
            "p50": percentiles.loc[0.50],
            "p75": percentiles.loc[0.75],
            "p95": percentiles.loc[0.95],
            "p99": percentiles.loc[0.99],
            "below_50_count": int((values < 50).sum()),
            "50_to_180_count": int(((values >= 50) & (values <= 180)).sum()),
            "180_to_260_count": int(((values > 180) & (values <= 260)).sum()),
            "above_260_count": int((values > 260).sum()),
        })
    return pd.DataFrame(rows)


def low_voltage_examples(clean: pd.DataFrame, devices: pd.DataFrame, unit_ids: list[str]) -> pd.DataFrame:
    examples = []
    for device_id in unit_ids:
        group = clean.loc[
            (clean["device_id"] == device_id)
            & clean["in_period"]
        ].sort_values("timestamp").copy()
        low = group.loc[pd.to_numeric(group["grid_voltage_v"], errors="coerce") < 50].copy()
        if not len(low):
            examples.append({
                "device_id": device_id,
                "low_stretch_count": 0,
            })
            continue

        low["_low"] = True
        low["_gap"] = (
            low["timestamp"].diff() > pd.Timedelta(minutes=5)
        )
        low["_stretch"] = low["_gap"].cumsum()
        for stretch_id, stretch in low.groupby("_stretch"):
            times = stretch["timestamp"]
            duration = (times.max() - times.min()).total_seconds() / 60
            examples.append({
                "device_id": device_id,
                "system_type": stretch["system_type"].iloc[0],
                "start": times.min(),
                "end": times.max(),
                "duration_minutes": duration,
                "reading_count": len(stretch),
                "median_load_power_w": stretch["load_power_w"].median(),
                "load_status_change": stretch["load_power_w"].nunique() > 1,
                "battery_statuses": ", ".join(sorted(stretch["battery_status"].dropna().unique())),
                "battery_status_change": stretch["battery_status"].nunique(dropna=True) > 1,
            })
    return pd.DataFrame(examples)


def overload_e01_tables(clean: pd.DataFrame, devices: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    candidates = clean.loc[clean["overload_candidate"]]
    e01 = clean.loc[clean["fault_code"] == "E01"]
    cross = pd.DataFrame([{
        "candidate_rows": len(candidates),
        "candidate_with_e01_pct": 100 * (candidates["fault_code"] == "E01").mean() if len(candidates) else 0,
        "e01_rows": len(e01),
        "e01_with_candidate_pct": 100 * e01["overload_candidate"].mean() if len(e01) else 0,
    }])

    registry = devices.set_index("device_id")
    no_overload_e01 = e01.loc[~e01["overload_candidate"]].copy()
    no_overload_e01["load_rated_ratio"] = (
        pd.to_numeric(no_overload_e01["load_power_w"], errors="coerce")
        / no_overload_e01["device_id"].map(registry["rated_w"])
    )
    percentiles = no_overload_e01["load_rated_ratio"].quantile(
        [0.01, 0.05, 0.25, 0.50, 0.75, 0.95, 0.99]
    )
    ratios = pd.DataFrame([{
        "e01_rows_without_overload_candidate": len(no_overload_e01),
        "p01": percentiles.loc[0.01],
        "p05": percentiles.loc[0.05],
        "p25": percentiles.loc[0.25],
        "p50": percentiles.loc[0.50],
        "p75": percentiles.loc[0.75],
        "p95": percentiles.loc[0.95],
        "p99": percentiles.loc[0.99],
    }])

    e01_ratio = e01.copy()
    e01_ratio["model"] = e01_ratio["device_id"].map(registry["model"])
    e01_ratio["load_rated_ratio"] = (
        pd.to_numeric(e01_ratio["load_power_w"], errors="coerce")
        / e01_ratio["device_id"].map(registry["rated_w"])
    )
    model_consistency = (
        e01_ratio.groupby(["system_type", "model"], as_index=False)
        .agg(
            e01_rows=("fault_code", "size"),
            ratio_median=("load_rated_ratio", "median"),
            ratio_p25=("load_rated_ratio", lambda values: values.quantile(0.25)),
            ratio_p75=("load_rated_ratio", lambda values: values.quantile(0.75)),
        )
    )
    ratio_table = pd.DataFrame([{
        "e01_rows_without_overload_candidate": ratios.iloc[0]["e01_rows_without_overload_candidate"],
        "p01": ratios.iloc[0]["p01"],
        "p05": ratios.iloc[0]["p05"],
        "p25": ratios.iloc[0]["p25"],
        "p50": ratios.iloc[0]["p50"],
        "p75": ratios.iloc[0]["p75"],
        "p95": ratios.iloc[0]["p95"],
        "p99": ratios.iloc[0]["p99"],
    }])
    return cross, ratio_table, model_consistency


def undocumented_err_comparison(
    clean: pd.DataFrame,
    telemetry_dir: Path,
    devices: pd.DataFrame,
) -> pd.DataFrame:
    registry = clean.groupby("device_id").first()[["system_type", "firmware"]].to_dict("index")
    rated_w = devices.set_index("device_id")["rated_w"]
    records = []
    for path in sorted(telemetry_dir.glob("SV-*.csv")):
        raw = pd.read_csv(path)
        if "err" not in raw:
            continue
        err = pd.to_numeric(raw["err"], errors="coerce")
        timestamps = pd.to_datetime(raw["ts"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
        unit = path.stem
        unit_clean = clean.loc[clean["device_id"] == unit]
        for code in [17, 33]:
            special = raw.loc[err == code]
            special_times = timestamps.loc[err == code]
            normal_times = timestamps.loc[~err.isin([17, 33])]

            special_clean = unit_clean.loc[
                unit_clean["timestamp"].isin(special_times)
            ]
            normal_clean = unit_clean.loc[
                unit_clean["timestamp"].isin(normal_times)
            ]
            if not len(special_clean):
                continue

            records.append({
                "err_value": code,
                "device_id": unit,
                "row_count": len(special_clean),
                "special_median_load_rated_w": (
                    pd.to_numeric(special_clean["load_power_w"], errors="coerce").median()
                    / rated_w.loc[unit]
                ),
                "special_median_grid_voltage_v": special_clean["grid_voltage_v"].median(),
                "special_median_battery_soc_pct": special_clean["battery_soc_pct"].median(),
                "special_battery_status_modes": ", ".join(
                    special_clean["battery_status"].value_counts().head(2).index.astype(str)
                ),
                "normal_median_load_rated_w": (
                    pd.to_numeric(normal_clean["load_power_w"], errors="coerce").median()
                    / rated_w.loc[unit]
                ),
                "normal_median_grid_voltage_v": normal_clean["grid_voltage_v"].median(),
                "normal_median_battery_soc_pct": normal_clean["battery_soc_pct"].median(),
                "normal_battery_status_modes": ", ".join(
                    normal_clean["battery_status"].value_counts().head(2).index.astype(str)
                ),
            })
    return pd.DataFrame(records)


def sentinel_affected_table(clean: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for device_id, group in clean.groupby("device_id", sort=True):
        rows.append({
            "device_id": device_id,
            "temperature_-40C_readings": int(
                (group["battery_temp_c_original"] == -40).sum()
            ),
            "soc_255pct_readings": int(
                (group["battery_soc_pct_original"] == 255).sum()
            ),
        })
    return pd.DataFrame(rows)
