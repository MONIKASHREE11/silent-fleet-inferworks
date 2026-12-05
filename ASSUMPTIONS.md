# Stage 1 assumptions and rules

- The reporting period is 2025-05-01 00:00 IST through 2026-04-30 23:59:59 IST, with 365 days and 105,120 expected 5-minute readings per unit.
- Telemetry timestamps are interpreted in Asia/Kolkata. Old-format Unix seconds are UTC by definition and are converted to Asia/Kolkata.
- Exact duplicate rows are counted and removed after format conversion. Out-of-order rows are counted in the original file order before sorting.
- A gap means two retained unique timestamps more than 5 minutes apart. `5_minute_gaps` counts missing 5-minute slots inside those gaps, not extra readings or gateway downtime by itself.
- Wi-Fi/gateway gaps are marked unknown and are not assumed to be power outages.
- Empty telemetry values remain empty. They are not converted to zero or deleted.
- Old `ibat` is multiplied by -1: positive becomes charging and negative becomes discharging in the unified format.
- Old `tbat` Fahrenheit is converted to Celsius as `(F - 32) * 5 / 9`.
- Old `err` values 0 through 6 map to E00 through E06. Blank, non-numeric, and undocumented values map to `UNKNOWN`; the count is reported separately.
- Old `state` values CHG, DSG, and IDLE map to charging, discharging, and idle.
- Old `unit` values without a hyphen are mapped to `SV-####`.
- Suspicious but not necessarily impossible is not deleted. Rule flags are retained in `data_clean/telemetry_clean.parquet`.
- Timestamp is suspicious outside the stated period or when it cannot be parsed.
- Grid voltage is suspicious below 0 V or above 300 V.
- Grid power is suspicious below -15 kW or above 15 kW.
- PV power is suspicious below 0 W or above 10 kW.
- Load power is suspicious below 0 W or above 15 kW.
- Battery voltage is suspicious below 5 V or above 70 V.
- Battery current is suspicious below -1000 A or above 1000 A.
- Battery SOC and SOH are suspicious outside 0% to 100%.
- Battery temperature is suspicious below -20 C or above 85 C.
- Cell imbalance is suspicious below 0 mV or above 500 mV.
- Cycle count is suspicious below 0 or above 100000.
- Load above 150% of `rated_w` and PV power above 150% of `pv_capacity_wp` are separately flagged for hardware sanity.
- `is_valid` is false if any explicit flag is true on a row; empty values are not automatically invalid.
- `in_period` is true only for timestamps from 2025-05-01 00:00:00 inclusive through 2026-04-30 23:59:59 inclusive in Asia/Kolkata.
- Out-of-period readings are retained and flagged, excluded from time-based calculations, and counted as missing readings when computing `percent_readings_missing`.
- Minor gaps are intervals more than 5 minutes and up to 15 minutes; notable gaps are more than 15 minutes and up to 60 minutes; major gaps are more than 60 minutes.
- Gap classifications describe unknown recording gaps only. They are never interpreted as power outages.
- `overload_candidate` is true when `load_power_w > rated_w`. It is not included in `is_valid`.
- Clearly impossible load values are negative, or above 15000 W. These use existing `suspicious_load_power_w` flag and remain in the table.
- A clearly impossible battery-temperature value is below -20 C or above 85 C.
- A clearly impossible SOC value is below 0 percent or above 100 percent.
- Battery-current sign is unchanged where the source format already follows charging-negative/discharging-positive semantics. Old-format `ibat` is inverted once.
- Percentages for grid-voltage bands use readings with a non-empty `grid_voltage_v` as the denominator.
- Grid-voltage bands are informational: below 50 V, 50 V through 180 V inclusive, and above 260 V.
- A battery-temperature reading of exactly -40 C is replaced only in `battery_temp_c_clean` with a missing value; `battery_temp_c` and `battery_temp_c_original` retain -40 C and `suspicious_battery_temp_c` remains true.
- A battery-SOC reading of exactly 255 percent is replaced only in `battery_soc_pct_clean` with a missing value; `battery_soc_pct` and `battery_soc_pct_original` retain 255 and `suspicious_battery_soc_pct` remains true.

