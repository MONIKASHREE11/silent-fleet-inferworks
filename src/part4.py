from pathlib import Path
from typing import Dict, Iterable, List

import pandas as pd
import numpy as np


MONTHLY_YIELD_KWH_PER_KWP = 124.16346770833333
PEENYA_TYPICAL_CUT_MINUTES = 300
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


def choose_battery_option(
    battery_chemistry: str,
    required_kwh: float,
    catalogue: pd.DataFrame,
) -> pd.Series | None:
    batteries = catalogue.loc[
        (catalogue["category"] == "battery")
        & catalogue["usable_kwh"].notna()
    ].copy()

    if str(battery_chemistry).lower() == "lfp":
        batteries = batteries.loc[
            batteries["product_name"].str.contains("LithiumCore", case=False, na=False)
        ]
    else:
        batteries = batteries.loc[
            batteries["product_name"].str.contains("TallTubular", case=False, na=False)
        ]
    eligible = batteries.loc[
        pd.to_numeric(batteries["usable_kwh"], errors="coerce") >= required_kwh
    ].sort_values("usable_kwh")
    if len(eligible):
        return eligible.iloc[0]
    eligible = batteries.sort_values("usable_kwh", ascending=False)
    return eligible.iloc[0] if len(eligible) else None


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
) -> pd.DataFrame:
    monthly_units = estimate_monthly_units(monthly_bill, units_used, tariff)

    options = []
    options.append({
        "option": "Buy nothing new",
        "cost_inr": 0,
        "subsidy_inr": 0,
        "cost_after_subsidy_inr": 0,
        "monthly_saving_inr": 0,
        "payback_months": 0,
        "what_it_solves": "No new purchase; preserve proven equipment.",
        "what_it_does_not_solve": "Overload, ageing battery or backup deficit remains.",
        "budget_gap_inr": max(0.0, 0 - budget),
    })

    waste_solar = bool(
        health_row is not None
        and (
            bool(health_row.get("regular_solar_saturation", False))
            or str(device_row.get("output_priority", "")) == "utility_first"
            or (
                pd.notna(health_row.get("first95_soc_hour", np.nan))
                and float(health_row.get("first95_soc_hour", 24)) <= 11
            )
        )
    )
    if device_row["system_type"] in ["solar_hybrid"] and waste_solar:
        item = catalogue_lookup(catalogue, "SVC-CONFIG")
        cost = float(item["price_inr"])
        options.append({
            "option": "Settings visit",
            "cost_inr": cost,
            "subsidy_inr": 0,
            "cost_after_subsidy_inr": cost,
            "monthly_saving_inr": 0,
            "payback_months": "does not pay back",
            "what_it_solves": "Checks charging/output priorities that waste solar or draw utility power.",
            "what_it_does_not_solve": "Does not increase inverter rating or battery capacity.",
            "budget_gap_inr": max(0.0, cost - budget),
        })

    usable_fraction = (
        LEAD_ACID_USABLE_FRACTION
        if str(device_row["battery_chemistry"]).lower() == "lead_acid"
        else LFP_USABLE_FRACTION
    )
    required_kwh = must_run_watts * (cut_minutes / 60) / 1000
    if device_row["battery_chemistry"] != "none":
        lead = choose_battery_option("lead_acid", required_kwh / LEAD_ACID_USABLE_FRACTION, catalogue)
        lfp = choose_battery_option("lfp", required_kwh / LFP_USABLE_FRACTION, catalogue)
        for label, battery in [("Lead-acid battery upgrade", lead), ("LFP battery upgrade", lfp)]:
            if battery is not None:
                cost = float(battery["price_inr"])
                options.append({
                    "option": label,
                    "cost_inr": cost,
                    "subsidy_inr": 0,
                    "cost_after_subsidy_inr": cost,
                    "monthly_saving_inr": 0,
                    "payback_months": "does not pay back",
                    "what_it_solves": f"Targets about {required_kwh:.2f} kWh needed by must-run loads through {cut_minutes:.0f} minutes.",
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
            options.append({
                "option": "Inverter upgrade",
                "cost_inr": cost,
                "subsidy_inr": 0,
                "cost_after_subsidy_inr": cost,
                "monthly_saving_inr": 0,
                "payback_months": "does not pay back",
                "what_it_solves": f"Raises output capacity toward at least {needed_w:.0f} W.",
                "what_it_does_not_solve": "Does not increase battery runtime or lower grid-bill costs.",
                "budget_gap_inr": max(0.0, cost - budget),
            })

    if roof_kwp > 0:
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
    table["payback_sort"] = table["payback_months"].apply(
        lambda value: 0 if value == 0 else (
            float(value) if isinstance(value, (int, float)) else 1e9
        )
    )
    table = table.sort_values(["payback_sort", "cost_after_subsidy_inr"]).drop(
        columns=["payback_sort"]
    )
    return table


def recommendation_line(table: pd.DataFrame) -> str:
    affordable = table.loc[
        (table["cost_after_subsidy_inr"] <= table["budget_gap_inr"].max() + 0)
    ] if False else table
    nothing = table.loc[table["option"] == "Buy nothing new"]
    if len(nothing):
        return "Start with buy nothing new unless a measured shortage or overload is confirmed."
    return "No clear purchase meets the measured needs."
