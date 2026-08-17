from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from typing import Dict, List, Tuple, Set

from ortools.sat.python import cp_model


# -----------------------------
# Helpers temps
# -----------------------------
def time_to_minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def minutes_to_time(m: int) -> time:
    m = m % (24 * 60)
    return time(m // 60, m % 60)


def duration_minutes(start: time, end: time) -> int:
    s = time_to_minutes(start)
    e = time_to_minutes(end)
    # gestion passage minuit
    if e <= s:
        e += 24 * 60
    return e - s


def split_into_4h_slots(start: time, end: time) -> List[Tuple[time, time]]:
    """
    Découpe un poste en slots de 4h (240min).
    Si la durée n'est pas multiple de 4h, on ne prend que des blocs complets de 4h.
    (Tu peux changer cette règle si tu veux gérer 6h -> 3h+3h etc.)
    """
    slots = []
    s = time_to_minutes(start)
    e = time_to_minutes(end)
    if e <= s:
        e += 24 * 60

    cur = s
    while cur + 240 <= e:
        slots.append((minutes_to_time(cur), minutes_to_time(cur + 240)))
        cur += 240
    return slots


# -----------------------------
# Données
# -----------------------------
@dataclass(frozen=True)
class Doctor:
    id: int
    nom: str
    prenom: str
    competences: Set[int]  # ids competence


@dataclass(frozen=True)
class Day:
    id: int
    d: date
    type_jour: str  # Ouvré/Week-end/Férié


@dataclass(frozen=True)
class Post:
    id: int
    nom: str
    start: time
    end: time
    min_personnel: int
    max_personnel: int
    competences_requises: Set[int]
    is_night: bool


@dataclass(frozen=True)
class Slot:
    """
    Un créneau de 4h.
    """
    day_id: int
    day_date: date
    post_id: int
    post_name: str
    start: time
    end: time
    is_night: bool
    competences_requises: Set[int]


# -----------------------------
# Modèle CP-SAT (IA/Optimisation)
# -----------------------------
def build_slots(days: List[Day], posts: List[Post]) -> List[Slot]:
    slots: List[Slot] = []
    for day in days:
        for p in posts:
            for (s, e) in split_into_4h_slots(p.start, p.end):
                slots.append(
                    Slot(
                        day_id=day.id,
                        day_date=day.d,
                        post_id=p.id,
                        post_name=p.nom,
                        start=s,
                        end=e,
                        is_night=p.is_night,
                        competences_requises=p.competences_requises,
                    )
                )
    return slots


def optimize_schedule(
    doctors: List[Doctor],
    days: List[Day],
    posts: List[Post],
    rest_hours_min: int = 11,
    max_hours_week: int = 48,
    max_consecutive_nights: int = 3,
) -> Dict[Tuple[int, int], List[Slot]]:
    """
    Retour:
      mapping (doctor_id, day_id) -> liste de Slots (normalement 2 slots de 4h)
    """
    model = cp_model.CpModel()

    slots = build_slots(days, posts)
    D = [doc.id for doc in doctors]
    S = list(range(len(slots)))

    doctor_by_id = {d.id: d for d in doctors}

    # x[d, s] = 1 si doctor d prend le slot s
    x: Dict[Tuple[int, int], cp_model.IntVar] = {}
    for d in D:
        for s in S:
            slot = slots[s]
            doc = doctor_by_id[d]

            # contrainte compétences: le médecin doit avoir toutes les compétences requises
            if not slot.competences_requises.issubset(doc.competences):
                continue

            x[(d, s)] = model.NewBoolVar(f"x_d{d}_s{s}")

    # ---- 1) 2 slots (4h*2) par médecin et par jour (si possible)
    # => 2 slots = 8h
    for d in D:
        for day in days:
            relevant = [x[(d, s)] for s in S if (d, s) in x and slots[s].day_id == day.id]
            # Si tu veux rendre ça "obligatoire": == 2
            # Ici: on met "au moins 0" et "au plus 2" puis on pousse vers 2 via l'objectif.
            model.Add(sum(relevant) <= 2)

    # ---- 2) Couverture des slots (min_personnel / max_personnel)
    # On calcule pour chaque slot une cible de personnel.
    # Ici: on force "min_personnel" par slot pour simplifier.
    # (Tu peux répartir différemment selon le poste)
    for s in S:
        slot = slots[s]
        post = next(p for p in posts if p.id == slot.post_id)

        assigned = [x[(d, s)] for d in D if (d, s) in x]
        model.Add(sum(assigned) >= post.min_personnel)
        model.Add(sum(assigned) <= post.max_personnel)

    # ---- 3) Repos minimum entre deux slots (11h)
    # On interdit deux slots trop proches pour un même médecin.
    rest_min = rest_hours_min * 60

    def slot_end_datetime(slot: Slot) -> datetime:
        start_dt = datetime.combine(slot.day_date, slot.start)
        end_dt = datetime.combine(slot.day_date, slot.end)
        if time_to_minutes(slot.end) <= time_to_minutes(slot.start):
            end_dt += timedelta(days=1)
        return end_dt

    def slot_start_datetime(slot: Slot) -> datetime:
        return datetime.combine(slot.day_date, slot.start)

    for d in D:
        for s1 in S:
            for s2 in S:
                if s1 >= s2:
                    continue
                if (d, s1) not in x or (d, s2) not in x:
                    continue
                a = slots[s1]
                b = slots[s2]

                # si b commence trop tôt après fin de a (ou inversement)
                a_end = slot_end_datetime(a)
                b_start = slot_start_datetime(b)
                b_end = slot_end_datetime(b)
                a_start = slot_start_datetime(a)

                if 0 <= (b_start - a_end).total_seconds() / 60 < rest_min:
                    model.Add(x[(d, s1)] + x[(d, s2)] <= 1)

                if 0 <= (a_start - b_end).total_seconds() / 60 < rest_min:
                    model.Add(x[(d, s1)] + x[(d, s2)] <= 1)

    # ---- 4) Max 48h/semaine
    # Chaque slot = 4h => 4 heures
    # On calcule par semaine ISO (année, semaine)
    day_week = {(day.id): day.d.isocalendar()[:2] for day in days}  # (year, week)
    weeks = sorted(set(day_week.values()))

    for d in D:
        for (wy, ww) in weeks:
            slots_in_week = []
            for s in S:
                if (d, s) not in x:
                    continue
                slot = slots[s]
                # trouver day_id -> semaine
                if day_week[slot.day_id] == (wy, ww):
                    slots_in_week.append(x[(d, s)])
            # 48h => 12 slots max (12*4h=48)
            model.Add(sum(slots_in_week) <= max_hours_week // 4)

    # ---- 5) Max nuits consécutives
    # On considère "slot nuit" => si le médecin fait >=1 slot nuit sur le jour => nuit travaillée.
    # puis on limite les séquences.
    # (simple: on limite les nuits par jour, puis on contrôle consécutivité)
    night_work: Dict[Tuple[int, int], cp_model.IntVar] = {}  # (d, day_id)
    for d in D:
        for day in days:
            night_slots = [x[(d, s)] for s in S if (d, s) in x and slots[s].day_id == day.id and slots[s].is_night]
            v = model.NewBoolVar(f"night_d{d}_day{day.id}")
            if night_slots:
                model.AddMaxEquality(v, night_slots)
            else:
                model.Add(v == 0)
            night_work[(d, day.id)] = v

    # consécutivité (sur jours triés)
    days_sorted = sorted(days, key=lambda dd: dd.d)
    for d in D:
        for i in range(len(days_sorted) - max_consecutive_nights):
            window = days_sorted[i:i + max_consecutive_nights + 1]
            model.Add(sum(night_work[(d, day.id)] for day in window) <= max_consecutive_nights)

    # ---- Objectif: maximiser le nombre total de slots affectés
    # + équilibrer la charge (minimiser écart)
    total_assigned = sum(x.values())

    # Equité: on pénalise l'écart à la moyenne
    loads = {}
    for d in D:
        loads[d] = model.NewIntVar(0, 9999, f"load_{d}")
        model.Add(loads[d] == sum(x[(d, s)] for s in S if (d, s) in x))

    max_load = model.NewIntVar(0, 9999, "max_load")
    min_load = model.NewIntVar(0, 9999, "min_load")
    model.AddMaxEquality(max_load, [loads[d] for d in D])
    model.AddMinEquality(min_load, [loads[d] for d in D])

    # objectif: priorité à remplir + ensuite équilibrer
    model.Maximize(total_assigned * 1000 - (max_load - min_load) * 10)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 15.0
    solver.parameters.num_search_workers = 8

    status = solver.Solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError("Aucune solution trouvée avec ces contraintes (trop strictes).")

    # Construction résultat
    result: Dict[Tuple[int, int], List[Slot]] = {}
    for d in D:
        for day in days:
            chosen = []
            for s in S:
                if (d, s) in x and solver.Value(x[(d, s)]) == 1 and slots[s].day_id == day.id:
                    chosen.append(slots[s])
            chosen.sort(key=lambda sl: time_to_minutes(sl.start))
            result[(d, day.id)] = chosen

    return result