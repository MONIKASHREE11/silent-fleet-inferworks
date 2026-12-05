import sys
from pathlib import Path

import pandas as pd
import streamlit as st


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.part4 import (
    DEFAULT_MUST_RUN_LOADS,
    DEFAULT_LOAD_WATTS,
    DEFAULT_TARIFF,
    MONTHLY_YIELD_KWH_PER_KWP,
    PEENYA_MEDIAN_CUT_MINUTES,
    PEENYA_P95_CUT_MINUTES,
    PEENYA_LONGEST_CUT_MINUTES,
    part4_options,
    peenya_roster,
)


devices = pd.read_csv(ROOT / "data/devices.csv")
catalogue = pd.read_csv(ROOT / "data/catalogue.csv")
health = pd.read_csv(ROOT / "reports/part2_health_cards.csv")
roster = peenya_roster(devices, health)

st.set_page_config(page_title="Suryavolt: What Should I Buy?", layout="wide")
st.title("What should I buy?")
st.caption("Sales tool: use the data and catalogue, but verify tariff, roof and scheme eligibility.")

st.sidebar.header("Demo households")
for device_id, label in [
    ("SV-0043", "1. Overloaded"),
    ("SV-0013", "2. Battery too small / fills early"),
    ("SV-0049", "3. Buy nothing new"),
]:
    if st.sidebar.button(label):
        st.session_state.demo_device = device_id

demo_defaults = {
    "SV-0043": {
        "bill": 6500,
        "budget": 100000,
        "roof": 2.0,
        "cuts": PEENYA_MEDIAN_CUT_MINUTES,
    },
    "SV-0013": {
        "bill": 5000,
        "budget": 80000,
        "roof": 2.0,
        "cuts": 300,
    },
    "SV-0049": {
        "bill": 3000,
        "budget": 20000,
        "roof": 0.0,
        "cuts": PEENYA_MEDIAN_CUT_MINUTES,
    },
}

selected = st.session_state.get("demo_device", "SV-0043")
if selected not in demo_defaults:
    selected = "SV-0043"
defaults = demo_defaults[selected]

device_row = devices.set_index("device_id").loc[selected].to_dict()
device_row["device_id"] = selected
health_row = health.set_index("device_id").loc[selected]

st.subheader("Household")
st.write(
    f"**{selected}** — {device_row['area']} — "
    f"{device_row['system_type']} — {device_row['model']} — "
    f"{device_row['rated_w']} W"
)

left, right = st.columns(2)
with left:
    monthly_bill = st.number_input(
        "Monthly electricity bill (INR)",
        min_value=0,
        value=int(defaults["bill"]),
        step=500,
    )
    units_used = st.number_input(
        "Units used if known (kWh)",
        min_value=0,
        value=0,
        step=50,
        help="Leave 0 to estimate units from the bill and tariff.",
    )
    budget = st.number_input(
        "Budget (INR)",
        min_value=0,
        value=int(defaults["budget"]),
        step=5000,
    )
    roof_area = st.number_input(
        "Roof area (m2)",
        min_value=0.0,
        value=0.0,
        step=10.0,
    )
    roof_kwp_input = st.number_input(
        "Roof kWp possible",
        min_value=0.0,
        value=float(defaults["roof"]),
        step=0.5,
    )
    cut_minutes = st.number_input(
        "Area median power-cut length (minutes)",
        min_value=5,
        value=int(defaults["cuts"]),
        step=5,
    )
    longest_cut_minutes = st.number_input(
        "Bad day 95th percentile cut (minutes)",
        min_value=5,
        value=PEENYA_P95_CUT_MINUTES,
        step=5,
    )
    gruha = st.checkbox("Gruha Jyothi yes/no", value=False)
    tariff = st.number_input(
        "Tariff (INR per unit)",
        min_value=0.0,
        value=DEFAULT_TARIFF,
        step=0.1,
    )

with right:
    st.markdown("**Must-never-switch-off load watts**")
    load_rows = []
    for name, watts in DEFAULT_LOAD_WATTS.items():
        load_col, watts_col = st.columns([1, 1])
        checked = load_col.checkbox(
            name,
            value=(name in DEFAULT_MUST_RUN_LOADS),
            key=f"must_run_{name}",
        )
        watts = watts_col.number_input(
            f"{name} watts",
            min_value=0,
            value=watts,
            step=25,
            key=f"watts_{name}",
        )
        if checked:
            load_rows.append((name, watts))
    must_run = sum(watts for _, watts in load_rows)
    st.metric("Must-run watts", f"{must_run:.0f} W")

if roof_area > 0 and roof_kwp_input == 0:
    roof_kwp = roof_area / 8
else:
    roof_kwp = roof_kwp_input

measured_load = max(
    float(health_row.get("p99_load_rated_w", 0)) * float(device_row["rated_w"]),
    must_run,
)

