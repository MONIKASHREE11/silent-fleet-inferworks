from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu


def clean_valid(frame):
    return frame.loc[
        frame["in_period"].fillna(False)
        & frame["is_valid"].fillna(False)
    ].copy()


def load_metrics(clean, devices):
    registry = devices.set_index("device_id")
    rows = []
    for device_id, group in clean.groupby("device_id"):
        rated = float(registry.loc[device_id, "rated_w"])
        load = pd.to_numeric(group["load_power_w"], errors="coerce").dropna()
        ratio = load / rated
        rows.append({
            "device_id": device_id,
            "e01_readings": int((group["fault_code"] == "E01").sum()),
            "e01_hours": int((group["fault_code"] == "E01").sum()) * 5 / 60,
            "p99_load_rated_w": float(ratio.quantile(0.99)) if len(ratio) else np.nan,
            "p99.9_load_rated_w": float(ratio.quantile(0.999)) if len(ratio) else np.nan,
            "max_load_rated_w": float(ratio.max()) if len(ratio) else np.nan,
        })
    return pd.DataFrame(rows).sort_values(
        ["e01_hours", "p99.9_load_rated_w"], ascending=False
    )


def refined_call_list(cards, devices, catalogue, clean):
    load = load_metrics(clean, devices)
    cards = cards.merge(
        load[[
            "device_id", "e01_readings", "e01_hours",
            "p99.9_load_rated_w", "max_load_rated_w",
        ]],
        on="device_id",
        how="left",
    )
    ranked_load = load.loc[load["e01_readings"] > 0].sort_values(
        ["e01_hours", "p99.9_load_rated_w"],
        ascending=False,
    )
    top_now = set(ranked_load.head(10)["device_id"])
    if "SV-0014" in top_now:
        top_now.remove("SV-0014")
        next_units = ranked_load.loc[
            ~ranked_load["device_id"].isin(top_now)
        ].sort_values("e01_hours", ascending=False)
        for device_id in next_units["device_id"]:
            if device_id != "SV-0014":
                top_now.add(device_id)
                break
    calls = []
    for _, row in cards.iterrows():
        if row["call_class"] == "MONITOR":
            continue
        if row["device_id"] in top_now:
            call_class = "CALL NOW"
        elif row["call_class"] == "CALL NOW":
            call_class = "CALL THIS WEEK"
        else:
            call_class = row["call_class"]
        if call_class in ["MONITOR"]:
            continue
        main_cause = row["call_class"]
        if row["e01_count"] > 0:
            main_cause = "E01 readings / hours in overload"
            proof = (
                f"{int(row['e01_readings'])} E01 readings / "
                f"{row['e01_hours']:.1f} h; "
                f"p99={row['p99_load_rated_w']:.2f}; "
                f"p99.9={row['p99.9_load_rated_w']:.2f}; "
                f"max={row['max_load_rated_w']:.2f}"
            )
        elif row["e03_count"] > 0:
            main_cause = "low-battery shutdown"
            proof = f"{int(row['e03_count'])} E03 readings"
        elif pd.notna(row["estimated_runtime_hours"]) and row["runtime_short_vs_longest_cut"]:
            main_cause = "battery runtime shorter than cuts"
            proof = f"runtime={row['estimated_runtime_hours']:.1f} h"
        else:
            main_cause = "sales or watch opportunity"
            proof = (
                f"p99={row['p99_load_rated_w']:.2f}; "
                f"p99.9={row['p99.9_load_rated_w']:.2f}; "
                f"max={row['max_load_rated_w']:.2f}"
            )

        if row["e01_count"] > 0:
            action = "Installer visit: settings audit and re-configuration"
            sku = "SVC-CONFIG"
            price = 600
        elif pd.notna(row["soh_trend_pct_per_month"]) and row["soh_trend_pct_per_month"] < -0.10:
            action = "Battery Health Plan, 1 year (remote monitoring + 2 visits)"
            sku = "SVC-HEALTH-PLAN"
            price = 2400
        else:
            action = "Annual maintenance contract"
            sku = "SVC-AMC"
            price = 1800
        calls.append({
            "device_id": row["device_id"],
            "area": row["area"],
            "call_class": call_class,
            "main_cause": main_cause,
            "proof_numbers": proof,
            "E01_readings": int(row["e01_readings"]),
            "E01_hours": float(row["e01_hours"]),
            "p99_load_rated_w": float(row["p99_load_rated_w"]),
            "p99.9_load_rated_w": float(row["p99.9_load_rated_w"]),
            "max_load_rated_w": float(row["max_load_rated_w"]),
            "suggested_action": action,
            "suggested_sku": sku,
            "action_price_inr": price,
        })
    out = pd.DataFrame(calls)
    rank = {"CALL NOW": 0, "CALL THIS WEEK": 1, "SALES OPPORTUNITY": 2}
    out["_rank"] = out["call_class"].map(rank)
    return out.sort_values(
        ["_rank", "E01_hours", "p99.9_load_rated_w"],
        ascending=[True, False, False],
    ).drop(columns="_rank")


