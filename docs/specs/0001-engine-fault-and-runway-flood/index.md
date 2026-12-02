# 0001 · Engine fault (aircraft AOG) and runway flooding scenarios

**Status**: Assumed
**Date**: 2026-11-28
**Authorized by**: project owner, during /develop

## Owed decision
How two new disruption scenarios behave end to end: which asset and sensor trigger each one, how the
impact is modelled, which three recovery strategies the planner offers, and what the work order covers.

## Assumption built on

Every disruption gets a planning **profile**, which decides how impact and plans are computed:
`air_closure` (thunderstorm, runway flooding), `rail_block` (signal failure), `aircraft_grounded` (engine fault).

**Runway flooding at Delhi** (`runway_flood_del`)
* Trigger: the existing runway surface sensor `RWY-DEL-28` (friction μ, nominal 0.62) falls steadily as water
  builds up. Heavy rain is shown on the DEL weather card (WMO 65), but it is not a thunderstorm, so only the
  asset sensor fires.
* Impact: Delhi runway closed from detection until the repair window P50 (same model as the storm closure).
* Plans: the air closure family, A Hold & Delay · B Cancel & Consolidate · C Multimodal Bridge.
* Work order: ranked causes `drainage_blockage` (standing water, drain pumps) first, `fod_debris` second;
  Airside Ops + Airport Engineering crew; drain pump part; P50/P90 repair window = closure length.

**Engine fault on one aircraft** (`engine_fault_del`)
* Trigger: new asset `AC-ENG-DEL`, engine 2 EGT margin (°C, nominal 42) on one Delhi based A320/A321, chosen
  from the schedule as the Delhi aircraft with the most departures still ahead after 16:10.
* Impact: that aircraft is grounded (AOG) from detection until the repair window P50; every later leg of its
  rotation waits for it, and crew duty and passenger connections cascade as usual.
* Plans (new aircraft grounded family):
  * A **Hold for Repair**: the rotation waits for the engine repair.
  * B **Spare Aircraft Swap**: a standby aircraft takes over the rotation after 50 min of preparation;
    cost ₹3.5 L for activation (positioning, standby crew, catering).
  * C **Cancel & Rebook**: cancel the legs (in out and back pairs) that would depart before the repair ends,
    rebook passengers on other flights or rail; compensation at the airline caused rate.
* Work order: ranked causes HP bleed valve (gradual EGT erosion) · fuel nozzle coking · EGT probe/harness;
  Line Maintenance (B1 engineers) Delhi; bleed valve part stocked only in Mumbai, so a parts delay applies.

Both scenarios reuse detection, triage, impact, approval, notifications, re planning on work order close,
and the duplicate injection guard unchanged.

## Code area
`backend/app/data/seed.py`, `backend/app/engine.py`, `backend/app/sim/feeds.py`,
`backend/app/agents/{sentinel,impact,planner,critic,infra,comms,crowd}.py`, `backend/app/graph.py`,
`backend/app/twin.py`, `frontend/components/{TopBar,NetworkMap,SidePanels}.tsx`, `backend/tests/test_pipeline.py`

## Requirements
* AC-1: Injecting runway flooding is detected from the runway sensor and closes Delhi, with 3 air plans.
* AC-2: Injecting an engine fault is detected from the engine sensor and grounds one named aircraft, with
  plans Hold for Repair / Spare Aircraft Swap / Cancel & Rebook, each with cost, trade offs and confidence.
* AC-3: Both raise a work order with ranked causes, assigned crew, part source and a P50/P90 repair window.
* AC-4: Approval sends notifications with a reason that names the cause (flooding / technical fault).
* AC-5: Marking the work order repaired triggers an automatic re plan, exactly like the signal failure.
* AC-6: The UI has inject buttons for both, and the map marks the flooded runway and the grounded aircraft.

## Ratify
This decision was recorded by /develop, not deliberated. Run `/architect engine fault and runway flooding`
to deliberate and ratify it. Until then it stays flagged as an owed decision; it does not block marking the
feature `done`.