options = part4_options(
    device_row=pd.Series(device_row),
    health_row=health_row,
    monthly_bill=float(monthly_bill),
    units_used=float(units_used) if units_used > 0 else None,
    budget=float(budget),
    roof_kwp=float(roof_kwp),
    must_run_watts=float(must_run),
    measured_load_w=float(measured_load),
    cut_minutes=float(cut_minutes),
    gruha_jyothi=bool(gruha),
    tariff=float(tariff),
    catalogue=catalogue,
    median_cut_minutes=float(cut_minutes),
    longest_cut_minutes=float(longest_cut_minutes),
    bad_day_cut_minutes=PEENYA_P95_CUT_MINUTES,
)

st.subheader("Options")
display = options.copy()
display["payback_display"] = display["payback_months"].apply(
    lambda value: "does not pay back" if isinstance(value, str) else f"{value:.0f} months"
)
display["cost_inr"] = display["cost_inr"].apply(lambda value: f"INR {value:,.0f}")
display["cost_after_subsidy_inr"] = display["cost_after_subsidy_inr"].apply(
    lambda value: f"INR {value:,.0f}"
)
display["subsidy_display"] = display.apply(
    lambda row: row["subsidy_note"]
    if row["subsidy_note"]
    else f"INR {float(row['subsidy_inr']):,.0f}",
    axis=1,
)
display["monthly_saving_inr"] = display["monthly_saving_inr"].apply(
    lambda value: f"INR {value:,.0f}"
)
display["budget_gap_inr"] = display["budget_gap_inr"].apply(
    lambda value: f"INR {value:,.0f}"
)
display["lost_solar_kwh_per_month"] = display["lost_solar_kwh_per_month"].apply(
    lambda value: f"{float(value):.1f} kWh/month"
)
for column in [
    "solar_potential_kwh_per_month",
    "solar_saving_cap_kwh_per_month",
]:
    display[column] = display[column].apply(
        lambda value: f"{float(value):.1f} kWh/month"
    )
display["added_kwp"] = display["added_kwp"].apply(
    lambda value: f"{float(value):.2f} kWp"
)
display["battery_runtime_hours"] = display["battery_runtime_hours"].apply(
    lambda value: f"{float(value):.1f} h"
)
display["extra_usable_kwh"] = display["extra_usable_kwh"].apply(
    lambda value: f"{float(value):.2f} kWh"
)
for column in [
    "existing_usable_kwh",
    "added_usable_kwh",
    "option_total_usable_kwh",
]:
    display[column] = display[column].apply(
        lambda value: f"{float(value):.2f} kWh"
    )
display["recoverable_lost_solar_kwh_per_month"] = display[
    "recoverable_lost_solar_kwh_per_month"
].apply(
    lambda value: f"{float(value):.1f} kWh/month"
)
if str(device_row.get("area_type", "")).lower() == "commercial":
    st.warning("domestic tariff assumed")
st.dataframe(
    display[[
        "option", "added_kwp", "cost_inr", "subsidy_display",
        "cost_after_subsidy_inr",
        "monthly_saving_inr", "payback_display",
        "what_it_solves", "what_it_does_not_solve", "budget_gap_inr",
        "solar_potential_kwh_per_month", "solar_saving_cap_kwh_per_month",
        "lost_solar_kwh_per_month", "battery_runtime_hours",
        "backup_vs_area_cut", "saving_formula",
        "battery_sku", "battery_action", "existing_usable_kwh",
        "added_usable_kwh", "option_total_usable_kwh",
        "recoverable_lost_solar_kwh_per_month",
    ]],
    use_container_width=True,
)

st.info(
    "Recommendation: "
    + (
        "buy nothing new until a measured overload or shortage is confirmed."
        if selected == "SV-0049"
        else "address the measured overload or runtime/battery issue before buying only more panel capacity."
    )
)

st.subheader("Visible formula")
st.latex(r"\text{Monthly saving} = \min(\text{generated kWh}, \text{billed units}) \times \text{tariff}")
st.latex(r"\text{Payback months} = \frac{\text{cost before subsidy} - \text{subsidy}}{\text{monthly saving}")
st.write(
    f"Grid-tie fleet yield: **{MONTHLY_YIELD_KWH_PER_KWP:.1f} kWh/kWp/month** "
    f"(124.16 mean of SV-0003, SV-0010, SV-0040, SV-0042)."
)

st.subheader("Peenya Industrial Area: 6 units")
st.dataframe(roster, use_container_width=True)

st.subheader("Assumptions and sources")
st.write(
    "Tariff estimate = 5.80 energy charge + 0.35 surcharge + 0.56 true-up = 6.71 INR/unit, "
    "shown as 6.7; verify on a real BESCOM bill."
)
st.write(
    "PM Surya Ghar subsidy shown as INR 30,000 / 60,000 / 78,000 for 1 / 2 / 3+ kWp. "
    "It is marked as scheme status and eligibility to verify."
)
st.write(
    "Catalogue panel price warning: the project catalogue is INR 42,000/kWp. "
    "Outside quotes in the brief report INR 1.2–1.3 lakh for a full 1 kW install. "
    "The app uses the catalogue only."
)
st.markdown(
    "- Official PM Surya Ghar: https://pmsuryaghar.gov.in/\n"
    "- MNRE scheme page: https://mnre.gov.in/en/pm-surya-ghar-muft-bijli-yojana/\n"
    "- BESCOM tariff: https://bescom.co.in/en/tariff-orders/"
)
