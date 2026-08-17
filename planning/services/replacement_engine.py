from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from django.db import transaction
from django.db.models import Q

from planning.models import Affectation, Indisponibilite, Medecin, PlanningLog

try:
    from planning.ai.skill_matrix import (
        compatibility_score_for_doctor,
        doctor_groups,
        required_groups_for_poste,
    )
except Exception:
    compatibility_score_for_doctor = None
    doctor_groups = None
    required_groups_for_poste = None

try:
    from planning.ai.history_predictor import load_model as _load_ai_model
    from planning.ai.history_predictor import predict_score as _ai_predict_score
except Exception:
    _load_ai_model = None
    _ai_predict_score = None

_AI_MODEL_CACHE: object | None = None
_AI_MODEL_UNAVAILABLE = False


def _get_replacement_ai_model():
    """Modèle IA partagé avec le scoring d'affectation initiale (history_predictor).

    Unifie les deux systèmes de score du projet : auparavant, le score de
    remplacement (cette fonction) et le score d'affectation initiale
    (planning/ai/history_predictor.predict_score, utilisé par le générateur
    de planning) étaient deux formules indépendantes et incohérentes. La
    recommandation de remplaçant s'appuie désormais sur le même modèle
    RandomForest de risque de perturbation.
    """
    global _AI_MODEL_CACHE, _AI_MODEL_UNAVAILABLE

    if _AI_MODEL_UNAVAILABLE or _load_ai_model is None:
        return None

    if _AI_MODEL_CACHE is not None:
        return _AI_MODEL_CACHE

    try:
        _AI_MODEL_CACHE = _load_ai_model()
    except Exception:
        _AI_MODEL_UNAVAILABLE = True
        return None

    return _AI_MODEL_CACHE


MIN_REST_HOURS = 11
MAX_WEEKLY_HOURS = 48
AUTO_REPLACEMENT_STATUS = "REMPLACEMENT"
REPLAN_STATUS = "A_REPLANIFIER"


SPECIALTY_RULES: Dict[str, Tuple[str, ...]] = {
    "urgence": ("urgentiste", "urgence", "réanimateur", "reanimateur", "anesth"),
    "urgences": ("urgentiste", "urgence", "réanimateur", "reanimateur", "anesth"),
    "bloc": ("chir", "chirurgien", "anesth", "anesthésiste", "anesthesiste"),
    "opératoire": ("chir", "chirurgien", "anesth", "anesthésiste", "anesthesiste"),
    "operatoire": ("chir", "chirurgien", "anesth", "anesthésiste", "anesthesiste"),
    "chir": ("chir", "chirurgien", "anesth", "anesthésiste", "anesthesiste"),
    "réanimation": ("réanimateur", "reanimateur", "anesth", "urgentiste"),
    "reanimation": ("réanimateur", "reanimateur", "anesth", "urgentiste"),
    "soins intensifs": ("réanimateur", "reanimateur", "anesth", "urgentiste"),
    "cardio": ("cardio", "cardiologue", "cardiologie"),
    "pédiatr": ("pediatr", "pédiatr", "pediatre", "pédiatre"),
    "pediatr": ("pediatr", "pédiatr", "pediatre", "pédiatre"),
    "radio": ("radio", "radiologue", "radiologie"),
    "neuro": ("neuro", "neurologue", "neurologie"),
    "pneumo": ("pneumo", "pneumologue", "pneumologie"),
    "traumato": ("traumato", "traumatologue", "traumatologie", "urgentiste"),
}


@dataclass
class ConstraintCheck:
    ok: bool
    reason: str = ""


@dataclass
class ReplacementCandidate:
    medecin: Medecin
    score: float
    score_percent: float
    compatibility_score: float
    compatibility_percent: float
    ai_score_percent: float
    compatible_specialite: bool
    workload_hours_week: int
    total_month_affectations: int
    night_count_month: int
    weekend_count_month: int
    reasons: List[str]


