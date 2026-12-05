import sys
from pathlib import Path

import pandas as pd

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

from src.part2_part3 import (
    clean_valid,
    build_health_cards,
    rank_areas,
    area_table,
)
from src.verification_round import (
    load_metrics,
    refined_call_list,
    sales_and_wear,
    area_components,
    cut_bands,
    flicker_check,
    north_south_mannwhitney,
    sv0049_check,
)


clean = pd.read_parquet("data_clean/telemetry_clean.parquet")
valid = clean_valid(clean)
devices = pd.read_csv("data/devices.csv")
catalogue = pd.read_csv("data/catalogue.csv")
cards = build_health_cards(valid, devices)
calls = refined_call_list(cards, devices, catalogue, valid)
calls.to_csv("reports/verification_call_list.csv", index=False)
calls.to_csv("reports/part2_call_list.csv", index=False)

load = load_metrics(valid, devices)
load.to_csv("reports/verification_load_metrics.csv", index=False)
sales, wear = sales_and_wear(cards)
sales.to_csv("reports/sales_opportunities.csv", index=False)
wear.to_csv("reports/battery_wear_not_failed.csv", index=False)

areas = area_table(valid, cards, devices)
ranked = rank_areas(areas)
ranked.to_csv("reports/part3_area_ranking.csv", index=False)
components = area_components(ranked)
components.to_csv("reports/area_scoring_components.csv", index=False)

cuts = cut_bands(valid, devices, [
    "Peenya Industrial Area",
    "Whitefield",
    "Electronic City Phase 1",
])
cuts.to_csv("reports/cut_bands_peenya_whitefield_ecity.csv", index=False)

for area in ["Peenya Industrial Area", "Whitefield", "Electronic City Phase 1"]:
    flicker = flicker_check(valid, devices, area)
    flicker.to_csv(
        "reports/flicker_" + area.lower().replace(" ", "_").replace("/", "_") + ".csv",
        index=False,
    )

per_unit = cards.merge(
    devices[["device_id", "lat", "lon"]],
    on="device_id",
    how="left",
)
for metric_area in per_unit["area"].unique():
    pass
per_unit["cut_events_per_unit"] = per_unit["cut_count"]
north_south = north_south_mannwhitney(per_unit)
north_south.to_csv("reports/north_south_mannwhitney.csv", index=False)

sv0049 = sv0049_check(clean, cards, devices)
sv0049.to_csv("reports/sv0049_verification.csv", index=False)

print(calls.head(10).to_string(index=False))
print("\nSALES")
print(sales.to_string(index=False))
print("\nWEAR")
print(wear.to_string(index=False))
print("\nAREA COMPONENTS")
print(components.to_string(index=False))
print("\nCUTS")
print(cuts.to_string(index=False))
print("\nNORTH SOUTH")
print(north_south.to_string(index=False))
print("\nSV0049")
print(sv0049.to_string(index=False))
