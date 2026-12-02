# Verify: engine fault and runway flooding · spec 0001 · updated 2026-11-28 · verified 2026-11-28 (all steps passed)
_Steps derived from spec 0001 acceptance criteria. `/check verify` runs these; `/test` locks the durable ones._

## UI / manual
- [x] Click ⟲ Reset, then **🌊 Runway flood DEL** → within about 10 to 40 s a "Runway 10/28 flooding — Delhi runway closure" card appears; DEL weather card shows "Heavy rain · SCENARIO"; no thunderstorm incident is created → AC-1
- [x] Recovery & Approval shows A Hold & Delay · B Cancel & Consolidate · C Multimodal Bridge, each with confidence and pros/cons → AC-1
- [x] Work Orders shows a P1 order "Standing water: storm drain blockage", Airside Ops crew, drain pump from DEL, P50/P90 window → AC-3
- [x] Approve A → Traveller Comms: English messages say "delayed due to runway flooding at Delhi"; other languages carry the same cause → AC-4
- [x] Mark the drainage work order repaired → the disruption gets a new revision (or resolves) automatically → AC-5
- [x] Map: blue dashed cell labelled "🌊 RWY 10/28 flooded" above DEL; DEL drawn as closed → AC-6
- [x] Click ⟲ Reset, then **✈ Engine fault** → card "Engine alert — VT-AAH grounded (AOG)"; trace says the aircraft is airborne and is grounded from landing → AC-2
- [x] Plans are A Hold for Repair · B Spare Aircraft Swap · C Cancel & Rebook; B shows "Spare aircraft activation" in its cost breakdown and the least passenger delay → AC-2
- [x] Work Orders shows a P1 engine order with Line Maintenance (B1 engineers), ranked causes (bleed valve, fuel nozzle, EGT probe) and a P50/P90 window → AC-3
- [x] Approve A (override) → English messages say "delayed due to a technical fault at Delhi" → AC-4
- [x] Mark the engine work order repaired → automatic re plan → AC-5
- [x] Map (Simulation, North corridor): red aircraft label "✈ VT-AAH AOG · engine" at DEL; flights flown by VT-AAH drawn red → AC-6
- [x] Click either new button again while its incident is open → red message "Already being handled as DSR-…" → AC-1, AC-2

## Commands
- [x] `cd backend && .venv\Scripts\python -m pytest -q tests` → 6 passed (includes `test_runway_flood_flow`, `test_engine_fault_flow`) → AC-1 to AC-5
- [x] `curl -X POST http://localhost:8000/api/scenarios/runway_flood_del/inject` → 200; then `GET /api/disruptions` shows `"profile": "air_closure"` → AC-1
- [x] `curl -X POST http://localhost:8000/api/scenarios/engine_fault_del/inject` → 200; then `GET /api/disruptions` shows `"profile": "aircraft_grounded"` and `"vehicle": "VT-AAH"` → AC-2
- [x] `GET /api/live-flights` while flooding is open → `storm_cells` lists DEL with the real aircraft inside 80 km → AC-6

## Acceptance-criteria coverage
- AC-1 flooding detected, Delhi closed, 3 air plans · steps 1, 2, 13, commands 1, 2
- AC-2 engine fault grounds one named aircraft, AOG plans · steps 7, 8, 13, commands 1, 3
- AC-3 work orders with causes, crew, part source, P50/P90 · steps 3, 9, command 1
- AC-4 notifications name the cause · steps 4, 10, command 1
- AC-5 repaired → automatic re plan · steps 5, 11, command 1
- AC-6 UI buttons and map markers · steps 6, 12, command 4
