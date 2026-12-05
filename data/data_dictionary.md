# Data dictionary: connected-unit export

Export from the Suryavolt cloud gateway. Period: 2025-05-01 to 2026-04-30.

> Fields were named by different teams at different times. Where this document is vague, so are we.

## devices.csv: one row per connected unit

| Column | Meaning |
|---|---|
| `device_id` | Unit identifier |
| `system_type` | `home_ups`, `solar_hybrid` or `grid_tie_solar` |
| `model`, `sku` | Product installed (see `catalogue.csv`) |
| `rated_va`, `rated_w` | Nameplate rating |
| `wave_type` | Output waveform |
| `system_voltage_v` | Nominal battery bank voltage |
| `battery_chemistry` | `lead_acid`, `lfp` or `none` |
| `battery_capacity_ah` | Battery bank capacity |
| `pv_capacity_wp` | Solar panels connected to the unit |
| `output_priority` | Hybrid units only. Inverter setting: which source supplies the house first. `solar_first` / `utility_first` |
| `charger_priority` | Hybrid units only. Inverter setting: which sources may charge the battery. `solar_only` / `solar_and_utility` |
| `install_date`, `battery_install_date` | Commissioning dates |
| `area`, `city`, `area_type`, `lat`, `lon` | Installation location |
| `gateway_fw` | Firmware of the gateway module that sends the readings |
| `app_connected` | Customer has linked the unit to the app |

Settings and dates are what the installer entered at commissioning. Blank means nobody entered it.

## telemetry/: one reading every 5 minutes per unit

One CSV per unit. Readings are **instantaneous snapshots** taken at the timestamp, not averages. An empty value means the unit does not measure or report that quantity.

`all_devices.parquet` is the platform team's combined file. It only covers units on the current gateway (fw 2.x).

Units still on the first-generation gateway (fw 1.x) were never migrated. Their CSVs use the 1.x export format, which was never formally documented. Arjun's notes on it are in his P.S. in the brief.

The columns below describe the fw 2.x format (timestamps in IST).

| Column | Unit | Meaning |
|---|---|---|
| `device_id` | | Unit identifier |
| `timestamp` | IST | Time of reading |
| `grid_voltage_v` | V | Mains voltage at the unit's input |
| `grid_power_w` | W | Power the unit draws from the mains. Negative = exporting to the grid |
| `pv_power_w` | W | Power the unit is taking from the solar panels |
| `load_power_w` | W | Power the unit is delivering to the household circuits connected to it |
| `battery_voltage_v` | V | Battery bank voltage |
| `battery_current_a` | A | Battery current. **Positive = discharging, negative = charging** |
| `battery_soc_pct` | % | State of charge |
| `battery_soh_pct` | % | State of health, as reported by the battery's BMS (updated daily) |
| `battery_temp_c` | °C | Battery temperature sensor |
| `cell_imbalance_mv` | mV | Difference between highest and lowest cell voltage, from the BMS |
| `battery_status` | | `charging`, `discharging` or `idle` |
| `fault_code` | | Active fault at the time of reading (table below). Not every model reports faults |
| `cycle_count` | | Cumulative battery cycles reported by the unit |

### Fault codes

| Code | Meaning |
|---|---|
| E00 | No fault |
| E01 | Output overload |
| E02 | Battery over-temperature |
| E03 | Low-battery shutdown (output switched off) |
| E04 | Battery / cell imbalance fault |
| E05 | Mains voltage out of range |
| E06 | Sensor fault |

## catalogue.csv: current Suryavolt product range

Indicative prices in INR including GST, excluding any government subsidy. `usable_kwh` applies to batteries only.
