# Decisions

## 2026-12-16 Battery model (app/battery.py)

All battery constants are **estimated** (generic packs, not measured on the user's batteries).

- **LiPo OCV vs state of charge:** 21-point table from "Fuel Gauging & SOC", applied-ee.github.io
  (https://applied-ee.github.io/embedded/docs/power-battery/li-ion-integration/fuel-gauging-and-soc/),
  retrieved 2026-12-16 and checked verbatim against the page. It is an illustrative firmware table for a
  standard LCO/LiPo cell (4.20 V = 100 %, 3.00 V = 0 %), not a measurement.
- **Li-ion OCV:** cell C1202 of Table 4 in "Tabular Open Circuit Voltage Modelling of Li-Ion Batteries for
  Robust SOC Estimation", Energies 2022, 15(23), 9142 (https://www.mdpi.com/1996-1073/15/23/9142),
  retrieved and checked verbatim 2026-12-16. It is a 16-point tabular model fitted to OCV tests of a
  Samsung 30T INR21700 (NMC) cell, so other Li-ion cells will differ.
- **Cutoff (loaded) voltage per cell:** LiPo 3.5 V, Li-ion 3.0 V. These are common conservative practice,
  not from a cited table.
- **Nominal voltage per cell:** LiPo 3.7 V, Li-ion 3.6 V.
- **Pack specific energy:** LiPo 150 Wh/kg, Li-ion 220 Wh/kg. These are typical whole-pack values,
  used only to estimate battery mass when none is given.
- **Default resistance:** cell resistance × capacity = 0.03 Ω·Ah for LiPo (3 mΩ for a 10 Ah cell) and
  0.05 Ω·Ah for Li-ion. Real packs vary widely, so give a measured value when you have one.
- **Constant power:** at a given thrust the motors need about the same power whatever the voltage, so
  current = P / V_loaded, and V_loaded = (OCV + √(OCV² − 4PR)) / 2. Without a real root, the pack can't
  deliver the power.
