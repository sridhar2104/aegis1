"""Regulatory and operating limits used by the planner and the guardrails, in one place.

ILLUSTRATIVE VALUES. They follow the shape of the Indian rules (DGCA CAR Section 7 Series J Part III for flight
duty, CAR Section 3 Series M Part IV for passenger facilitation, Indian Railways G&SR / running-staff duty rules)
but the numbers here have not been checked against the current text. An airline or railway must replace them with
the figures from its approved Operations Manual before relying on this system.
"""
from __future__ import annotations

import math

# ----------------------------------------------------------------------------- A3: flight duty (FDTL), two-pilot crew
# Max flight duty period (min) by the local time the crew reports for duty and the planned landings, in the shape of
# the CAR-7 J III table: a later sign-on and more sectors both shorten the limit. (start, end) are minutes of the day.
FDP_TABLE = (
    ((6 * 60, 13 * 60), {1: 780, 2: 780, 3: 750, 4: 720, 5: 690, 6: 660}),
    ((13 * 60, 18 * 60), {1: 750, 2: 750, 3: 720, 4: 690, 5: 660, 6: 630}),
    ((18 * 60, 30 * 60), {1: 690, 2: 690, 3: 660, 4: 630, 5: 600, 6: 570}),  # 18:00-05:59: night sign-on
)
MAX_LANDINGS = 6
# Window of circadian low, local time. A duty that runs into it has a shorter limit and fewer landings.
WOCL = (2 * 60, 6 * 60)        # 02:00-05:59
WOCL_MAX_FDP = 600             # 10 h
WOCL_MAX_LANDINGS = 2


def fdp_band(report: float | None) -> int:
    """Index into FDP_TABLE for a sign-on time in sim minutes (None = a daytime sign-on)."""
    if report is None:
        return 0
    m = report % 1440
    m = m + 1440 if m < 6 * 60 else m  # 00:00-05:59 belongs to the night band that starts at 18:00
    return next(i for i, ((a, b), _) in enumerate(FDP_TABLE) if a <= m < b)


def max_fdp(landings: int, report: float | None = None) -> int:
    """0 means more landings than the table allows (the crew can't operate them at all)."""
    return FDP_TABLE[fdp_band(report)][1].get(max(1, landings), 0)


def touches_wocl(start: float, end: float) -> bool:
    """True when [start, end) overlaps 02:00-05:59 on the day of operation or the next day (sim minutes)."""
    return any(start < day + WOCL[1] and end > day + WOCL[0] for day in (0, 24 * 60))


# ----------------------------------------------------------------------------- A4: type ratings
TYPE_FAMILY = {"A320": "A320", "A321": "A320", "ATR72": "ATR"}  # a crew rated on one type of a family flies the others

# ----------------------------------------------------------------------------- A10: rail running staff
LOCO_PILOT_MAX_DUTY = 660      # 11 h sign-on to sign-off; beyond this a relief crew must take over
LINE_CLEAR_FORM = "T/369(3b)"  # written authority to pass a failed automatic signal; its number is logged

# ----------------------------------------------------------------------------- S4: two-person approval
SECOND_APPROVAL_COST_INR = 2_00_00_000   # ₹2 crore direct cost
SECOND_APPROVAL_CANCELLATIONS = 10       # flights cancelled by the plan


def needs_second_approval(kpis: dict) -> str | None:
    """Why this plan needs a supervisor's countersignature, or None."""
    if kpis.get("direct_cost", 0) > SECOND_APPROVAL_COST_INR:
        return f"direct cost above ₹{SECOND_APPROVAL_COST_INR // 10**7} crore"
    if kpis.get("cancellations", 0) >= SECOND_APPROVAL_CANCELLATIONS:
        return f"{kpis['cancellations']} cancellations (limit {SECOND_APPROVAL_CANCELLATIONS - 1})"
    return None


# ----------------------------------------------------------------------------- A9: passenger rights (DGCA CAR M-IV)
# Compensation for a cancellation the airline caused, by the block time of the cancelled flight (INR).
CANCEL_COMP = ((60, 5000), (120, 7500), (math.inf, 10000))
# Meals and refreshments are due once the delay passes this many minutes, by block time of the flight.
MEAL_AFTER = ((150, 120), (300, 180), (math.inf, 240))


def cancel_compensation(block: float) -> int:
    return next(amount for upto, amount in CANCEL_COMP if block <= upto)


def meal_after(block: float) -> int:
    return next(after for upto, after in MEAL_AFTER if block <= upto)


# ----------------------------------------------------------------------------- A2: airborne holding and diversion
MAX_AIRBORNE_HOLD = 30         # min of holding fuel planned above reserves; beyond this the flight diverts
DIVERT_TURN = 45               # refuel and paperwork at the alternate before the flight continues

# ----------------------------------------------------------------------------- A7: weather limits
RUNWAY_HEADING = {"DEL": 100, "BOM": 90, "BLR": 90}   # degrees of the runway modelled at each airport
CROSSWIND_LIMIT_KT = 25        # company limit for line operations (gust value)
LVP_VIS_M = 800                # below this, low-visibility procedures: arrival rate cut
LANDING_MINIMA_M = {"DEL": 125, "BOM": 550, "BLR": 300}  # below this no arrivals at all (CAT IIIB / I / II)
LVP_ARR_SPACING = 20           # min between this airline's arrivals under LVP / crosswind restrictions
LVP_DEP_SPACING = 12


def crosswind_kt(speed: float, wind_from: float, runway_heading: float) -> float:
    return abs(speed * math.sin(math.radians((wind_from or 0) - runway_heading)))
