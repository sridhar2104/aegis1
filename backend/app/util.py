import math
import random
import string
import time
import uuid


def hhmm(m) -> str:
    """Minutes-since-midnight of the ops day -> 'HH:MM' (with +1 for next day)."""
    if m is None:
        return "--:--"
    m = int(round(m))
    day, r = divmod(m, 1440)
    s = f"{r // 60:02d}:{r % 60:02d}"
    return s + (f"+{day}" if day >= 1 else "")


def parse_hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def new_id(prefix: str, n: int = 6) -> str:
    """Short readable ids. Use a larger n for high volume records (thousands per event) to avoid collisions."""
    return f"{prefix}-{uuid.uuid4().hex[:n].upper()}"


def pnr(rng: random.Random) -> str:
    alphabet = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"
    return "".join(rng.choice(alphabet) for _ in range(6))


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def now_ts() -> float:
    return time.time()


def inr(x: float) -> str:
    """Indian-style money formatting with lakh/crore shorthand."""
    x = float(x)
    sign = "-" if x < 0 else ""
    x = abs(x)
    if x >= 1e7:
        return f"{sign}₹{x / 1e7:.2f} Cr"
    if x >= 1e5:
        return f"{sign}₹{x / 1e5:.2f} L"
    return f"{sign}₹{x:,.0f}"


def clamp(x, lo, hi):
    return max(lo, min(hi, x))