def sales_and_wear(cards):
    sales = cards.loc[
        cards["call_class"] == "SALES OPPORTUNITY"
    ][[
        "device_id", "area", "model", "regular_evening_drain",
        "regular_solar_saturation", "first95_soc_hour",
        "avg_daily_min_soc_pct", "deep_discharge_days",
        "e01_count", "runtime_short_vs_longest_cut",
    ]].sort_values(["area", "device_id"])

    wear = cards.loc[
        (cards["e03_count"] == 0)
        & (cards["deep_discharge_days"] > 0)
        & cards["soh_trend_pct_per_month"].notna()
    ][[
        "device_id", "area", "system_type", "battery_age_days",
        "deep_discharge_days", "avg_daily_min_soc_pct",
        "soh_trend_pct_per_month", "temp_p95_c",
        "imbalance_p95_mv", "e01_count",
    ]].sort_values(
        ["deep_discharge_days", "soh_trend_pct_per_month"],
        ascending=[False, True],
    )
    return sales, wear


def area_components(area_ranking):
    weights = {
        "cut_events_per_unit": 0.35,
        "avg_daily_min_soc": 0.20,
        "solar_hybrid_kwh_per_kwp": 0.15,
        "p99_load_rated_w_median": 0.20,
        "low_voltage_time_share": 0.10,
    }
    table = area_ranking.copy()
    rows = []
    for _, row in table.iterrows():
        raw = {
            "cut_events_per_unit": row["cut_events_per_unit"],
            "battery_stress": row["avg_daily_min_soc"],
            "solar_hybrid_kwh_per_kwp": row["solar_hybrid_kwh_per_kwp"],
            "p99_load_rated_w_median": row["p99_load_rated_w_median"],
            "low_voltage_time_share": row["low_voltage_time_share"],
        }
        component_row = {"area": row["area"], "final_score": row["investment_score"]}
        for name, weight in weights.items():
            column = name
            values = pd.to_numeric(table[column], errors="coerce").fillna(
                pd.to_numeric(table[column], errors="coerce").median()
            )
            mn, mx = values.min(), values.max()
            value = pd.to_numeric(row[column], errors="coerce")
            if mx == mn:
                normalized = 0.5
            elif name == "avg_daily_min_soc":
                normalized = (mx - value) / (mx - mn)
            else:
                normalized = (value - mn) / (mx - mn)
            component_row[name + "_normalized"] = normalized
            component_row[name + "_contribution"] = weight * normalized
        rows.append(component_row)
    return pd.DataFrame(rows)


