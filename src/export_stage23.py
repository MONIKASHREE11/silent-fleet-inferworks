import sys
from pathlib import Path

import pandas as pd

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

from src.part2_part3 import (
    clean_valid,
    measurement_coverage,
    build_health_cards,
    build_call_list,
    area_table,
    rank_areas,
    setting_comparison,
    market_variance,
    hypotheses_table,
)


clean = pd.read_parquet("data_clean/telemetry_clean.parquet")
devices = pd.read_csv("data/devices.csv")
catalogue = pd.read_csv("data/catalogue.csv")

valid = clean_valid(clean)
cards = build_health_cards(valid, devices)
calls = build_call_list(cards, devices, catalogue)
areas = area_table(valid, cards, devices)
ranked = rank_areas(areas)
setting = setting_comparison(valid, devices)
per_unit, variance = market_variance(valid, cards, devices)
hypotheses = hypotheses_table(cards, valid, devices)

tables = {
    "measurement_coverage.csv": measurement_coverage(valid),
    "part2_health_cards.csv": cards,
    "part2_call_list.csv": calls,
    "part3_area_table.csv": areas,
    "part3_area_ranking.csv": ranked,
    "setting_comparison.csv": setting,
    "area_market_variance.csv": variance,
    "hypotheses_table.csv": hypotheses,
    "per_unit_area_values.csv": per_unit,
}
for name, table in tables.items():
    table.to_csv("reports/" + name, index=False)
    print(name, table.shape)
