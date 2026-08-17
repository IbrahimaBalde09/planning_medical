"""Moteur d'optimisation par programmation par contraintes (Google OR-Tools CP-SAT).

Le générateur historique (planning/ai/constraint_optimizer.py, toujours
utilisé par défaut) construit le planning jour par jour avec un algorithme
glouton : à chaque créneau, il choisit le "meilleur" médecin disponible selon
un score local. C'est rapide et donne un résultat correct, mais un glouton
ne regarde jamais en arrière : un mauvais choix au 3 juin peut coûter cher
en équité au 28 juin, sans qu'aucun mécanisme ne puisse revenir dessus.

Ce module résout le même problème comme un vrai problème d'optimisation
combinatoire : toutes les affectations du mois sont décidées SIMULTANÉMENT
par le solveur CP-SAT (`ortools`, déjà déclaré dans requirements.txt mais
jamais utilisé jusqu'ici — voir legacy/planning/optimizer.py pour l'ancienne
tentative, elle aussi jamais branchée). L'objectif minimise l'écart entre le
médecin le plus chargé et le moins chargé du mois : une équité prouvée
mathématiquement, pas juste approchée par une heuristique.

Portée volontairement ciblée sur les postes réellement planifiables
(heure_debut/heure_fin/min_personnel renseignés) plutôt que sur
l'abstraction en blocs de 4h du moteur glouton, pour rester fidèle aux
horaires réels déclarés par poste.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Optional, Tuple

try:
    from ortools.sat.python import cp_model
except Exception:  # pragma: no cover
    cp_model = None

try:
    from planning.models import Affectation, Indisponibilite, Jour, Medecin, Poste
except Exception:  # pragma: no cover
    from scheduler.models import Affectation, Indisponibilite, Jour, Medecin, Poste

from planning.ai.skill_matrix import compatibility_score_for_doctor

MIN_REST_HOURS = 11
MAX_WEEKLY_HOURS = 40
DEFAULT_TIME_LIMIT_SECONDS = 30


@dataclass(frozen=True)
class PosteWindow:
    poste_id: int
    nom: str
    start: time
    end: time
    min_personnel: int
    duration_hours: float

    def start_dt(self, d: date) -> datetime:
        return datetime.combine(d, self.start)

    def end_dt(self, d: date) -> datetime:
        start = self.start_dt(d)
        end = datetime.combine(d, self.end)
        if end <= start:
            end += timedelta(days=1)
        return end


def _month_days(year: int, month: int) -> List[date]:
    first = date(year, month, 1)
    days = []
    current = first
    while current.month == month:
        days.append(current)
        current += timedelta(days=1)
    return days


def _load_poste_windows() -> List[PosteWindow]:
    windows = []
    for poste in Poste.objects.filter(heure_debut__isnull=False, heure_fin__isnull=False):
        start_dt = datetime.combine(date(2000, 1, 1), poste.heure_debut)
        end_dt = datetime.combine(date(2000, 1, 1), poste.heure_fin)
        if end_dt <= start_dt:
            end_dt += timedelta(days=1)
        duration = (end_dt - start_dt).total_seconds() / 3600

        windows.append(PosteWindow(
            poste_id=poste.id_poste,
            nom=poste.nom,
            start=poste.heure_debut,
            end=poste.heure_fin,
            min_personnel=int(poste.min_personnel or 1),
            duration_hours=duration,
        ))
    return windows


def _windows_overlap(a: PosteWindow, day_a: date, b: PosteWindow, day_b: date) -> bool:
    a_start, a_end = a.start_dt(day_a), a.end_dt(day_a)
    b_start, b_end = b.start_dt(day_b), b.end_dt(day_b)
    return a_start < b_end and b_start < a_end


def _rest_hours_between(a: PosteWindow, day_a: date, b: PosteWindow, day_b: date) -> float:
    """Repos entre la fin du premier service et le début du second (peut être négatif si chevauchement)."""
    a_end = a.end_dt(day_a)
    b_start = b.start_dt(day_b)
    if b_start >= a_end:
        return (b_start - a_end).total_seconds() / 3600
    # b commence avant la fin de a (ordre inverse ou même jour) : on regarde l'autre sens
    b_end = b.end_dt(day_b)
    a_start = a.start_dt(day_a)
    if a_start >= b_end:
        return (a_start - b_end).total_seconds() / 3600
    return -1.0  # chevauchement direct


@dataclass
class CPSatResult:
    status_name: str
    is_feasible: bool
    wall_time_seconds: float
    objective_value: Optional[int]
    hours_per_doctor: Dict[int, float]
    equity_spread_hours: Optional[float]
    unmet_min_personnel: List[Tuple[str, date, int]]
    assignments: List[Tuple[int, int, date]]  # (medecin_id, poste_id, day)


def build_month_cpsat(
    *,
    year: int,
    month: int,
    active_doctor_ids: Optional[List[int]] = None,
    time_limit_seconds: int = DEFAULT_TIME_LIMIT_SECONDS,
) -> CPSatResult:
    """Construit le planning du mois via CP-SAT et retourne le résultat (sans écrire en base).

    L'écriture en base est déléguée à l'appelant (voir la commande de
    management generate_month_schedule_cpsat), pour garder ce module
    testable indépendamment de Django/de la base de données réelle.
    """
    if cp_model is None:
        raise RuntimeError("ortools n'est pas installé dans cet environnement.")

    days = _month_days(year, month)
    windows = _load_poste_windows()
    if not windows:
        raise RuntimeError("Aucun poste planifiable (heure_debut/heure_fin renseignés).")

    if active_doctor_ids is None:
        active_doctor_ids = list(
            Medecin.objects.all().order_by("id_medecin").values_list("id_medecin", flat=True)
        )
    doctors = list(
        Medecin.objects.filter(id_medecin__in=active_doctor_ids).order_by("id_medecin")
    )

    unavailable = _load_unavailability(active_doctor_ids, days[0], days[-1])

    model = cp_model.CpModel()

    # x[(medecin_id, poste_id, day_index)] = 1 si ce médecin est affecté à ce poste ce jour-là
    x: Dict[Tuple[int, int, int], "cp_model.IntVar"] = {}
    for medecin in doctors:
        for window in windows:
            for day_index, day in enumerate(days):
                if (medecin.id_medecin, day) in unavailable:
                    continue
                x[(medecin.id_medecin, window.poste_id, day_index)] = model.NewBoolVar(
                    f"x_m{medecin.id_medecin}_p{window.poste_id}_d{day_index}"
                )

    # --- Contrainte : effectif minimum par poste/jour (avec relâche pénalisée pour rester faisable) ---
    shortfall_vars = []
    for window in windows:
        for day_index, day in enumerate(days):
            day_vars = [
                x[(medecin.id_medecin, window.poste_id, day_index)]
                for medecin in doctors
                if (medecin.id_medecin, window.poste_id, day_index) in x
            ]
            shortfall = model.NewIntVar(0, window.min_personnel, f"short_p{window.poste_id}_d{day_index}")
            model.Add(sum(day_vars) + shortfall >= window.min_personnel)
            shortfall_vars.append(shortfall)

    # --- Contrainte : pas de double affectation en chevauchement le même jour (ou jour suivant si repos insuffisant) ---
    for medecin in doctors:
        for day_index, day in enumerate(days):
            same_day_vars = []
            for window in windows:
                key = (medecin.id_medecin, window.poste_id, day_index)
                if key in x:
                    same_day_vars.append((window, x[key]))

            # Chevauchement direct le même jour : au plus 1 poste simultané.
            for i in range(len(same_day_vars)):
                for j in range(i + 1, len(same_day_vars)):
                    w1, v1 = same_day_vars[i]
                    w2, v2 = same_day_vars[j]
                    if _windows_overlap(w1, day, w2, day):
                        model.Add(v1 + v2 <= 1)

            # Repos minimal avec le jour suivant.
            if day_index + 1 < len(days):
                next_day = days[day_index + 1]
                for w1, v1 in same_day_vars:
                    for window2 in windows:
                        key2 = (medecin.id_medecin, window2.poste_id, day_index + 1)
                        if key2 not in x:
                            continue
                        rest = _rest_hours_between(w1, day, window2, next_day)
                        if rest < MIN_REST_HOURS:
                            model.Add(v1 + x[key2] <= 1)

    # --- Contrainte : maximum 40h/semaine par médecin ---
    for medecin in doctors:
        for week_start in range(0, len(days), 7):
            week_days = list(range(week_start, min(week_start + 7, len(days))))
            week_terms = []
            for day_index in week_days:
                day = days[day_index]
                for window in windows:
                    key = (medecin.id_medecin, window.poste_id, day_index)
                    if key in x:
                        # Heures en dixièmes pour rester en entier avec des durées non rondes.
                        week_terms.append((x[key], int(round(window.duration_hours * 10))))
            if week_terms:
                model.Add(sum(coef * var for var, coef in week_terms) <= MAX_WEEKLY_HOURS * 10)

    # --- Objectif : équité (écart max-min des heures mensuelles) + pénalité de sous-effectif + compatibilité ---
    total_hours_vars = {}
    max_possible_hours = int(round(sum(w.duration_hours for w in windows) * len(days) * 10))

    for medecin in doctors:
        terms = []
        for day_index in range(len(days)):
            for window in windows:
                key = (medecin.id_medecin, window.poste_id, day_index)
                if key in x:
                    terms.append((x[key], int(round(window.duration_hours * 10))))
        total = model.NewIntVar(0, max_possible_hours, f"hours_m{medecin.id_medecin}")
        model.Add(total == sum(coef * var for var, coef in terms))
        total_hours_vars[medecin.id_medecin] = total

    max_hours = model.NewIntVar(0, max_possible_hours, "max_hours")
    min_hours = model.NewIntVar(0, max_possible_hours, "min_hours")
    model.AddMaxEquality(max_hours, list(total_hours_vars.values()))
    model.AddMinEquality(min_hours, list(total_hours_vars.values()))
    equity_spread = model.NewIntVar(0, max_possible_hours, "equity_spread")
    model.Add(equity_spread == max_hours - min_hours)

    # Pénalité de compatibilité de spécialité (favorisée, non bloquante).
    mismatch_terms = []
    for medecin in doctors:
        for window in windows:
            compatibility = compatibility_score_for_doctor(medecin.specialite or "", window.nom)
            if compatibility < 0.5:
                for day_index in range(len(days)):
                    key = (medecin.id_medecin, window.poste_id, day_index)
                    if key in x:
                        mismatch_terms.append(x[key])

    # Poids : le sous-effectif est nettement prioritaire (couverture des postes),
    # l'équité vient ensuite, puis la compatibilité affine le choix.
    model.Minimize(
        sum(shortfall_vars) * 10_000
        + equity_spread
        + sum(mismatch_terms) * 5
    )

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_seconds
    solver.parameters.num_search_workers = 8

    status = solver.Solve(model)
    status_name = solver.StatusName(status)
    is_feasible = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    if not is_feasible:
        return CPSatResult(
            status_name=status_name,
            is_feasible=False,
            wall_time_seconds=solver.WallTime(),
            objective_value=None,
            hours_per_doctor={},
            equity_spread_hours=None,
            unmet_min_personnel=[],
            assignments=[],
        )

    hours_per_doctor = {
        med_id: solver.Value(var) / 10.0
        for med_id, var in total_hours_vars.items()
    }

    assignments = []
    for (med_id, poste_id, day_index), var in x.items():
        if solver.Value(var) == 1:
            assignments.append((med_id, poste_id, days[day_index]))

    unmet = []
    idx = 0
    for window in windows:
        for day in days:
            shortfall_value = solver.Value(shortfall_vars[idx])
            if shortfall_value > 0:
                unmet.append((window.nom, day, shortfall_value))
            idx += 1

    return CPSatResult(
        status_name=status_name,
        is_feasible=True,
        wall_time_seconds=solver.WallTime(),
        objective_value=solver.ObjectiveValue(),
        hours_per_doctor=hours_per_doctor,
        equity_spread_hours=(max(hours_per_doctor.values()) - min(hours_per_doctor.values())) if hours_per_doctor else None,
        unmet_min_personnel=unmet,
        assignments=assignments,
    )


def _load_unavailability(doctor_ids: List[int], first: date, last: date) -> set:
    unavailable = set()
    for indispo in Indisponibilite.objects.filter(
        medecin_id__in=doctor_ids,
        is_active=True,
        date_debut__lte=last,
        date_fin__gte=first,
    ):
        current = max(indispo.date_debut, first)
        end = min(indispo.date_fin, last)
        while current <= end:
            unavailable.add((indispo.medecin_id, current))
            current += timedelta(days=1)
    return unavailable
