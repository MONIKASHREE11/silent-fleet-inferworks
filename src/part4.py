from pathlib import Path
import re
from typing import Dict, Iterable, List

import pandas as pd
import numpy as np


MONTHLY_YIELD_KWH_PER_KWP = 124.16346770833333
PEENYA_MEDIAN_CUT_MINUTES = 30
PEENYA_P95_CUT_MINUTES = 100
PEENYA_P75_CUT_MINUTES = 50
PEENYA_LONGEST_CUT_MINUTES = 305
DEFAULT_TARIFF = 6.7
LEAD_ACID_USABLE_FRACTION = 0.50
LFP_USABLE_FRACTION = 0.80
E01_LOW_TOLERANCE = 1.06
E01_HIGH_TOLERANCE = 1.19


DEFAULT_LOAD_WATTS = {
    "Fan": 75,
    "LED lights": 120,
    "Fridge": 150,
    "WiFi": 15,
    "TV": 100,
    "Laptop": 65,
    "Pump": 750,
    "AC": 1500,
}
DEFAULT_MUST_RUN_LOADS = frozenset({"Fan", "LED lights", "Fridge", "WiFi"})


def catalogue_lookup(catalogue: pd.DataFrame, sku: str) -> pd.Series:
    rows = catalogue.loc[catalogue["sku"] == sku]
    if len(rows) == 0:
        raise ValueError(f"SKU missing from catalogue: {sku}")
    return rows.iloc[0]


def subsidy_for_kwp(kwp: float) -> int:
    if kwp >= 3:
        return 78000
    if kwp >= 2:
        return 60000
    if kwp >= 1:
        return 30000
    return 0


def peenya_roster(devices: pd.DataFrame, health: pd.DataFrame) -> pd.DataFrame:
    return devices.loc[
        devices["area"] == "Peenya Industrial Area"
    ][[
        "device_id", "system_type", "rated_va", "rated_w",
        "battery_chemistry", "battery_capacity_ah", "pv_capacity_wp",
        "area_type", "model",
    ]].merge(
        health[[
            "device_id", "call_class", "p99_load_rated_w",
            "e01_count", "cut_count", "avg_daily_min_soc_pct",
            "deep_discharge_days", "first95_soc_hour",
            "regular_solar_saturation", "soh_trend_pct_per_month",
        ]],
        on="device_id",
        how="left",
    )


def estimate_monthly_units(
    monthly_bill: float,
    units_used: float | None,
    tariff: float,
) -> float:
    if units_used is not None and units_used > 0:
        return float(units_used)
    if tariff > 0:
        return float(max(0.0, monthly_bill / tariff))
    return 0.0


def compatible_batteries(
    catalogue: pd.DataFrame,
    system_voltage_v: float,
    battery_chemistry: str | None = None,
) -> pd.DataFrame:
    batteries = catalogue.loc[
        (catalogue["category"] == "battery")
        & catalogue["usable_kwh"].notna()
    ].copy()
    if battery_chemistry is None:
        return batteries.loc[
            pd.to_numeric(batteries["system_voltage_v"], errors="coerce")
            == system_voltage_v
        ].copy()
    if str(battery_chemistry).lower() == "lfp":
        batteries = batteries.loc[
            batteries["product_name"].str.contains("LithiumCore", case=False, na=False)
        ]
    else:
        batteries = batteries.loc[
            batteries["product_name"].str.contains("TallTubular", case=False, na=False)
        ]
    return batteries.loc[
        pd.to_numeric(batteries["system_voltage_v"], errors="coerce")
        == system_voltage_v
    ].copy()


def existing_battery_product(
    device_row: pd.Series,
    catalogue: pd.DataFrame,
) -> pd.Series:
    batteries = compatible_batteries(
        catalogue,
        float(device_row["system_voltage_v"]),
        str(device_row["battery_chemistry"]),
    )
    capacities_ah = batteries["product_name"].str.extract(
        r"(\d+)\s*Ah", flags=re.IGNORECASE
    )[0]
    matches = batteries.loc[
        pd.to_numeric(capacities_ah, errors="coerce")
        == float(device_row["battery_capacity_ah"])
    ]
    if matches.empty:
        raise ValueError(
            "No catalogue battery matches the installed chemistry, voltage and Ah "
            f"for {device_row.get('device_id', 'selected unit')}."
        )
    return matches.iloc[0]