def safe_text(value) -> str:
    return str(value or "").strip().lower()


def full_name(medecin: Medecin) -> str:
    return f"{medecin.nom or ''} {medecin.prenom or ''}".strip()


def interval_for_affectation(affectation: Affectation) -> Tuple[dt.datetime, dt.datetime]:
    day = affectation.id_jour.date
    start_time = affectation.heure_debut_effective
    end_time = affectation.heure_fin_effective

    if not day or not start_time or not end_time:
        raise ValueError("Affectation incomplète : date ou horaires manquants.")

    start = dt.datetime.combine(day, start_time)
    end = dt.datetime.combine(day, end_time)

    if end <= start:
        end += dt.timedelta(days=1)

    return start, end


def intervals_overlap(start1: dt.datetime, end1: dt.datetime, start2: dt.datetime, end2: dt.datetime) -> bool:
    return start1 < end2 and start2 < end1


def _active_indisponibilite_qs(medecin: Medecin, target_date: dt.date, excluded_indisponibilite_id=None):
    qs = Indisponibilite.objects.filter(
        medecin=medecin,
        date_debut__lte=target_date,
        date_fin__gte=target_date,
    )

    if hasattr(Indisponibilite, "is_active"):
        qs = qs.filter(is_active=True)

    if excluded_indisponibilite_id:
        qs = qs.exclude(pk=excluded_indisponibilite_id)

    return qs


def has_active_indisponibilite(medecin: Medecin, target_date: dt.date, excluded_indisponibilite_id=None) -> bool:
    return _active_indisponibilite_qs(medecin, target_date, excluded_indisponibilite_id).exists()


def has_overlapping_affectation(medecin: Medecin, affectation: Affectation) -> bool:
    target_start, target_end = interval_for_affectation(affectation)

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_poste", "id_medecin")
        .filter(id_medecin=medecin)
        .exclude(id_affectation=affectation.id_affectation)
    )

    start_window = target_start.date() - dt.timedelta(days=1)
    end_window = target_end.date() + dt.timedelta(days=1)
    qs = qs.filter(id_jour__date__gte=start_window, id_jour__date__lte=end_window)

    for existing in qs:
        try:
            existing_start, existing_end = interval_for_affectation(existing)
        except Exception:
            continue

        if intervals_overlap(existing_start, existing_end, target_start, target_end):
            return True

    return False


def respects_min_rest(medecin: Medecin, affectation: Affectation, min_rest_hours: int = MIN_REST_HOURS) -> ConstraintCheck:
    target_start, target_end = interval_for_affectation(affectation)
    rest_delta = dt.timedelta(hours=min_rest_hours)

    qs = (
        Affectation.objects
        .select_related("id_jour")
        .filter(id_medecin=medecin)
        .exclude(id_affectation=affectation.id_affectation)
        .filter(
            id_jour__date__gte=target_start.date() - dt.timedelta(days=2),
            id_jour__date__lte=target_end.date() + dt.timedelta(days=2),
        )
    )

    for existing in qs:
        try:
            existing_start, existing_end = interval_for_affectation(existing)
        except Exception:
            continue

        if intervals_overlap(existing_start, existing_end, target_start, target_end):
            return ConstraintCheck(False, "Chevauchement avec un autre créneau")

        if existing_end <= target_start and target_start - existing_end < rest_delta:
            return ConstraintCheck(False, f"Repos minimum {min_rest_hours}h non respecté")

        if target_end <= existing_start and existing_start - target_end < rest_delta:
            return ConstraintCheck(False, f"Repos minimum {min_rest_hours}h non respecté")

    return ConstraintCheck(True, "Repos légal respecté")


def week_key(target_date: dt.date) -> Tuple[int, int]:
    iso = target_date.isocalendar()
    return iso.year, iso.week