def cut_bands(clean, devices, areas):
    rows = []
    for area in areas:
        ids = devices.loc[devices["area"] == area, "device_id"]
        runs = []
        single = 0
        for device_id in ids:
            group = clean.loc[
                (clean["device_id"] == device_id)
                & clean["in_period"].fillna(False)
                & clean["is_valid"].fillna(False)
            ].sort_values("timestamp")
            low = group.loc[pd.to_numeric(group["grid_voltage_v"], errors="coerce") < 50].copy()
            if not len(low):
                continue
            low["_new"] = (low["timestamp"].diff() > pd.Timedelta(minutes=5)).fillna(True)
            low["_run"] = low["_new"].cumsum()
            for _, run in low.groupby("_run"):
                duration = len(run) * 5
                runs.append(duration)
                if len(run) == 1:
                    single += 1
        durations = pd.Series(runs)
        rows.append({
            "area": area,
            "all_cuts": len(durations),
            "single_reading_cuts": single,
            "up_to_10_min": int(((durations >= 5) & (durations <= 10)).sum()),
            "10_to_60_min": int(((durations > 10) & (durations <= 60)).sum()),
            "over_60_min": int((durations > 60).sum()),
        })
    return pd.DataFrame(rows)


def flicker_check(clean, devices, area):
    ids = devices.loc[devices["area"] == area, "device_id"]
    no_bridge = 0
    bridge = 0
    for device_id in ids:
        group = clean.loc[
            (clean["device_id"] == device_id)
            & clean["in_period"].fillna(False)
            & clean["is_valid"].fillna(False)
        ].sort_values("timestamp")
        low = pd.to_numeric(group["grid_voltage_v"], errors="coerce") < 50
        no_bridge += int(sum(low.diff().fillna(True) & low))
        # Merge runs when a 5-minute low-voltage recovery is above 50 but below 180 V.
        voltage = pd.to_numeric(group["grid_voltage_v"], errors="coerce")
        bridge_mask = low | (voltage.between(50, 180))
        bridge += int(sum(bridge_mask.diff().fillna(True) & bridge_mask))
    return pd.DataFrame([{
        "area": area,
        "runs_without_flicker_bridge": no_bridge,
        "runs_with_50_to_180_bridge": bridge,
    }])


def north_south_mannwhitney(per_unit):
    north = {
        "Yelahanka", "Peenya Industrial Area", "Kengeri",
        "Kadugodi", "Whitefield"
    }
    south = {
        "Jayanagar", "BTM Layout", "Koramangala",
        "Electronic City Phase 1"
    }
    north_values = per_unit.loc[per_unit["area"].isin(north), "cut_events_per_unit"]
    south_values = per_unit.loc[per_unit["area"].isin(south), "cut_events_per_unit"]
    statistic, pvalue = mannwhitneyu(
        north_values, south_values, alternative="two-sided"
    )
    return pd.DataFrame([{
        "north_areas": ", ".join(sorted(north)),
        "south_areas": ", ".join(sorted(south)),
        "north_n": len(north_values),
        "south_n": len(south_values),
        "north_median_cuts": float(north_values.median()),
        "south_median_cuts": float(south_values.median()),
        "mann_whitney_u": float(statistic),
        "p_value": float(pvalue),
        "significant_p_lt_0.05": bool(pvalue < 0.05),
    }])


def sv0049_check(clean, cards, devices):
    device_id = "SV-0049"
    row = cards.loc[cards["device_id"] == device_id].iloc[0]
    peenya_units = int((devices["area"] == "Peenya Industrial Area").sum())
    group = clean_valid(clean).loc[clean["device_id"] == device_id]
    cuts = cut_bands(clean_valid(clean), devices, ["Peenya Industrial Area"])
    return pd.DataFrame([{
        "device_id": device_id,
        "area": "Peenya Industrial Area",
        "units_in_peenya": peenya_units,
        "e01_readings": int(row["e01_count"]),
        "cut_count": int(row["cut_count"]),
        "longest_cut_minutes": float(row["longest_cut_minutes"]),
        "average_daily_min_soc_pct": float(row["avg_daily_min_soc_pct"]),
        "deep_discharge_days": int(row["deep_discharge_days"]),
        "first95_soc_hour": row["first95_soc_hour"],
        "solar_lost_kwh_per_day": row["solar_lost_kwh_per_day"],
        "genuinely_fine": bool(
            row["e01_count"] == 0
            and row["cut_count"] <= 300
            and pd.notna(row["avg_daily_min_soc_pct"])
            and row["avg_daily_min_soc_pct"] >= 80
        ),
    }])
