# ==========================================
# scheduler/ai/constraints.py
# ==========================================
import datetime as dt
from typing import Dict, List, Tuple


def hours_between(a: dt.datetime, b: dt.datetime) -> float:
    return (b - a).total_seconds() / 3600.0


def iso_week(d: dt.date) -> Tuple[int, int]:
    iso = d.isocalendar()
    return (iso.year, iso.week)


def normalize_end(day: dt.date, start_t: dt.time, end_t: dt.time) -> Tuple[dt.datetime, dt.datetime]:
    s = dt.datetime.combine(day, start_t)
    e = dt.datetime.combine(day, end_t)
    if e <= s:
        e += dt.timedelta(days=1)
    return s, e


# -------------------------
# HARD constraints
# -------------------------

def hard_no_overlap(existing: List[Tuple[dt.datetime, dt.datetime]], candidate: Tuple[dt.datetime, dt.datetime]) -> bool:
    cs, ce = candidate
    for s, e in existing:
        if not (ce <= s or cs >= e):
            return False
    return True


def hard_daily_max(per_day_hours: Dict[dt.date, float], day: dt.date, add_hours: float, max_daily: float) -> bool:
    return (per_day_hours.get(day, 0.0) + add_hours) <= max_daily + 1e-9


def hard_weekly_max(per_week_hours: Dict[Tuple[int, int], float], day: dt.date, add_hours: float, max_weekly: float) -> bool:
    wk = iso_week(day)
    return (per_week_hours.get(wk, 0.0) + add_hours) <= max_weekly + 1e-9


def hard_max_shifts_per_day(per_day_shifts: Dict[dt.date, int], day: dt.date, max_shifts: int) -> bool:
    return per_day_shifts.get(day, 0) < max_shifts


def hard_min_rest_between_days(
    existing: List[Tuple[dt.datetime, dt.datetime]],
    candidate: Tuple[dt.datetime, dt.datetime],
    min_rest_h: float,
) -> bool:
    cs, ce = candidate
    for s, e in existing:
        if e <= cs:
            if e.date() != cs.date():
                if hours_between(e, cs) < min_rest_h:
                    return False
        if ce <= s:
            if ce.date() != s.date():
                if hours_between(ce, s) < min_rest_h:
                    return False
    return True


# -------------------------
# SOFT penalties
# -------------------------

def penalty_balance(total_hours: float, target_hours: float) -> float:
    if target_hours <= 0:
        return 0.0
    return abs(total_hours - target_hours) * 0.15


def penalty_weekend(day: dt.date, weekend_count: int) -> float:
    return 0.3 * weekend_count if day.isoweekday() in (6, 7) else 0.0


def penalty_night(poste_nom: str, night_streak: int) -> float:
    if "nuit" not in (poste_nom or "").lower():
        return 0.0
    return 2.0 * max(0, night_streak)


def penalty_specialite(required_specs, doctor_spec: str) -> float:
    """
    ✅ MODIF: on baisse fortement la pénalité.
    L'objectif: garder "préférer la bonne spécialité" sans rendre la génération impossible
    quand la base ne match pas parfaitement.
    """
    if not required_specs:
        return 0.0
    if doctor_spec in required_specs:
        return 0.0
    return 1.2  # était 5.0, trop violent


def penalty_unused(total_hours: float) -> float:
    return -6.0 if total_hours <= 0.0 else 0.0


def penalty_night_balance(night_count: int, target: float) -> float:
    return abs(night_count - target) * 1.2


def penalty_weekend_balance(weekend_count: int, target: float) -> float:
    return abs(weekend_count - target) * 0.9