# Stage 2 and Stage 3 assumptions and thresholds

- Stage 2 and Stage 3 use only rows with `in_period == true` and `is_valid == true`.
- Time-based calculations use clean SOC `battery_soc_pct_clean` and clean temperature `battery_temp_c_clean`.
- A cut is one or more consecutive valid, in-period readings with `grid_voltage_v < 50 V`. A new cut starts after a 5-minute-or-longer time gap or a non-cut reading.
- Cut duration bands are: up to 10 minutes, 10 to 60 minutes inclusive, and over 60 minutes. Duration uses 5-minute snapshots, with exact duration not asserted.
- Low voltage is 50 V through 180 V inclusive; high voltage is 260 V or above.
- Nominal lead-acid usable fraction is 50%; nominal LFP usable fraction is 80%.
- Runtime estimates use nominal kWh from `system_voltage_v * battery_capacity_ah / 1000`, the stated usable fraction, and average valid load during cut readings.
- A deep-discharge day has clean minimum SOC below 20%; deep-discharge count is the number of in-period dates on which this occurs.
- Low-battery/floor concern uses E03 or SOC at or below 20%; E03 need not imply that SOC fell below 20 in the same snapshot.
- High battery temperature threshold is 45 C; p95 temperature and hours above 45 C are reported.
- High cell imbalance threshold is 100 mV for status language only.
- Daily SOC depth is 100 minus that day's clean minimum SOC.
- Cycle count monthly growth uses the valid, in-period first-to-last cycle count change divided by elapsed months (365/12, 30.4167 days).
- SOH trend uses valid, in-period daily SOH averages and a linear slope by elapsed month. Units with fewer than 14 daily SOH observations are `cannot tell`.
- Solar first-95% hour uses the first valid in-period reading per day with clean SOC at least 95%.
- Estimated solar lost after full uses PV kWh from the first daily SOC 95% reading through 18:00.
- Midday is 10:00 through 14:00 inclusive in IST.
- A blank-setting hybrid is solar-first-like if its midday grid-draw share is no more than the fleet median for declared solar-first units; otherwise it is utility-first-like.
- Call ranking: CALL NOW is reserved for the top 10 units by E01 hours. Severe E03 or runtime evidence can remain CALL NOW only if among that top set. CALL THIS WEEK includes weak E01 cases, p99 load/rated at least 1.20, p95 temperature at least 45 C, or p95 imbalance at least 100 mV. SALES OPPORTUNITY requires no E01, p99 load/rated below 1.10, and regular evening drain or regular solar saturation. MONITOR is the remaining group.
- Verification update: CALL NOW contains the top 10 units ranked by E01 readings; one reading is a 5-minute snapshot, so hours are E01 readings x 5 / 60. Weak low-reading cases such as SV-0014 are moved to CALL THIS WEEK. Call text uses "E01 readings / hours in overload", p99, p99.9 and maximum load/rated_w.
- Oversized rating flag: rated_w is at least 50% above p99 load and p99 load/rated is below 0.70. Undersized flag: p99 load/rated is at least 1.10 or E01 occurs.
- Area ranking weights are: cut burden 35%, battery stress 20%, solar yield 15%, overload/load 20%, and grid-voltage risk 10%.
- Market-test spread uses the per-unit eta-squared-type share: between-area mean variance divided by total per-unit variance.

# Stage 1d verification rules

- CALL NOW is limited to the top 10 units ranked by E01 reading count, with weak E01-only homes moved to CALL THIS WEEK.
- E01 text is reported as "E01 readings / hours in overload", not as "trips". Each E01 reading represents a 5-minute instantaneous snapshot.
- Load verification uses p99, p99.9 and maximum load divided by rated wattage.
- Battery-wear qualification for unfailed homes requires deep-discharge days, a SOH trend, and battery age; not-failed means no E03 and no short runtime estimate versus the longest cut.
- Flicker-splitting check: consecutive sub-50 V readings are grouped with an allowed 5-minute low-voltage recovery bridge; otherwise each run is separate.
- North/north-west: Yelahanka, Peenya Industrial Area, Kengeri, Kadugodi and Whitefield.
- South: Jayanagar, BTM Layout, Koramangala and Electronic City Phase 1.
- Mann-Whitney significance is declared at p < 0.05 using area per-unit median cut counts.