def choose_inverter_option(
    system_type: str,
    required_w: float,
    catalogue: pd.DataFrame,
) -> pd.Series | None:
    if system_type == "home_ups":
        options = catalogue.loc[catalogue["category"] == "home_ups"]
    else:
        options = catalogue.loc[catalogue["category"] == "solar_hybrid"]
    options = options.assign(_rated_w=pd.to_numeric(options["rated_w"], errors="coerce"))
    eligible = options.loc[options["_rated_w"] >= required_w].sort_values("_rated_w")
    return eligible.iloc[0] if len(eligible) else None


def part4_options(
    device_row: pd.Series,
    health_row: pd.Series | None,
    monthly_bill: float,
    units_used: float | None,
    budget: float,
    roof_kwp: float,
    must_run_watts: float,
    measured_load_w: float,
    cut_minutes: float,
    gruha_jyothi: bool,
    tariff: float,
    catalogue: pd.DataFrame,
    longest_cut_minutes: float | None = None,
    median_cut_minutes: float | None = None,
    bad_day_cut_minutes: float | None = None,
) -> pd.DataFrame:
    monthly_units = estimate_monthly_units(monthly_bill, units_used, tariff)
    median_cut_minutes = (
        float(median_cut_minutes)
        if median_cut_minutes is not None
        else float(cut_minutes)
    )
    longest_cut_minutes = (
        float(longest_cut_minutes)
        if longest_cut_minutes is not None
        else float(cut_minutes)
    )
    bad_day_cut_minutes = (
        float(bad_day_cut_minutes)
        if bad_day_cut_minutes is not None
        else float(longest_cut_minutes)
    )

    e01_readings = (
        float(pd.to_numeric(pd.Series([health_row.get("e01_count", 0)]), errors="coerce").fillna(0).iloc[0])
        if health_row is not None
        else 0.0
    )
    e03_readings = (
        float(pd.to_numeric(pd.Series([health_row.get("e03_count", 0)]), errors="coerce").fillna(0).iloc[0])
        if health_row is not None
        else 0.0
    )
    first95_hour = (
        pd.to_numeric(pd.Series([health_row.get("first95_soc_hour", np.nan)]), errors="coerce").iloc[0]
        if health_row is not None
        else np.nan
    )
    battery_full_early = (
        health_row is not None
        and (
            bool(health_row.get("regular_solar_saturation", False))
            or (pd.notna(first95_hour) and float(first95_hour) <= 11.0)
        )
    )
    options = []
    options.append({
        "option": "Buy nothing new",
        "cost_inr": 0,
        "subsidy_inr": 0,
        "cost_after_subsidy_inr": 0,
        "monthly_saving_inr": 0,
        "payback_months": 0,
        "e01_readings": e01_readings,
        "e03_readings": e03_readings,
        "fault_data_available": health_row is not None,
        "has_faults": e01_readings > 0 or e03_readings > 0,
        "what_it_solves": "No new purchase; preserve proven equipment.",
        "what_it_does_not_solve": "Overload, ageing battery or backup deficit remains.",
        "budget_gap_inr": max(0.0, 0 - budget),
    })

    if e01_readings > 100:
        item = catalogue_lookup(catalogue, "SVC-CONFIG")
        cost = float(item["price_inr"])
        options.append({
            "option": "Settings and load visit (SVC-CONFIG)",
            "cost_inr": cost,
            "subsidy_inr": 0,
            "cost_after_subsidy_inr": cost,
            "monthly_saving_inr": 0,
            "saving_formula": "INR 0/month; this diagnostic visit does not itself reduce the bill.",
            "payback_months": "fixes cause first",
            "what_it_solves": (
                "Checks installation settings and load behavior first, addressing "
                "the cause of substantial E01 overload evidence before hardware."
            ),
            "what_it_does_not_solve": "Does not itself increase inverter rating or battery capacity.",
            "budget_gap_inr": max(0.0, cost - budget),
        })

    required_kwh = must_run_watts * (median_cut_minutes / 60) / 1000
    if device_row["battery_chemistry"] != "none":
        system_voltage = float(device_row["system_voltage_v"])
        installed_battery = existing_battery_product(device_row, catalogue)
        current_usable_kwh = float(installed_battery["usable_kwh"])
        compatible = compatible_batteries(catalogue, system_voltage)
        installed_capacity_ah = float(device_row["battery_capacity_ah"])
        installed_chemistry = str(device_row["battery_chemistry"]).lower()
        battery_status = (
            str(health_row.get("battery_status", "")).lower()
            if health_row is not None
            else ""
        )
        battery_is_bottleneck = battery_status in {"watch", "act"} or (
            health_row is not None
            and bool(health_row.get("regular_solar_saturation", False))
        )
        hide_add_on = current_usable_kwh >= 4.86 and not battery_is_bottleneck

        battery_choices = []
        installed_is_lfp = "lithiumcore" in str(installed_battery["product_name"]).lower()
        installed_type = "lfp" if installed_is_lfp else "lead_acid"
        for chemistry, group in compatible.groupby(
            compatible["product_name"].str.contains("LithiumCore", case=False, na=False)
        ):
            chemistry_name = "lfp" if chemistry else "lead_acid"
            candidates = group.copy()
            replacements = candidates.loc[
                pd.to_numeric(candidates["usable_kwh"], errors="coerce")
                > current_usable_kwh
            ].sort_values(["usable_kwh", "price_inr"])
            if not replacements.empty:
                battery = replacements.iloc[0]
                battery_choices.append(
                    (
                        f"{chemistry_name.upper()} replacement: {battery['sku']}",
                        "replace",
                        battery,
                        float(battery["usable_kwh"]) - current_usable_kwh,
                        float(battery["usable_kwh"]),
                    )
                )

        matching_pack = compatible_batteries(
            catalogue,
            system_voltage,
            installed_chemistry,
        )
        matching_ah = pd.to_numeric(
            matching_pack["product_name"].str.extract(
                r"(\d+)\s*Ah", flags=re.IGNORECASE
            )[0],
            errors="coerce",
        )
        add_pack = matching_pack.loc[matching_ah == installed_capacity_ah]
        if not add_pack.empty and not hide_add_on:
            battery = add_pack.iloc[0]
            added_kwh = float(battery["usable_kwh"])
            battery_choices.append(
                (
                    f"{installed_type.upper()} add alongside: {battery['sku']}",
                    "add alongside",
                    battery,
                    added_kwh,
                    current_usable_kwh + added_kwh,
                )
            )

        lost_kwh_day = (
            float(health_row["solar_lost_kwh_per_day"])
            if health_row is not None
            and "solar_lost_kwh_per_day" in health_row
            and pd.notna(health_row["solar_lost_kwh_per_day"])
            else 0.0
        )
        for label, action, battery, added_kwh, total_usable_kwh in battery_choices:
            if added_kwh <= 0:
                continue
            cost = float(battery["price_inr"])
            must_run_kw = must_run_watts / 1000
            runtime_hours = (
                total_usable_kwh / must_run_kw if must_run_kw > 0 else 0.0
            )
            recoverable_monthly_kwh = min(
                lost_kwh_day * 30,
                added_kwh * 30,
            )
            monthly_saving = recoverable_monthly_kwh * tariff
            payback = cost / monthly_saving if monthly_saving > 0 else "does not pay back"
            saving_formula = (
                f"min({lost_kwh_day:.2f} kWh/day lost solar x 30"
                f", {added_kwh:.2f} kWh added usable x 30)"
                f" = {recoverable_monthly_kwh:.2f} kWh/month x "
                f"INR {tariff:.2f}/kWh = INR {monthly_saving:.0f}/month"
            )
            runtime_text = (
                f"{runtime_hours:.1f} h total runtime for {must_run_watts:.0f} W "
                f"must-run load; median cut {median_cut_minutes:.0f} min"
                f", bad day (95th percentile) cut {bad_day_cut_minutes:.0f} min"
            )
            options.append({
                "option": label,
                "battery_sku": battery["sku"],
                "battery_action": action,
                "cost_inr": cost,
                "subsidy_inr": 0,
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": monthly_saving,
                "payback_months": payback,
                "lost_solar_kwh_per_month": lost_kwh_day * 30,
                "recoverable_lost_solar_kwh_per_month": recoverable_monthly_kwh,
                "existing_usable_kwh": current_usable_kwh,
                "added_usable_kwh": added_kwh,
                "extra_usable_kwh": added_kwh,
                "option_total_usable_kwh": total_usable_kwh,
                "battery_runtime_hours": runtime_hours,
                "backup_vs_area_cut": runtime_text,
                "saving_formula": saving_formula,
                "what_it_solves": (
                    f"Provides {total_usable_kwh:.2f} kWh total usable battery "
                    f"capacity for about {required_kwh:.2f} kWh needed through the "
                    f"{median_cut_minutes:.0f}-minute median cut. {runtime_text}."
                ),
                "what_it_does_not_solve": "Does not fix overload or reduce the monthly electricity bill.",
                "budget_gap_inr": max(0.0, cost - budget),
            })

    current_rating = float(device_row["rated_w"])
    current_load = max(measured_load_w, must_run_watts)
    if current_load > current_rating * E01_LOW_TOLERANCE:
        needed_w = max(current_load * E01_HIGH_TOLERANCE, must_run_watts + measured_load_w)
        inverter = choose_inverter_option(
            str(device_row["system_type"]),
            needed_w,
            catalogue,
        )
        if inverter is not None:
            cost = float(inverter["price_inr"])
            sku = str(inverter["sku"])
            qualifier = " (commercial)" if sku == "HELIOS-8750" else ""
            options.append({
                "option": f"Inverter upgrade: {sku}{qualifier}",
                "cost_inr": cost,
                "subsidy_inr": 0,
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": 0,
                "payback_months": "does not pay back",
                "what_it_solves": (
                    f"Fixes overload by raising output capacity toward at least "
                    f"{needed_w:.0f} W with catalogue SKU {sku}{qualifier}."
                ),
                "what_it_does_not_solve": "Saves no money; does not increase battery runtime or lower grid-bill costs.",
                "budget_gap_inr": max(0.0, cost - budget),
            })

    model_row = catalogue.loc[
        catalogue["category"].isin(["solar_hybrid", "grid_tie_solar"])
        & (catalogue["product_name"] == device_row["model"])
    ]
    max_pv_wp = (
        pd.to_numeric(model_row.iloc[0]["max_pv_wp"], errors="coerce")
        if len(model_row)
        else np.nan
    )
    installed_pv_wp = pd.to_numeric(
        pd.Series([device_row.get("pv_capacity_wp", np.nan)]), errors="coerce"
    ).iloc[0]
    has_existing_hybrid_panels = (
        device_row["system_type"] == "solar_hybrid"
        and pd.notna(installed_pv_wp)
        and installed_pv_wp > 0
    )
    at_model_max_pv = (
        pd.notna(max_pv_wp)
        and pd.notna(installed_pv_wp)
        and installed_pv_wp >= max_pv_wp
    )

    if roof_kwp > 0 and has_existing_hybrid_panels and at_model_max_pv:
        options.append({
            "option": "Panels already at maximum",
            "battery_full_early": battery_full_early,
            "cost_inr": 0,
            "subsidy_inr": 0,
            "subsidy_note": "",
            "cost_after_subsidy_inr": 0,
            "monthly_saving_inr": 0,
            "payback_months": "panels already at maximum; battery is the bottleneck",
            "added_kwp": 0,
            "lost_solar_kwh_per_month": 0,
            "solar_saving_cap_kwh_per_month": 0,
            "battery_runtime_hours": 0,
            "backup_vs_area_cut": "Battery capacity is the next bottleneck.",
            "saving_formula": "No extra panels assumed because installed PV is already at the model maximum.",
            "what_it_solves": "Panels already at maximum; battery is the bottleneck.",
            "what_it_does_not_solve": "Does not add more panels or prove a battery upgrade is sufficient.",
            "budget_gap_inr": 0,
        })
    elif roof_kwp > 0 and has_existing_hybrid_panels and pd.notna(max_pv_wp):
        added_kwp = max(0.0, (float(max_pv_wp) - float(installed_pv_wp)) / 1000)
        if added_kwp > 0:
            pv_price_per_kwp = float(
                catalogue_lookup(catalogue, "PV-KIT-1KW")["price_inr"]
            )
            cost = pv_price_per_kwp * added_kwp
            lost_solar_kwh_per_month = (
                float(health_row["solar_lost_kwh_per_day"]) * 30
                if health_row is not None
                and "solar_lost_kwh_per_day" in health_row
                and pd.notna(health_row["solar_lost_kwh_per_day"])
                else 0.0
            )
            solar_saving_cap = min(lost_solar_kwh_per_month, monthly_units)
            potential_generation = added_kwp * MONTHLY_YIELD_KWH_PER_KWP
            recovered_kwh = min(potential_generation, solar_saving_cap)
            monthly_saving = (
                0.0 if gruha_jyothi else recovered_kwh * tariff
            )
            payback = (
                cost / monthly_saving
                if monthly_saving > 0
                else "does not pay back"
            )
            saving_formula = (
                f"min({added_kwp:.2f} kWp x "
                f"{MONTHLY_YIELD_KWH_PER_KWP:.2f} kWh/kWp/month, "
                f"measured lost solar {lost_solar_kwh_per_month:.2f} kWh/month, "
                f"billed units {monthly_units:.2f}) = {recovered_kwh:.2f} "
                f"kWh/month x INR {tariff:.2f}/kWh = "
                f"INR {monthly_saving:.0f}/month"
            )
            if gruha_jyothi:
                saving_formula = (
                    "No additional solar saving modeled under Gruha Jyothi; "
                    + saving_formula
                )
            options.append({
                "option": "Add panels",
                "added_kwp": added_kwp,
                "cost_inr": cost,
                "subsidy_inr": 0,
                "subsidy_note": "unverified for add-on panels (excluded from payback)",
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": monthly_saving,
                "payback_months": payback,
                "lost_solar_kwh_per_month": lost_solar_kwh_per_month,
                "solar_potential_kwh_per_month": potential_generation,
                "solar_saving_cap_kwh_per_month": solar_saving_cap,
                "recoverable_lost_solar_kwh_per_month": recovered_kwh,
                "battery_runtime_hours": 0,
                "backup_vs_area_cut": "No inverter is added; existing hybrid inverter is retained.",
                "saving_formula": saving_formula,
                "what_it_solves": (
                    f"Adds {added_kwp:.2f} kWp up to the model's catalogue PV "
                    f"maximum; cost is INR {pv_price_per_kwp:.0f}/kWp. "
                    f"Monthly saving is capped at {solar_saving_cap:.2f} kWh "
                    f"from measured lost solar and billed units."
                ),
                "what_it_does_not_solve": (
                    "No new inverter is included. Add-on-panel subsidy is "
                    "unverified and excluded from payback; extra panels cannot "
                    "recover more than measured lost solar."
                ),
                "budget_gap_inr": max(0.0, cost - budget),
            })
    elif roof_kwp > 0 and at_model_max_pv:
        options.append({
            "option": "Panels already at maximum",
            "battery_full_early": battery_full_early,
            "cost_inr": 0,
            "subsidy_inr": 0,
            "cost_after_subsidy_inr": 0,
            "monthly_saving_inr": 0,
            "payback_months": "panels already at maximum; battery is the bottleneck",
            "lost_solar_kwh_per_month": 0,
            "battery_runtime_hours": 0,
            "backup_vs_area_cut": "Battery capacity is the next bottleneck.",
            "saving_formula": "No extra panels assumed because installed PV is already at the model maximum.",
            "what_it_solves": "Panels already at maximum; battery is the bottleneck.",
            "what_it_does_not_solve": "Does not add more panels or prove a battery upgrade is sufficient.",
            "budget_gap_inr": 0,
        })
    elif roof_kwp > 0:
        kwp = float(roof_kwp)
        pv_cost = float(catalogue_lookup(catalogue, "PV-KIT-1KW")["price_inr"]) * kwp
        if device_row["system_type"] == "home_ups":
            hybrid = choose_inverter_option("solar_hybrid", max(measured_load_w, must_run_watts), catalogue)
        else:
            hybrid = choose_inverter_option("solar_hybrid", current_rating, catalogue)
        hybrid_cost = float(hybrid["price_inr"]) if hybrid is not None else 0
        gross = pv_cost + hybrid_cost
        subsidy = subsidy_for_kwp(kwp)
        net = max(0.0, gross - subsidy)
        if gruha_jyothi:
            monthly_saving = 0
        else:
            generated_units = kwp * MONTHLY_YIELD_KWH_PER_KWP
            monthly_saving = min(generated_units, monthly_units) * tariff
        payback = (
            net / monthly_saving
            if monthly_saving > 0
            else "does not pay back"
        )
        options.append({
            "option": "Rooftop solar kit + hybrid inverter",
            "cost_inr": gross,
            "subsidy_inr": subsidy,
            "cost_after_subsidy_inr": net,
            "monthly_saving_inr": monthly_saving,
            "payback_months": payback,
            "lost_solar_kwh_per_month": 0,
            "battery_runtime_hours": 0,
            "backup_vs_area_cut": "No backup-runtime increase is calculated by extra panels alone.",
            "saving_formula": (
                f"min({kwp:.1f} kWp x {MONTHLY_YIELD_KWH_PER_KWP:.1f} kWh/kWp/month"
                f", billed units) x INR {tariff:.2f}/kWh"
            ),
            "what_it_solves": "Adds self-generation and can reduce a billed electricity amount.",
            "what_it_does_not_solve": "Does not prove roof suitability or verify hybrid eligibility; battery backup depends on battery size.",
            "budget_gap_inr": max(0.0, net - budget),
        })

    if health_row is not None:
        age_days = float(health_row.get("battery_age_days", 0) or 0)
        soh_trend = float(health_row.get("soh_trend_pct_per_month", 0) or 0)
        if age_days >= 365 * 3 or (pd.notna(soh_trend) and soh_trend < -0.10):
            health_plan = catalogue_lookup(catalogue, "SVC-HEALTH-PLAN")
            cost = float(health_plan["price_inr"])
            options.append({
                "option": "Battery health plan",
                "cost_inr": cost,
                "subsidy_inr": 0,
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": 0,
                "payback_months": "does not pay back",
                "what_it_solves": "Monitors battery ageing and schedules two visits.",
                "what_it_does_not_solve": "Does not add backup capacity or repair overload.",
                "budget_gap_inr": max(0.0, cost - budget),
            })
        else:
            amc = catalogue_lookup(catalogue, "SVC-AMC")
            cost = float(amc["price_inr"])
            options.append({
                "option": "AMC",
                "cost_inr": cost,
                "subsidy_inr": 0,
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": 0,
                "payback_months": "does not pay back",
                "what_it_solves": "Maintains the system and provides periodic service.",
                "what_it_does_not_solve": "Does not add capacity or reduce electricity use.",
                "budget_gap_inr": max(0.0, cost - budget),
            })

    table = pd.DataFrame(options)
    for column, default in [
        ("subsidy_note", ""),
        ("added_kwp", 0.0),
        ("solar_potential_kwh_per_month", 0.0),
        ("solar_saving_cap_kwh_per_month", 0.0),
        ("lost_solar_kwh_per_month", 0.0),
        ("recoverable_lost_solar_kwh_per_month", 0.0),
        ("existing_usable_kwh", 0.0),
        ("added_usable_kwh", 0.0),
        ("extra_usable_kwh", 0.0),
        ("option_total_usable_kwh", 0.0),
        ("battery_runtime_hours", 0.0),
        ("battery_sku", ""),
        ("battery_action", ""),
        ("backup_vs_area_cut", ""),
        ("saving_formula", ""),
    ]:
        if column not in table:
            table[column] = default
    table["saving_formula"] = table["saving_formula"].fillna(
        "No modeled monthly saving; payback does not apply."
    ).replace(
        "", "No modeled monthly saving; payback does not apply."
    )
    table["subsidy_note"] = table["subsidy_note"].fillna("")
    for column in [
        "added_kwp",
        "solar_potential_kwh_per_month",
        "solar_saving_cap_kwh_per_month",
    ]:
        table[column] = pd.to_numeric(table[column], errors="coerce").fillna(0.0)
    table["lost_solar_kwh_per_month"] = pd.to_numeric(
        table["lost_solar_kwh_per_month"], errors="coerce"
    ).fillna(0.0)
    table["recoverable_lost_solar_kwh_per_month"] = pd.to_numeric(
        table["recoverable_lost_solar_kwh_per_month"], errors="coerce"
    ).fillna(0.0)
    table["extra_usable_kwh"] = pd.to_numeric(
        table["extra_usable_kwh"], errors="coerce"
    ).fillna(0.0)
    table["battery_runtime_hours"] = pd.to_numeric(
        table["battery_runtime_hours"], errors="coerce"
    ).fillna(0.0)
    table["payback_sort"] = table["payback_months"].apply(
        lambda value: 0 if value == 0 else (
            float(value) if isinstance(value, (int, float)) else 1e9
        )
    )
    table["option_priority"] = np.where(
        table["option"] == "Buy nothing new",
        0,
        np.where(
            table["option"] == "Settings and load visit (SVC-CONFIG)",
            1,
            2,
        ),
    )
    table = table.sort_values(
        ["option_priority", "payback_sort", "cost_after_subsidy_inr"]
    ).drop(
        columns=["payback_sort", "option_priority"]
    )
    return table


