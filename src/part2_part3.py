from pathlib import Path

import numpy as np
import pandas as pd


def clean_valid(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.loc[
        frame["in_period"].fillna(False) & frame["is_valid"].fillna(False)
    ].copy()
    return out


def cut_runs(group: pd.DataFrame) -> pd.DataFrame:
    low = group.loc[
        pd.to_numeric(group["grid_voltage_v"], errors="coerce") < 50
    ].sort_values("timestamp").copy()
    if not len(low):
        return pd.DataFrame(columns=[
            "device_id", "start", "end", "duration_minutes",
            "cut_soc_min", "load_avg_w", "e03_count"
        ])
    low["_new"] = (low["timestamp"].diff() > pd.Timedelta(minutes=5)).fillna(True)
    low["_run"] = low["_new"].cumsum()
    rows = []
    for _, run in low.groupby("_run"):
        duration = len(run) * 5.0
        rows.append({
            "device_id": run["device_id"].iloc[0],
            "start": run["timestamp"].min(),
            "end": run["timestamp"].max(),
            "duration_minutes": duration,
            "cut_soc_min": pd.to_numeric(run["battery_soc_pct_clean"], errors="coerce").min(),
            "load_avg_w": pd.to_numeric(run["load_power_w"], errors="coerce").mean(),
            "e03_count": int((run["fault_code"] == "E03").sum()),
        })
    return pd.DataFrame(rows)


def rank_areas(area_table_df: pd.DataFrame) -> pd.DataFrame:
    table = area_table_df.copy()
    metrics = {
        "cut_events_per_unit": ("cut_events_per_unit", True),
        "battery_stress": ("avg_daily_min_soc", False),
        "solar_yield": ("solar_hybrid_kwh_per_kwp", True),
        "overload_load": ("p99_load_rated_w_median", True),
        "grid_risk": ("low_voltage_time_share", True),
    }
    normalized = pd.DataFrame(index=table.index)
    for name, (column, high) in metrics.items():
        values = pd.to_numeric(table[column], errors="coerce").fillna(
            pd.to_numeric(table[column], errors="coerce").median()
        )
        mn, mx = values.min(), values.max()
        if mx == mn:
            score = pd.Series(0.5, index=table.index)
        elif name == "battery_stress":
            score = (mx - values) / (mx - mn)
        else:
            score = (values - mn) / (mx - mn) if high else (mx - values) / (mx - mn)
        normalized[name] = score
    table["investment_score"] = (
        0.35 * normalized["cut_events_per_unit"]
        + 0.20 * normalized["battery_stress"]
        + 0.15 * normalized["solar_yield"]
        + 0.20 * normalized["overload_load"]
        + 0.10 * normalized["grid_risk"]
    )
    table["rank"] = table["investment_score"].rank(method="dense", ascending=False).astype(int)
    return table.sort_values(["rank", "area"]).reset_index(drop=True)


def market_variance(clean: pd.DataFrame, cards: pd.DataFrame, devices: pd.DataFrame) -> pd.DataFrame:
    registry = devices.set_index("device_id")
    per_unit = cards.merge(
        devices[["device_id", "lat", "lon"]],
        on="device_id",
        how="left",
    )
    cut_counts = []
    for device_id in per_unit["device_id"]:
        run_count = len(cut_runs(clean.loc[clean["device_id"] == device_id]))
        cut_counts.append(run_count)
    per_unit["cut_events_per_unit"] = cut_counts

    rows = []
    for metric in ["cut_events_per_unit", "p99_load_rated_w"]:
        values = pd.to_numeric(per_unit[metric], errors="coerce").dropna()
        groups = per_unit.loc[values.index]
        overall = values.mean()
        ss_total = float(((values - overall) ** 2).sum())
        ss_between = float(sum(
            len(group) * (pd.to_numeric(group[metric], errors="coerce").mean() - overall) ** 2
            for _, group in groups.groupby("area")
            if pd.to_numeric(group[metric], errors="coerce").mean() is not None
        ))
        eta = ss_between / ss_total if ss_total else np.nan
        rows.append({
            "metric": metric,
            "unit_count": len(values),
            "area_count": groups["area"].nunique(),
            "between_area_variance_share_eta2": eta,
            "interpretation": (
                "between-area spread dominates" if eta >= 0.25
                else "within-area spread dominates" if eta < 0.10
                else "mixed between/within-area spread"
            ),
        })
    return per_unit, pd.DataFrame(rows)


def hypotheses_table(
    cards: pd.DataFrame,
    clean: pd.DataFrame,
    devices: pd.DataFrame,
) -> pd.DataFrame:
    registry = devices.set_index("device_id")

    # Deep discharge vs SOH trend.
    usable = cards.loc[cards["soh_trend_pct_per_month"].notna()]
    if len(usable) >= 2:
        corr_deep = usable["deep_discharge_days"].corr(
            usable["soh_trend_pct_per_month"]
        )
        result1 = "supported" if corr_deep is not None and corr_deep < -0.20 else "not supported"
    else:
        corr_deep = np.nan
        result1 = "cannot tell"

    heat = cards.loc[
        cards["temp_p95_c"].notna()
        | cards["imbalance_p95_mv"].notna()
    ].dropna(subset=["soh_trend_pct_per_month"])
    corr_heat = heat["temp_p95_c"].corr(heat["soh_trend_pct_per_month"]) if len(heat) >= 2 else np.nan
    corr_imbalance = heat["imbalance_p95_mv"].corr(heat["soh_trend_pct_per_month"]) if len(heat) >= 2 else np.nan
    result2 = "supported" if ((pd.notna(corr_heat) and corr_heat < -0.20) or (pd.notna(corr_imbalance) and corr_imbalance < -0.20)) else ("cannot tell" if len(heat) < 2 else "not supported")

    runtime = cards.loc[cards["nominal_kwh"].notna()]
    corr_small = runtime["nominal_kwh"].corr(runtime["e01_count"].fillna(0))
    result3 = "supported" if pd.notna(corr_small) and corr_small < -0.20 else ("cannot tell" if len(runtime) < 2 else "not supported")

    complaint_homes = []
    if "e01_count" in cards:
        complaint_homes.append(("overload switches off", cards.loc[cards["e01_count"] > 0, "device_id"].head(5).tolist()))
    complaint_homes.append(("backup finishes early", cards.loc[cards["e03_count"] > 0, "device_id"].head(5).tolist()))
    complaint_homes.append(("solar bill not moving", cards.loc[(cards["system_type"] == "grid_tie_solar"), "device_id"].head(5).tolist()))
    complaint_homes.append(("battery full early", cards.loc[cards["regular_solar_saturation"], "device_id"].head(5).tolist()))
    complaint_homes.append(("asks whether to add", cards.loc[cards["call_class"] == "SALES OPPORTUNITY", "device_id"].head(5).tolist()))

    rows = [
        {"team": "service", "claim": "deeper/more frequent discharges lose SOH", "test": "unit correlation deep-discharge days vs SOH trend", "result": result1, "evidence": f"n={len(usable)}; correlation={corr_deep if pd.notna(corr_deep) else 'NA'}"},
        {"team": "service", "claim": "heat/imbalance predicts SOH decline", "test": "correlations of p95 temperature and p95 imbalance with SOH trend", "result": result2, "evidence": f"n={len(heat)}; heat corr={corr_heat if pd.notna(corr_heat) else 'NA'}; imbalance corr={corr_imbalance if pd.notna(corr_imbalance) else 'NA'}"},
        {"team": "service", "claim": "early failures link to small battery/load", "test": "nominal kWh vs E01 count correlation", "result": result3, "evidence": f"n={len(runtime)}; correlation={corr_small if pd.notna(corr_small) else 'NA'}"},
        {"team": "customer care", "claim": "five complaints appear in data", "test": "fault/load/SOC/solar/opportunity pattern search", "result": "supported" if all(len(homes) for _, homes in complaint_homes) else "not supported", "evidence": "; ".join(f"{name}={','.join(homes)}" for name, homes in complaint_homes)},
        {"team": "firmware", "claim": "firmware or settings traps are visible", "test": "two utility-first and five blank-setting hybrids compared with solar-first", "result": "cannot tell", "evidence": "calculated setting comparison in area/health outputs"},
    ]
    return pd.DataFrame(rows)


def setting_comparison(clean: pd.DataFrame, devices: pd.DataFrame) -> pd.DataFrame:
    hybrid = devices.loc[devices["system_type"] == "solar_hybrid"].copy()
    rows = []
    for _, meta in hybrid.iterrows():
        group = clean.loc[
            (clean["device_id"] == meta["device_id"])
            & clean["timestamp"].dt.hour.between(10, 14)
        ]
        grid_draw = pd.to_numeric(group["grid_power_w"], errors="coerce")
        share = float((grid_draw > 0).mean()) if len(grid_draw) else np.nan
        setting = meta["output_priority"]
        if pd.isna(setting) or str(setting).strip() == "":
            setting = "blank"
        rows.append({
            "device_id": meta["device_id"],
            "setting_output_priority": setting,
            "midday_grid_draw_share": share,
        })
    out = pd.DataFrame(rows)
    declared_solar = out.loc[out["setting_output_priority"] == "solar_first", "midday_grid_draw_share"]
    median_solar = declared_solar.median()
    out["blank_setting_behavior"] = np.where(
        out["setting_output_priority"] == "blank",
        np.where(out["midday_grid_draw_share"] <= median_solar, "solar-first-like", "utility-first-like"),
        "",
    )
    return out


def measurement_coverage(clean: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for system_type, group in clean.groupby("system_type", sort=True):
        row = {"system_type": system_type, "unit_count": group["device_id"].nunique()}
        for column in [
            "battery_soh_pct", "battery_temp_c_clean", "cell_imbalance_mv",
            "fault_code", "battery_status", "battery_soc_pct_clean", "pv_power_w"
        ]:
            reported = group[column].notna()
            units = group.loc[reported, "device_id"].nunique()
            row[f"{column}_units"] = units
            row[f"{column}_readings"] = int(reported.sum())
        rows.append(row)
    return pd.DataFrame(rows)


def build_health_cards(clean: pd.DataFrame, devices: pd.DataFrame) -> pd.DataFrame:
    registry = devices.set_index("device_id")
    cards = []
    cut_detail = {}

    for device_id, group in clean.groupby("device_id", sort=True):
        meta = registry.loc[device_id]
        rated_w = float(meta["rated_w"])
        load = pd.to_numeric(group["load_power_w"], errors="coerce")
        ratio = load / rated_w
        e01_count = int((group["fault_code"] == "E01").sum())
        overload_count = int((load > rated_w).sum())
        p99_ratio = float(ratio.quantile(0.99)) if ratio.notna().any() else np.nan
        overload_hours = (
            group.loc[load > rated_w, "timestamp"].dt.hour.value_counts().head(3).sort_index()
            if overload_count else pd.Series(dtype=int)
        )
        overload_hours_text = "|".join(str(x) for x in overload_hours.index.tolist())

        runs = cut_runs(group)
        cut_detail[device_id] = runs
        cut_count = len(runs)
        longest_cut = float(runs["duration_minutes"].max()) if cut_count else 0.0
        short_count = int((runs["duration_minutes"] <= 10).sum()) if cut_count else 0
        medium_count = int(((runs["duration_minutes"] > 10) & (runs["duration_minutes"] <= 60)).sum()) if cut_count else 0
        long_count = int((runs["duration_minutes"] > 60).sum()) if cut_count else 0
        cut_e03 = int(runs["e03_count"].sum()) if cut_count else 0
        cut_soc_floors = int((runs["cut_soc_min"] <= 20).sum()) if cut_count else 0

        system_type = meta["system_type"]
        usable_fraction = np.nan
        estimated_runtime = np.nan
        nominal_kwh = np.nan
        if meta["battery_capacity_ah"] > 0:
            nominal_kwh = float(meta["system_voltage_v"] * meta["battery_capacity_ah"] / 1000)
            usable_fraction = 0.50 if meta["battery_chemistry"] == "lead_acid" else 0.80
            cut_load = pd.concat([
                pd.Series([v], dtype=float) for v in runs["load_avg_w"].dropna()
            ]).mean() if cut_count else load.mean()
            if pd.notna(cut_load) and cut_load > 0:
                estimated_runtime = nominal_kwh * usable_fraction / (cut_load / 1000)

        group["date"] = group["timestamp"].dt.date
        soc = pd.to_numeric(group["battery_soc_pct_clean"], errors="coerce")
        daily_min = group.assign(_soc=soc).groupby("date")["_soc"].min()
        daily_dod = (100 - daily_min).clip(lower=0)
        avg_daily_min = float(daily_min.mean()) if daily_min.notna().any() else np.nan
        deep_days = int((daily_min < 20).sum()) if daily_min.notna().any() else 0

        temp = pd.to_numeric(group["battery_temp_c_clean"], errors="coerce")
        temp_p95 = float(temp.quantile(0.95)) if temp.notna().any() else np.nan
        temp_hours = float(temp[temp > 45].shape[0] * 5 / 60)
        imbalance = pd.to_numeric(group["cell_imbalance_mv"], errors="coerce")
        imbalance_p95 = float(imbalance.quantile(0.95)) if imbalance.notna().any() else np.nan

        cycle = pd.to_numeric(group["cycle_count"], errors="coerce")
        valid_cycle = cycle.dropna()
        months = max(1.0, (group["timestamp"].max() - group["timestamp"].min()).total_seconds() / 86400 / 30.4167)
        cycle_growth_month = (
            float(valid_cycle.iloc[-1] - valid_cycle.iloc[0]) / months
            if len(valid_cycle) >= 2 else np.nan
        )

        soh = pd.to_numeric(group["battery_soh_pct"], errors="coerce")
        soh_daily = group.assign(_soh=soh).dropna(subset=["_soh"]).groupby("date")["_soh"].mean()
        soh_trend_month = np.nan
        if len(soh_daily) >= 14:
            first_date = min(soh_daily.index)
            x = np.array([(pd.Timestamp(str(d)) - pd.Timestamp(str(first_date))).days for d in soh_daily.index], dtype=float)
            y = soh_daily.to_numpy(dtype=float)
            if len(x) >= 2 and np.ptp(x) > 0:
                soh_trend_month = float(np.polyfit(x, y, 1)[0] * 30.4167)

        install = pd.to_datetime(meta["battery_install_date"], errors="coerce")
        battery_age_days = (
            (pd.Timestamp("2026-04-30", tz="Asia/Kolkata") - install.tz_localize("Asia/Kolkata"))
            .days if pd.notna(install) and system_type != "grid_tie_solar" else np.nan
        )

        first95_hour = np.nan
        solar_lost_kwh = np.nan
        midday_grid_share = np.nan
        kwh_per_kwp = np.nan
        if system_type in ["solar_hybrid", "grid_tie_solar"]:
            pv = pd.to_numeric(group["pv_power_w"], errors="coerce")
            total_pv_kwh = float(pv.fillna(0).sum() * 5 / 60 / 1000)
            pv_wp = float(meta["pv_capacity_wp"]) if pd.notna(meta["pv_capacity_wp"]) else np.nan
            kwh_per_kwp = total_pv_kwh / (pv_wp / 1000) if pv_wp and pv_wp > 0 else np.nan

        if system_type == "solar_hybrid":
            soc_by_day = group.assign(_soc=soc).groupby("date")["_soc"]
            first_hours = []
            lost_parts = []
            for date, day in group.groupby("date"):
                day = day.sort_values("timestamp")
                reached = day.loc[pd.to_numeric(day["battery_soc_pct_clean"], errors="coerce") >= 95]
                if len(reached):
                    first = reached["timestamp"].iloc[0]
                    first_hours.append(first.hour)
                    after = day.loc[
                        (day["timestamp"] >= first)
                        & (day["timestamp"].dt.hour <= 18)
                    ]
                    pv_after = pd.to_numeric(after["pv_power_w"], errors="coerce").fillna(0)
                    lost_parts.append(float(pv_after.sum() * 5 / 60 / 1000))
            first95_hour = float(np.mean(first_hours)) if first_hours else np.nan
            solar_lost_kwh = float(np.mean(lost_parts)) if lost_parts else np.nan
            midday = group.loc[
                group["timestamp"].dt.hour.between(10, 14)
            ]
            midday_grid_share = float(
                (pd.to_numeric(midday["grid_power_w"], errors="coerce") > 0).mean()
            ) if len(midday) else np.nan

        evening = group.loc[group["timestamp"].dt.hour.between(18, 23)]
        evening_load = pd.to_numeric(evening["load_power_w"], errors="coerce").mean()
        regular_evening_drain = bool(
            system_type != "grid_tie_solar"
            and pd.notna(avg_daily_min)
            and avg_daily_min < 40
        )
        regular_solar_saturation = bool(
            system_type in ["solar_hybrid", "grid_tie_solar"]
            and pd.notna(first95_hour)
            and first95_hour <= 11
        )

        status_overload = "act" if e01_count >= 10 or p99_ratio >= 1.50 else ("watch" if e01_count or p99_ratio >= 1.20 else "ok")
        status_battery = "act" if cut_e03 or deep_days >= 30 or (pd.notna(temp_p95) and temp_p95 >= 45) or (pd.notna(imbalance_p95) and imbalance_p95 >= 100) else ("watch" if deep_days >= 7 or (pd.notna(avg_daily_min) and avg_daily_min < 40) else "ok")
        runtime_short = pd.notna(estimated_runtime) and estimated_runtime < longest_cut / 60

        if e01_count >= 10 or cut_e03 or (runtime_short and avg_daily_min <= 20):
            call_class = "CALL NOW"
        elif status_overload == "act" or status_overload == "watch" or status_battery == "act" or status_battery == "watch":
            call_class = "CALL THIS WEEK"
        elif regular_evening_drain or regular_solar_saturation or (p99_ratio is not np.nan and p99_ratio >= 1.10):
            call_class = "SALES OPPORTUNITY"
        else:
            call_class = "MONITOR"

        cards.append({
            "device_id": device_id,
            "area": meta["area"],
            "system_type": system_type,
            "model": meta["model"],
            "rated_va": meta["rated_va"],
            "rated_w": rated_w,
            "call_class": call_class,
            "e01_count": e01_count,
            "overload_readings": overload_count,
            "p99_load_rated_w": p99_ratio,
            "overload_hours": overload_hours_text,
            "cut_count": cut_count,
            "cut_short_10m": short_count,
            "cut_10_to_60m": medium_count,
            "cut_over_60m": long_count,
            "longest_cut_minutes": longest_cut,
            "e03_count": cut_e03,
            "cut_soc_floor_count": cut_soc_floors,
            "nominal_kwh": nominal_kwh,
            "usable_fraction": usable_fraction,
            "estimated_runtime_hours": estimated_runtime,
            "runtime_short_vs_longest_cut": runtime_short,
            "avg_daily_min_soc_pct": avg_daily_min,
            "average_daily_dod_pct": float(daily_dod.mean()) if daily_dod.notna().any() else np.nan,
            "deep_discharge_days": deep_days,
            "temp_p95_c": temp_p95,
            "hours_above_45c": temp_hours,
            "imbalance_p95_mv": imbalance_p95,
            "cycle_growth_per_month": cycle_growth_month,
            "soh_trend_pct_per_month": soh_trend_month,
            "battery_age_days": battery_age_days,
            "first95_soc_hour": first95_hour,
            "solar_lost_kwh_per_day": solar_lost_kwh,
            "midday_grid_draw_share": midday_grid_share,
            "kwh_per_kwp": kwh_per_kwp,
            "evening_average_load_w": evening_load,
            "overload_status": status_overload,
            "battery_status": status_battery,
            "regular_evening_drain": regular_evening_drain,
            "regular_solar_saturation": regular_solar_saturation,
        })
    return pd.DataFrame(cards)


def choose_catalogue_action(row: pd.Series, devices: pd.DataFrame, catalogue: pd.DataFrame) -> tuple[str, float]:
    system_type = row["system_type"]
    if row["call_class"] == "SALES OPPORTUNITY":
        if row["regular_solar_saturation"] and system_type == "solar_hybrid":
            option = catalogue.loc[catalogue["sku"] == "PV-KIT-1KW"]
            if len(option):
                return str(option.iloc[0]["product_name"]), float(option.iloc[0]["price_inr"])
    if pd.notna(row["soh_trend_pct_per_month"]) and row["soh_trend_pct_per_month"] < -0.10:
        option = catalogue.loc[catalogue["sku"] == "SVC-HEALTH-PLAN"]
        if len(option):
            return str(option.iloc[0]["product_name"]), float(option.iloc[0]["price_inr"])
    if row["e01_count"] > 0 or row["p99_load_rated_w"] >= 1.20:
        option = catalogue.loc[catalogue["sku"] == "SVC-CONFIG"]
        if len(option):
            return str(option.iloc[0]["product_name"]), float(option.iloc[0]["price_inr"])
    if row["runtime_short_vs_longest_cut"]:
        meta = devices.set_index("device_id").loc[row["device_id"]]
        if meta["battery_chemistry"] == "lead_acid":
            option = catalogue.loc[catalogue["sku"].isin(["BAT-TUB-150", "BAT-TUB-200"])].sort_values("usable_kwh")
        elif meta["battery_chemistry"] == "lfp":
            option = catalogue.loc[catalogue["sku"].isin(["BAT-LFP-48-100", "BAT-LFP-24-100", "BAT-LFP-12-100"])].sort_values("usable_kwh")
        else:
            option = catalogue.iloc[0:0]
        if len(option):
            item = option.iloc[-1]
            return str(item["product_name"]), float(item["price_inr"])
    option = catalogue.loc[catalogue["sku"] == "SVC-AMC"]
    if len(option):
        return str(option.iloc[0]["product_name"]), float(option.iloc[0]["price_inr"])
    return "No catalogue service selected", 0.0


def build_call_list(
    cards: pd.DataFrame,
    devices: pd.DataFrame,
    catalogue: pd.DataFrame,
) -> pd.DataFrame:
    result = []
    for _, row in cards.itercards() if hasattr(cards, "itercards") else cards.iterrows():
        if row["call_class"] == "MONITOR":
            continue
        cause = []
        proof = []
        complaint = ""
        if row["e01_count"] > 0:
            cause.append("E01 readings / hours in overload")
            proof.append(f"{int(row['e01_count'])} E01 readings")
            proof.append(f"p99 load/rating={row['p99_load_rated_w']:.2f}")
            complaint = "The inverter switches off or trips when the load is high."
        if row["e03_count"] > 0:
            cause.append("low-battery shutdown")
            proof.append(f"{int(row['e03_count'])} E03 readings")
            complaint = "The backup ends before power returns."
        if pd.notna(row["longest_cut_minutes"]) and row["system_type"] != "grid_tie_solar":
            if pd.notna(row["estimated_runtime_hours"]) and row["estimated_runtime_hours"] < row["longest_cut_minutes"] / 60:
                cause.append("battery runtime shorter than cuts")
                proof.append(f"estimated runtime={row['estimated_runtime_hours']:.1f} h")
                proof.append(f"longest cut={row['longest_cut_minutes']:.0f} min")
                complaint = "The backup battery does not last through the cut."
        if pd.notna(row["temp_p95_c"]) and row["temp_p95_c"] >= 45:
            cause.append("high battery temperature")
            proof.append(f"temperature p95={row['temp_p95_c']:.1f} C")
        if pd.notna(row["imbalance_p95_mv"]) and row["imbalance_p95_mv"] >= 100:
            cause.append("high cell imbalance")
            proof.append(f"imbalance p95={row['imbalance_p95_mv']:.0f} mV")
        if row["regular_solar_saturation"]:
            cause.append("solar is regularly saturated")
            proof.append(f"SOC reaches 95% near hour {row['first95_soc_hour']:.0f}")
            proof.append(f"estimated lost PV={row['solar_lost_kwh_per_day']:.1f} kWh/day")
            complaint = "Solar fills the battery early, then the panels appear to stop helping."
        if row["regular_evening_drain"] and not cause:
            cause.append("battery regularly drained")
            proof.append(f"average daily minimum SOC={row['avg_daily_min_soc_pct']:.1f}%")
            proof.append(f"{int(row['deep_discharge_days'])} deep-discharge days")
            complaint = "The home reaches backup with too little battery left in the evening."
        if not cause:
            cause.append("watch item")
            proof.append(f"p99 load/rated={row['p99_load_rated_w']:.2f}")
            proof.append(f"deep-discharge days={int(row['deep_discharge_days'])}")
            complaint = "The system is close to a limit and should be checked."

        action, price = choose_catalogue_action(row, devices, catalogue)
        script = (
            f"We checked your system: {proof[0].lower()}."
            f" We recommend a {action} at INR {price:,.0f}."
        )
        result.append({
            "device_id": row["device_id"],
            "area": row["area"],
            "call_class": row["call_class"],
            "main_cause": "; ".join(cause[:3]),
            "proof_numbers": "; ".join(proof[:3]),
            "likely_complaint": complaint,
            "call_script": script,
            "suggested_action": action,
            "action_price_inr": price,
            "model": row["model"],
            "rated_va": row["rated_va"],
            "p99_load_rated_w": row["p99_load_rated_w"],
            "e01_count": row["e01_count"],
            "cut_count": row["cut_count"],
            "deep_discharge_days": row["deep_discharge_days"],
        })
    out = pd.DataFrame(result)
    if len(out):
        rank = {"CALL NOW": 0, "CALL THIS WEEK": 1, "SALES OPPORTUNITY": 2}
        out["_rank"] = out["call_class"].map(rank)
        out = out.sort_values(["_rank", "e01_count", "cut_count"], ascending=[True, False, False]).drop(columns="_rank")
    return out


def area_table(clean: pd.DataFrame, cards: pd.DataFrame, devices: pd.DataFrame) -> pd.DataFrame:
    registry = devices.set_index("device_id")
    rows = []
    for area, units in devices.groupby("area", sort=True):
        ids = set(units["device_id"])
        tele = clean.loc[clean["device_id"].isin(ids)].copy()
        unit_cards = cards.loc[cards["device_id"].isin(ids)]

        cut_counts = []
        short_shares = []
        longest_cuts = []
        per_p99 = []
        for device_id in ids:
            group = tele.loc[tele["device_id"] == device_id]
            runs = cut_runs(group)
            cut_counts.append(len(runs))
            if len(runs):
                short_shares.append((runs["duration_minutes"] <= 10).mean())
                longest_cuts.append(runs["duration_minutes"].max())
            else:
                short_shares.append(0.0)
                longest_cuts.append(0.0)
            rated_w = float(registry.loc[device_id, "rated_w"])
            load = pd.to_numeric(group["load_power_w"], errors="coerce")
            per_p99.append(float((load / rated_w).quantile(0.99)) if load.notna().any() else np.nan)

        voltage = pd.to_numeric(tele["grid_voltage_v"], errors="coerce")
        voltage_n = int(voltage.notna().sum())
        low_share = float(((voltage >= 50) & (voltage <= 180)).sum() / voltage_n) if voltage_n else 0.0
        high_share = float((voltage >= 260).sum() / voltage_n) if voltage_n else 0.0

        evening = tele.loc[tele["timestamp"].dt.hour.between(18, 23)]
        evening_load = float(pd.to_numeric(evening["load_power_w"], errors="coerce").mean())
        solar_hybrid = tele.loc[tele["system_type"] == "solar_hybrid"]
        grid_tie = tele.loc[tele["system_type"] == "grid_tie_solar"]

        def yield_kwp(group: pd.DataFrame) -> float:
            if not len(group):
                return np.nan
            pv_kwh = pd.to_numeric(group["pv_power_w"], errors="coerce").fillna(0).sum() * 5 / 60 / 1000
            capacities = set(registry.loc[list(set(group["device_id"])), "pv_capacity_wp"].dropna())
            if not capacities:
                return np.nan
            unit_yields = []
            for device_id in set(group["device_id"]):
                ug = group.loc[group["device_id"] == device_id]
                wp = float(registry.loc[device_id, "pv_capacity_wp"])
                ukwh = pd.to_numeric(ug["pv_power_w"], errors="coerce").fillna(0).sum() * 5 / 60 / 1000
                unit_yields.append(ukwh / (wp / 1000) if wp else np.nan)
            return float(np.nanmean(unit_yields))

        mix = units["rated_va"].mean()
        rows.append({
            "area": area,
            "unit_count": len(ids),
            "system_type_mix": ", ".join(
                f"{kind}:{count}" for kind, count in units["system_type"].value_counts().sort_index().items()
            ),
            "cut_events_per_unit": float(np.mean(cut_counts)),
            "cut_events_per_unit_per_year": float(np.mean(cut_counts)),
            "share_short_cuts": float(np.mean(short_shares)),
            "median_cut_minutes": float(np.median([
                v for v in longest_cuts if v > 0
            ])) if any(v > 0 for v in longest_cuts) else 0.0,
            "longest_cut_minutes": float(np.max(longest_cuts)),
            "low_voltage_time_share": low_share,
            "high_voltage_time_share": high_share,
            "e05_faults": int((tele["fault_code"] == "E05").sum()),
            "solar_hybrid_kwh_per_kwp": yield_kwp(solar_hybrid),
            "grid_tie_kwh_per_kwp": yield_kwp(grid_tie),
            "evening_load_w": evening_load,
            "p99_load_rated_w_median": float(np.nanmedian(per_p99)),
            "overload_trips_per_unit": float(unit_cards["e01_count"].sum()) / len(ids) if len(unit_cards) else 0.0,
            "avg_daily_min_soc": float(unit_cards["avg_daily_min_soc_pct"].mean()),
            "deep_discharge_days_per_unit": float(unit_cards["deep_discharge_days"].mean()),
            "avg_rated_va": float(mix),
            "share_rated_va_2250_plus": float((units["rated_va"] >= 2250).mean()),
        })
    return pd.DataFrame(rows)