# Stage 4 assumptions and sources

- Editable load defaults are Fan 75 W, LED lights 120 W, Fridge 150 W, WiFi 15 W, TV 100 W, Laptop 65 W, Pump 750 W, and AC 1500 W. Only Fan, LED lights, Fridge, and WiFi are selected as must-run by default; TV, Laptop, Pump, and AC start unticked. The default must-run total is 360 W. The salesperson can edit every watt value and selection.
- Demo monthly bills are illustrative inputs, not measured bills: SV-0043 INR 6,500, SV-0013 INR 5,000, and SV-0049 INR 3,000.
- If units-used is known, monthly units come from that input. Otherwise monthly units are estimated as monthly bill divided by tariff.
- Default tariff is INR 6.7/unit: 5.80 energy charge + 0.35 surcharge + 0.56 true-up. This is an estimate, not a verified BESCOM tariff or real-bill result.
- Gruha Jyothi is modeled conservatively: when selected, the tool assumes no additional modeled solar electricity saving until eligibility and bill treatment are verified.
- Solar yield is from the four grid-tie units in our telemetry: 124.16 kWh/kWp/month on average (SV-0003 127.86, SV-0010 122.17, SV-0040 128.66, SV-0042 117.95).
- For a new rooftop system, monthly saving equals min(generated kWh, estimated billed units) times tariff.
- New-system payback equals gross PV kit plus selected hybrid inverter, less PM Surya Ghar subsidy, divided by monthly saving. Zero/negative saving is reported as "does not pay back". Existing-hybrid add-on-panel payback uses the full catalogue panel cost without any subsidy deduction.
- Roof area is converted to kWp as roof area / 8 square metres per kWp when kWp is not directly entered.
- Lead-acid usable fraction is 50%; LFP usable fraction is 80%.
- Battery need is estimated as must-run watts times median-cut hours. Existing usable kWh is read from the catalogue SKU matching installed chemistry, system voltage, and battery Ah. A replacement must have greater usable kWh than the existing bank; only the lowest-capacity larger product per available chemistry is shown. An add-alongside option uses a matching SKU for the existing chemistry, voltage, and Ah. Added usable kWh is the replacement's capacity minus the existing bank, or the full added product capacity for add-alongside. Zero-capacity or lower-capacity options are excluded.
- Peenya typical cut length is 30 minutes, recomputed as the median of 1,648 individual Peenya cut-event durations. It replaces the earlier 300-minute median-per-unit approximation.
- Inverter upgrade is considered only when measured p99 load or must-run watts exceeds the current rated_w at 1.06 times. The 1.19 tolerance measured in E01 analysis is used for sizing the replacement rating. The selected catalogue SKU is named; the upgrade is described as fixing overload and having no modeled money saving.
- For SV-0043, the selected replacement is catalogue SKU HELIOS-8750 (commercial); its price is taken from `data/catalogue.csv`, and no bill savings are credited to this overload fix.
- PM Surya Ghar subsidy inputs are INR 30,000 at 1 kWp, INR 60,000 at 2 kWp, and INR 78,000 at 3 kWp or more. The application and rooftop eligibility remain to be checked.
- Catalogue PV-kit price is INR 42,000/kWp; the tool uses catalogue prices only. The outside full-install 1 kWp quote of INR 1.2–1.3 lakh from the project brief is shown as a warning and is not mixed into payback.
- Health-plan option is shown for battery age at least 3 years or declining SOH trend below -0.10%/month; otherwise AMC is shown.
- The SVC-CONFIG "Settings and load visit" (catalogue price INR 600) is shown only when E01 readings are greater than 100. Neither p99 load/rated_w nor solar-setting evidence triggers it. It models INR 0 monthly saving and uses the payback status "fixes cause first". When present, it is listed first among paid options and the recommendation is "Start with the INR 600 visit; hardware only if it still trips.".
- When a unit is at the model's maximum panel capacity and its battery first reaches 95% SOC by 11:00 (or regular solar saturation is flagged), recommend daytime heavy-load use and describe a bigger battery as a comfort upgrade, not a saving.
- When both reported fault counts (E01 and E03) are zero and no paid option has a positive numeric payback, recommend buying nothing new and advise checking inverter rating before adding future heavy loads.
- Nothing-new is the honest default where no measured overload, runtime shortage or ageing-battery trigger is present.
- All external scheme/tariff claims must be rechecked against the linked official page and a real bill before a customer quote.
- For a solar-hybrid that already has panels, add-on capacity is the catalogue model maximum PV (`max_pv_wp`) less installed `pv_capacity_wp`, in kWp. Add-on cost is added kWp x the catalogue PV-KIT-1KW price (INR 42,000/kWp); no inverter is included. Subsidy is labeled "unverified for add-on panels" and excluded from payback. If installed capacity is at or above the model maximum, no extra-panel purchase is offered.
- Add-on-panel monthly saving is capped by min(additional kWp x the measured fleet solar yield, unit measured `solar_lost_kwh_per_day` x 30 days, estimated monthly billed units), then multiplied by tariff. This uses measured lost solar as the upper bound because extra panels cannot create more usable energy than the telemetry indicates is being lost. The cap and the formula are shown.
- Battery-options monthly saving is estimated from health-card `solar_lost_kwh_per_day` times 30 days times tariff; a missing lost-solar value yields zero saving.
- Battery runtime is total usable bank capacity divided by must-run watts in kW. For replacement, total capacity is the replacement SKU; for add-alongside, it is existing plus added capacity. Runtime is compared to the Peenya 30-minute median and 100-minute 95th-percentile cut.
- For `area_type == Commercial`, the app shows "domestic tariff assumed" because no commercial tariff was verified.
- Peenya cut durations are recomputed from all individual valid in-period cut events: 1,648 events. Median 30 minutes, 75th percentile 50 minutes, 95th percentile 100 minutes, longest 305 minutes. "Typical" uses 30 minutes and "bad day" uses 100 minutes in battery runtime comparisons.
- Battery options report existing usable kWh, added usable kWh, and whether the SKU replaces or adds alongside the current bank. The daily recovered-solar cap is added usable kWh; monthly cap is added usable kWh x 30 days. Lost-solar saving is min(lost solar kWh/day x 30, added usable kWh x 30) x tariff. For SV-0013, BAT-LFP-48-100 replaces the 2.43 kWh existing bank for +2.43 kWh at INR 98,000; BAT-LFP-48-50 adds alongside for +2.43 kWh at INR 54,000.
- Battery add-alongside choices are hidden when the existing bank has at least 4.86 kWh usable and the health card does not flag battery status as watch/act or regular solar saturation.
- For a 48 V hybrid, only BAT-LFP-48-50 and BAT-LFP-48-100 are eligible; 12 V lead-acid options are not offered.
- Each modeled saving is accompanied by a plain saving formula; options with no modeled saving show "No modeled monthly saving; payback does not apply."

## Stage 4 sources

- PM Surya Ghar Muft Bijli Yojana: https://pmsuryaghar.gov.in/
- Ministry of New and Renewable Energy scheme page: https://mnre.gov.in/en/pm-surya-ghar-muft-bijli-yojana/
- BESCOM tariff-order page: https://bescom.co.in/en/tariff-orders/
- Project catalogue: `data/catalogue.csv` (no external equipment price used).
- Project telemetry: `data_clean/telemetry_clean.parquet` (valid, in-period rows only).
- The INR 1.2–1.3 lakh outside 1 kWp quote is from the user-provided brief and was not independently source-verified.
