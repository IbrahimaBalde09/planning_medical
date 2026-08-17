"""Apprentissage des préférences implicites des médecins.

Complète les préférences déclarées (formulaire) par un signal appris : si
un médecin déclare systématiquement une indisponibilité juste avant ou
pendant des créneaux de nuit/week-end auxquels il est affecté, c'est un
signal d'aversion réel — même s'il n'a jamais rempli le formulaire de
préférences. Utilisé en complément (jamais en remplacement) du champ
déclaratif, via MedecinPreference.effective_night_aversion /
effective_weekend_aversion.

Le score appris est volontairement pondéré par un niveau de confiance
(learned_confidence) proportionnel au volume d'historique disponible : un
médecin récemment arrivé, avec 2 affectations connues, ne doit pas se voir
attribuer une aversion forte sur la base d'un seul événement.
"""

from __future__ import annotations

from datetime import date
from typing import Dict

try:
    from planning.models import Affectation, Indisponibilite, Medecin, MedecinPreference
except Exception:  # pragma: no cover
    from scheduler.models import Affectation, Indisponibilite, Medecin, MedecinPreference

MIN_SHIFTS_FOR_CONFIDENCE = 8
CONFIDENCE_SATURATION_SHIFTS = 40


def _is_night(affectation: Affectation) -> bool:
    if not affectation.heure_debut_effective:
        return False
    hour = affectation.heure_debut_effective.hour
    poste_name = (affectation.id_poste.nom or "").lower() if affectation.id_poste else ""
    return hour >= 20 or hour < 8 or "nuit" in poste_name


def _is_weekend(affectation: Affectation) -> bool:
    return bool(affectation.id_jour and affectation.id_jour.date and affectation.id_jour.date.weekday() >= 5)


def _confidence_from_shift_count(total_shifts: int) -> float:
    if total_shifts < MIN_SHIFTS_FOR_CONFIDENCE:
        return 0.0
    span = CONFIDENCE_SATURATION_SHIFTS - MIN_SHIFTS_FOR_CONFIDENCE
    progress = (total_shifts - MIN_SHIFTS_FOR_CONFIDENCE) / max(1, span)
    return round(min(1.0, max(0.0, progress)), 4)


def compute_aversion_scores(medecin: Medecin) -> Dict[str, float]:
    """Calcule les scores d'aversion nuit/week-end appris pour UN médecin.

    Signal utilisé : parmi les affectations de nuit/week-end de ce médecin,
    quelle proportion a fini par être marquée comme perturbée (statut
    A_REPLANIFIER/REMPLACEMENT) OU coïncide avec une indisponibilité
    déclarée sur la même période. Un taux élevé, avec un historique
    suffisant, indique une aversion réelle plutôt qu'un hasard de planning.
    """
    affectations = list(
        Affectation.objects
        .select_related("id_jour", "id_poste")
        .filter(id_medecin=medecin)
    )

    total_shifts = len(affectations)
    confidence = _confidence_from_shift_count(total_shifts)

    if confidence == 0.0:
        return {
            "night_aversion": 0.0,
            "weekend_aversion": 0.0,
            "confidence": 0.0,
            "total_shifts": total_shifts,
        }

    indispo_dates = set()
    for indispo in Indisponibilite.objects.filter(medecin=medecin):
        current = indispo.date_debut
        while current <= indispo.date_fin:
            indispo_dates.add(current)
            current = date.fromordinal(current.toordinal() + 1)

    disrupted_statuses = {"A_REPLANIFIER", "REMPLACEMENT"}

    def _was_disrupted_or_absent(aff: Affectation) -> bool:
        if (aff.statut or "").upper() in disrupted_statuses:
            return True
        return bool(aff.id_jour and aff.id_jour.date in indispo_dates)

    night_shifts = [a for a in affectations if _is_night(a)]
    weekend_shifts = [a for a in affectations if _is_weekend(a)]

    night_aversion = (
        sum(1 for a in night_shifts if _was_disrupted_or_absent(a)) / len(night_shifts)
        if night_shifts else 0.0
    )
    weekend_aversion = (
        sum(1 for a in weekend_shifts if _was_disrupted_or_absent(a)) / len(weekend_shifts)
        if weekend_shifts else 0.0
    )

    return {
        "night_aversion": round(night_aversion, 4),
        "weekend_aversion": round(weekend_aversion, 4),
        "confidence": confidence,
        "total_shifts": total_shifts,
    }


def update_learned_scores(medecin: Medecin) -> MedecinPreference:
    """Recalcule et persiste les scores appris pour un médecin donné."""
    from django.utils import timezone

    scores = compute_aversion_scores(medecin)

    preference, _ = MedecinPreference.objects.get_or_create(medecin=medecin)
    preference.learned_night_aversion = scores["night_aversion"]
    preference.learned_weekend_aversion = scores["weekend_aversion"]
    preference.learned_confidence = scores["confidence"]
    preference.learned_updated_at = timezone.now()
    preference.save(update_fields=[
        "learned_night_aversion",
        "learned_weekend_aversion",
        "learned_confidence",
        "learned_updated_at",
    ])
    return preference


def update_all_learned_scores() -> int:
    """Recalcule les scores appris pour tous les médecins. Retourne le nombre traité."""
    count = 0
    for medecin in Medecin.objects.all():
        update_learned_scores(medecin)
        count += 1
    return count
