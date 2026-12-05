# Team claim test results

| Team | Claim | Test | Result | Evidence |
|---|---|---|---|---|
| service | deeper/more frequent discharges lose SOH | unit correlation deep-discharge days vs SOH trend | supported | n=25; correlation=-0.2916920958018631 |
| service | heat/imbalance predicts SOH decline | correlations of p95 temperature and p95 imbalance with SOH trend | not supported | n=25; heat corr=-0.1647660790307774; imbalance corr=0.16187832220572812 |
| service | early failures link to small battery/load | nominal kWh vs E01 count correlation | not supported | n=50; correlation=0.03927614767461344 |
| customer care | five complaints appear in data | fault/load/SOC/solar/opportunity pattern search | supported | overload switches off=SV-0002,SV-0004,SV-0007,SV-0008,SV-0012; backup finishes early=SV-0004,SV-0007,SV-0013,SV-0016,SV-0017; solar bill not moving=SV-0003,SV-0010,SV-0040,SV-0042; battery full early=SV-0002,SV-0004,SV-0013,SV-0017,SV-0018; asks whether to add=SV-0041,SV-0049,SV-0051 |
| firmware | firmware or settings traps are visible | two utility-first and five blank-setting hybrids compared with solar-first | not supported | Utility-first n=2, mean midday grid draw=0.991; blank n=5, mean=0.984; solar-first n=18, mean=0.985. Blank behaviours: SV-0016=utility-first-like, SV-0021=solar-first-like, SV-0023=solar-first-like, SV-0028=solar-first-like, SV-0032=solar-first-like |
