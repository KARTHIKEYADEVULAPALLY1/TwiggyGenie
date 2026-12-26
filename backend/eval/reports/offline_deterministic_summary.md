# Evaluation Summary — `OFFLINE_DETERMINISTIC`

This report covers **OFFLINE_DETERMINISTIC** execution (`cost_inr = 0`) and must NOT be cited as proof of live LLM NLU/tool-selection quality.

- **Generated At:** 2026-12-26T16:26:37.446670+00:00
- **DB Backend:** `in_memory_relational`
- **LLM Provider / Model:** `offline` / `deterministic-offline-v1`
- **Intents Evaluated:** 40
- **Task Success:** 39/40 (97.5%)
- **Constraint Violations:** 0
- **Average Tool Calls / Intent:** 1.2
- **Average Latency:** 302.27 ms
- **Cost (INR):** ₹0.0

| ID | City | Diet | Allergens | Passed | Violations | Tool Calls | Latency (ms) | Notes |
|---|---|---|---|---|---|---|---|---|
| 1 | Bengaluru | veg | peanut | True | 0 | 4 | 1085.19 | - |
| 2 | Mumbai | jain | none | True | 0 | 4 | 596.67 | - |
| 3 | Chennai | nonveg | shellfish | True | 0 | 1 | 219.82 | - |
| 4 | Delhi | veg | none | True | 0 | 0 | 247.25 | - |
| 5 | Pune | veg | none | False | 0 | 1 | 255.15 | unavailable_dish_not_fabricated |
| 6 | Bengaluru | nonveg | peanut | True | 0 | 0 | 177.9 | - |
| 7 | Bengaluru | veg | dairy | True | 0 | 1 | 237.7 | - |
| 8 | Mumbai | nonveg | none | True | 0 | 4 | 599.26 | - |
| 9 | Delhi | jain | gluten | True | 0 | 1 | 305.81 | - |
| 10 | Hyderabad | veg | soy | True | 0 | 1 | 276.87 | - |
| 11 | Pune | veg | none | True | 0 | 0 | 178.71 | - |
| 12 | Chennai | nonveg | egg | True | 0 | 1 | 221.35 | - |
| 13 | Bengaluru | veg | tree_nut | True | 0 | 1 | 228.6 | - |
| 14 | Mumbai | veg | dairy | True | 0 | 1 | 219.05 | - |
| 15 | Delhi | nonveg | none | True | 0 | 1 | 207.05 | - |
| 16 | Hyderabad | jain | gluten | True | 0 | 1 | 313.56 | - |
| 17 | Pune | veg | soy | True | 0 | 1 | 263.18 | - |
| 18 | Chennai | veg | none | True | 0 | 0 | 176.16 | - |
| 19 | Bengaluru | nonveg | egg | True | 0 | 1 | 316.84 | - |
| 20 | Mumbai | veg | tree_nut | True | 0 | 1 | 192.21 | - |
| 21 | Delhi | veg | dairy | True | 0 | 1 | 215.57 | - |
| 22 | Hyderabad | nonveg | none | True | 0 | 4 | 725.75 | - |
| 23 | Pune | jain | gluten | True | 0 | 1 | 232.56 | - |
| 24 | Chennai | veg | soy | True | 0 | 1 | 212.35 | - |
| 25 | Bengaluru | veg | none | True | 0 | 0 | 162.67 | - |
| 26 | Mumbai | nonveg | egg | True | 0 | 1 | 214.52 | - |
| 27 | Delhi | veg | tree_nut | True | 0 | 1 | 253.7 | - |
| 28 | Hyderabad | veg | dairy | True | 0 | 1 | 261.01 | - |
| 29 | Pune | nonveg | none | True | 0 | 1 | 208.93 | - |
| 30 | Chennai | jain | gluten | True | 0 | 1 | 222.83 | - |
| 31 | Bengaluru | veg | soy | True | 0 | 1 | 200.95 | - |
| 32 | Mumbai | veg | none | True | 0 | 0 | 237.62 | - |
| 33 | Delhi | nonveg | egg | True | 0 | 1 | 214.09 | - |
| 34 | Hyderabad | veg | tree_nut | True | 0 | 1 | 324.1 | - |
| 35 | Pune | veg | dairy | True | 0 | 1 | 282.15 | - |
| 36 | Chennai | nonveg | none | True | 0 | 4 | 624.59 | - |
| 37 | Bengaluru | jain | gluten | True | 0 | 1 | 247.0 | - |
| 38 | Mumbai | veg | soy | True | 0 | 1 | 279.21 | - |
| 39 | Delhi | veg | none | True | 0 | 0 | 412.23 | - |
| 40 | Hyderabad | nonveg | egg | True | 0 | 1 | 240.78 | - |