def recommendation_line(table: pd.DataFrame) -> str:
    baseline = table.loc[table["option"] == "Buy nothing new"]
    e01_readings = (
        float(baseline.iloc[0].get("e01_readings", 0))
        if len(baseline)
        else 0.0
    )
    if (
        e01_readings > 100
        and table["option"].eq("Settings and load visit (SVC-CONFIG)").any()
    ):
        return "Start with the INR 600 visit; hardware only if it still trips."
    full_early = table.loc[table["option"] == "Panels already at maximum"]
    if (
        len(full_early)
        and full_early["battery_full_early"].fillna(False).astype(bool).any()
    ):
        return (
            "Panels are already at maximum; more panels won't help. Run heavy "
            "loads in the daytime; a bigger battery is a comfort upgrade, not a saving."
        )
    no_faults = (
        len(baseline)
        and bool(baseline.iloc[0].get("fault_data_available", False))
        and not bool(baseline.iloc[0].get("has_faults", True))
    )
    paid_options = table.loc[pd.to_numeric(table["cost_inr"], errors="coerce") > 0]
    has_positive_payback = pd.to_numeric(
        paid_options["payback_months"], errors="coerce"
    ).gt(0).any()
    if no_faults and not has_positive_payback:
        return (
            "Buy nothing new. Nothing here pays back. If you add heavy loads "
            "later, check the inverter rating first."
        )
    if len(baseline):
        return "Start with buy nothing new unless a measured shortage or overload is confirmed."
    return "No clear purchase meets the measured needs."
