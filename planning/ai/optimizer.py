from dataclasses import dataclass
from datetime import date, timedelta
from collections import defaultdict
from typing import List, Dict, Tuple, Optional


@dataclass(frozen=True)
class Worker:
    id: int
    name: str
    # indispos: set de dates ISO "YYYY-MM-DD"
    unavailable: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Slot:
    day: date
    start: str  # "10:00"
    end: str    # "10:30"
    kind: str   # "checkup" | "lab" | "emergency"


@dataclass
class Assignment:
    slot: Slot
    worker_id: int


def generate_month_slots(year: int, month: int) -> List[Slot]:
    # Exemple: 2 slots/jour en semaine
    first = date(year, month, 1)
    # dernier jour du mois
    next_month = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    last = next_month - timedelta(days=1)

    slots: List[Slot] = []
    d = first
    while d <= last:
        if d.weekday() < 5:  # Lun-Ven
            slots.append(Slot(day=d, start="10:00", end="10:30", kind="checkup"))
            slots.append(Slot(day=d, start="14:00", end="14:30", kind="lab"))
        d += timedelta(days=1)
    return slots


def auto_assign(
    workers: List[Worker],
    slots: List[Slot],
    max_per_day: int = 2,
    max_per_month: int = 40,
) -> List[Assignment]:
    # charge
    per_day: Dict[Tuple[int, str], int] = defaultdict(int)      # (worker_id, "YYYY-MM-DD") -> count
    per_month: Dict[int, int] = defaultdict(int)               # worker_id -> count
    assignments: List[Assignment] = []

    # trier slots (optionnel)
    slots_sorted = sorted(slots, key=lambda s: (s.day, s.start))

    for slot in slots_sorted:
        day_key = slot.day.isoformat()

        # candidates valides
        candidates = []
        for w in workers:
            if day_key in w.unavailable:
                continue
            if per_day[(w.id, day_key)] >= max_per_day:
                continue
            if per_month[w.id] >= max_per_month:
                continue
            candidates.append(w)

        if not candidates:
            # aucun worker dispo → on skip (ou tu peux créer un "unassigned")
            continue

        # choisir le worker le moins chargé (mois puis jour)
        candidates.sort(key=lambda w: (per_month[w.id], per_day[(w.id, day_key)]))
        chosen = candidates[0]

        assignments.append(Assignment(slot=slot, worker_id=chosen.id))
        per_day[(chosen.id, day_key)] += 1
        per_month[chosen.id] += 1

    return assignments