def hours_between(start: dt.datetime, end: dt.datetime) -> int:
    return int((end - start).total_seconds() // 3600)


def weekly_hours(medecin: Medecin, target_date: dt.date, excluded_affectation_id=None) -> int:
    year, week = week_key(target_date)
    start_week = dt.date.fromisocalendar(year, week, 1)
    end_week = start_week + dt.timedelta(days=6)

    qs = (
        Affectation.objects
        .select_related("id_jour")
        .filter(
            id_medecin=medecin,
            id_jour__date__gte=start_week,
            id_jour__date__lte=end_week,
        )
    )

    if excluded_affectation_id:
        qs = qs.exclude(id_affectation=excluded_affectation_id)

    total = 0
    for aff in qs:
        try:
            start, end = interval_for_affectation(aff)
            total += max(1, hours_between(start, end))
        except Exception:
            continue

    return total


def respects_weekly_limit(
    medecin: Medecin,
    affectation: Affectation,
    max_weekly_hours: int = MAX_WEEKLY_HOURS,
) -> ConstraintCheck:
    target_start, target_end = interval_for_affectation(affectation)
    added_hours = max(1, hours_between(target_start, target_end))
    current = weekly_hours(medecin, affectation.id_jour.date, excluded_affectation_id=affectation.id_affectation)

    if current + added_hours > max_weekly_hours:
        return ConstraintCheck(False, f"Limite hebdomadaire dépassée ({current + added_hours}h/{max_weekly_hours}h)")

    return ConstraintCheck(True, f"Charge hebdomadaire OK ({current + added_hours}h/{max_weekly_hours}h)")


def required_specialty_tokens(poste_name: str) -> Tuple[str, ...]:
    text = safe_text(poste_name)
    for keyword, tokens in SPECIALTY_RULES.items():
        if keyword in text:
            return tokens
    return tuple()


def local_specialty_compatibility(specialite: str, poste_name: str) -> float:
    spec = safe_text(specialite)
    poste = safe_text(poste_name)

    if not poste:
        return 0.50

    tokens = required_specialty_tokens(poste)
    if not tokens:
        return 0.70

    if any(safe_text(token) in spec for token in tokens):
        return 1.0

    if "général" in spec or "general" in spec:
        return 0.55

    return 0.0


def specialty_compatibility(medecin: Medecin, affectation: Affectation) -> float:
    specialite = getattr(medecin, "specialite", "") or ""
    poste_name = affectation.id_poste.nom if affectation.id_poste else ""

    if compatibility_score_for_doctor is not None:
        try:
            return float(compatibility_score_for_doctor(specialite, poste_name))
        except Exception:
            pass

    return local_specialty_compatibility(specialite, poste_name)


def is_specialty_compatible(medecin: Medecin, affectation: Affectation) -> bool:
    return specialty_compatibility(medecin, affectation) >= 0.75


def month_stats(medecin: Medecin, target_date: dt.date) -> Dict[str, int]:
    start_month = target_date.replace(day=1)
    next_month = (start_month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)

    qs = (
        Affectation.objects
        .select_related("id_jour", "id_poste")
        .filter(id_medecin=medecin, id_jour__date__gte=start_month, id_jour__date__lt=next_month)
    )

    total_slots = 0
    total_hours = 0
    work_days = set()
    nights = 0
    weekends = 0

    for aff in qs:
        try:
            start, end = interval_for_affectation(aff)
            duration = max(1, hours_between(start, end))
        except Exception:
            duration = 4

        total_slots += 1
        total_hours += duration
        d = aff.id_jour.date
        work_days.add(d)

        if d.weekday() >= 5:
            weekends += 1

        start_hour = aff.heure_debut_effective.hour if aff.heure_debut_effective else 0
        poste_name = safe_text(aff.id_poste.nom if aff.id_poste else "")
        if start_hour >= 20 or start_hour < 8 or "nuit" in poste_name:
            nights += 1

    return {
        "total": total_slots,
        "hours": total_hours,
        "work_days": len(work_days),
        "nights": nights,
        "weekends": weekends,
    }


def candidate_score(medecin: Medecin, affectation: Affectation) -> ReplacementCandidate:
    target_date = affectation.id_jour.date
    comp = specialty_compatibility(medecin, affectation)
    week_hours = weekly_hours(medecin, target_date, excluded_affectation_id=affectation.id_affectation)
    stats = month_stats(medecin, target_date)

    reasons: List[str] = []

    # Composante principale : même modèle IA que pour l'affectation initiale
    # (planning/ai/history_predictor.predict_score), pas une formule à part.
    # Il combine la compatibilité de spécialité et le risque de perturbation
    # appris sur l'historique réel. Si le modèle est indisponible, on retombe
    # sur la seule compatibilité métier (comportement de l'ancienne version).
    ai_model = _get_replacement_ai_model()
    if ai_model is not None and _ai_predict_score is not None:
        try:
            unified_score = float(
                _ai_predict_score(ai_model, medecin, affectation.id_poste, target_date)
            )
        except Exception:
            unified_score = comp
    else:
        unified_score = comp

    score = 0.0
    score += unified_score * 55.0

    workload_part = max(0.0, 20.0 - (week_hours / MAX_WEEKLY_HOURS) * 20.0)
    score += workload_part

    # Equité : on favorise le médecin qui a le moins d'heures et de jours travaillés sur le mois.
    fairness_part = max(0.0, 15.0 - (stats.get("hours", 0) / 8.0) * 1.2 - stats.get("work_days", 0) * 0.4)
    score += fairness_part

    night_part = max(0.0, 5.0 - stats["nights"] * 0.8)
    weekend_part = max(0.0, 5.0 - stats["weekends"] * 0.8)
    score += night_part + weekend_part

    score = max(0.0, min(100.0, score))

    if comp >= 0.95:
        reasons.append("Spécialité fortement compatible")
    elif comp >= 0.75:
        reasons.append("Spécialité compatible")
    elif comp > 0:
        reasons.append("Compatibilité partielle")

    if ai_model is not None:
        reasons.append(f"Score IA de fiabilité (compatibilité + stabilité apprise) : {round(unified_score * 100, 1)}%")

    reasons.append(f"Charge semaine : {week_hours}h/{MAX_WEEKLY_HOURS}h")
    reasons.append(f"Mois : {stats.get('hours', 0)}h / {stats.get('work_days', 0)} jour(s) travaillé(s)")

    return ReplacementCandidate(
        medecin=medecin,
        score=round(score / 100.0, 4),
        score_percent=round(score, 1),
        compatibility_score=round(comp, 4),
        compatibility_percent=round(comp * 100, 1),
        ai_score_percent=round(unified_score * 100, 1),
        compatible_specialite=comp >= 0.75,
        workload_hours_week=week_hours,
        total_month_affectations=stats["total"],
        night_count_month=stats["nights"],
        weekend_count_month=stats["weekends"],
        reasons=reasons,
    )


def validate_replacement(
    *,
    affectation: Affectation,
    replacement: Medecin,
    excluded_indisponibilite_id=None,
) -> ConstraintCheck:
    if affectation.id_medecin_id == replacement.id_medecin:
        return ConstraintCheck(False, "Le médecin est déjà affecté à ce créneau")

    target_date = affectation.id_jour.date

    if has_active_indisponibilite(replacement, target_date, excluded_indisponibilite_id=excluded_indisponibilite_id):
        return ConstraintCheck(False, "Médecin indisponible à cette date")

    if has_overlapping_affectation(replacement, affectation):
        return ConstraintCheck(False, "Médecin déjà affecté sur un créneau incompatible")

    rest = respects_min_rest(replacement, affectation)
    if not rest.ok:
        return rest

    weekly = respects_weekly_limit(replacement, affectation)
    if not weekly.ok:
        return weekly

    if not is_specialty_compatible(replacement, affectation):
        return ConstraintCheck(False, "Spécialité incompatible avec le poste")

    return ConstraintCheck(True, "Remplacement valide")


def get_impacted_affectations(indisponibilite: Indisponibilite):
    return (
        Affectation.objects
        .select_related("id_jour", "id_poste", "id_medecin")
        .filter(
            id_medecin=indisponibilite.medecin,
            id_jour__date__gte=indisponibilite.date_debut,
            id_jour__date__lte=indisponibilite.date_fin,
        )
        .order_by("id_jour__date", "heure_debut_effective", "heure_fin_effective", "id_poste__nom")
    )


def get_replacement_candidates(
    affectation: Affectation,
    *,
    source_medecin: Optional[Medecin] = None,
    excluded_indisponibilite_id=None,
    limit: Optional[int] = None,
) -> List[ReplacementCandidate]:
    source_medecin = source_medecin or affectation.id_medecin
    rows: List[ReplacementCandidate] = []

    medecins = Medecin.objects.all().order_by("nom", "prenom")

    for medecin in medecins:
        if source_medecin and medecin.id_medecin == source_medecin.id_medecin:
            continue

        validation = validate_replacement(
            affectation=affectation,
            replacement=medecin,
            excluded_indisponibilite_id=excluded_indisponibilite_id,
        )

        if not validation.ok:
            continue

        rows.append(candidate_score(medecin, affectation))

    rows.sort(
        key=lambda row: (
            -row.score_percent,
            -row.compatibility_percent,
            row.workload_hours_week,
            row.total_month_affectations,
            safe_text(row.medecin.nom),
            safe_text(row.medecin.prenom),
        )
    )

    if limit is not None:
        return rows[:limit]

    return rows


def build_replacement_context(indisponibilite: Indisponibilite):
    impacted_rows = []
    total_candidates = 0

    for affectation in get_impacted_affectations(indisponibilite):
        candidates = get_replacement_candidates(
            affectation,
            source_medecin=indisponibilite.medecin,
            excluded_indisponibilite_id=indisponibilite.pk,
            limit=8,
        )
        total_candidates += len(candidates)
        impacted_rows.append({
            "affectation": affectation,
            "candidates": candidates,
            "candidates_count": len(candidates),
        })

    return {
        "impacted_rows": impacted_rows,
        "impacted_count": len(impacted_rows),
        "total_candidates": total_candidates,
    }


@transaction.atomic
def perform_replacement(
    *,
    affectation: Affectation,
    replacement: Medecin,
    actor_user=None,
    create_log=True,
):
    validation = validate_replacement(affectation=affectation, replacement=replacement)
    if not validation.ok:
        raise ValueError(validation.reason)

    original = affectation.id_medecin
    before = {
        "id_affectation": affectation.id_affectation,
        "id_medecin": original.id_medecin if original else None,
        "statut": affectation.statut,
    }

    affectation.id_medecin = replacement
    affectation.statut = AUTO_REPLACEMENT_STATUS
    affectation.save(update_fields=["id_medecin", "statut"])

    if create_log:
        try:
            PlanningLog.objects.create(
                actor_user=actor_user if getattr(actor_user, "is_authenticated", False) else None,
                medecin=replacement,
                action="AFFECTATION_STATUS",
                target_type="Affectation",
                target_id=affectation.id_affectation,
                description=(
                    f"Remplacement intelligent : Dr {full_name(original)} remplacé par "
                    f"Dr {full_name(replacement)} sur l'affectation #{affectation.id_affectation}."
                ),
                before_data=before,
                after_data={
                    "id_affectation": affectation.id_affectation,
                    "id_medecin": replacement.id_medecin,
                    "statut": affectation.statut,
                },
            )
        except Exception:
            pass

    return affectation
