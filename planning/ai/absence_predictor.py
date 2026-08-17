"""Prédiction du risque qu'un médecin déclare une indisponibilité.

Contrairement à planning.ai.history_predictor (qui prédit le risque qu'UNE
AFFECTATION DÉJÀ PLANIFIÉE soit perturbée), ce module prédit le risque
qu'un médecin DÉCLARE une absence sur une période à venir, avant même
qu'aucune affectation ne soit en jeu. Utile pour anticiper des marges de
sécurité dans le planning (ex. ne pas mettre un médecin à haut risque
d'absence seul sur un poste à effectif minimal).

Label réel : le médecin a-t-il une Indisponibilite dont la date de début
tombe dans la semaine cible ? Features : saisonnalité (mois, jour de la
semaine du début de semaine), taux d'absence historique du médecin,
charge récente (nombre de gardes des 28 derniers jours), ancienneté.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Tuple

import numpy as np

try:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, roc_auc_score
    from sklearn.model_selection import train_test_split
except Exception:  # pragma: no cover
    RandomForestClassifier = None
    accuracy_score = roc_auc_score = train_test_split = None

try:
    from planning.models import Affectation, Indisponibilite, Medecin
except Exception:  # pragma: no cover
    from scheduler.models import Affectation, Indisponibilite, Medecin

FEATURE_NAMES = [
    "month",
    "week_start_weekday",
    "doctor_historical_absence_rate",
    "doctor_recent_shift_count_28d",
    "doctor_seniority_years",
]

MIN_EXAMPLES_PER_CLASS = 5
_MODEL_CACHE = None


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _historical_absence_rate(medecin_id: int, before: date, indispo_by_doctor: Dict[int, List[date]]) -> float:
    """Taux d'absence historique du médecin avant la date donnée (nombre de
    semaines avec au moins une indisponibilité déclarée, sur les 26 dernières
    semaines connues avant `before`)."""
    dates = [d for d in indispo_by_doctor.get(medecin_id, []) if d < before]
    if not dates:
        return 0.0

    window_start = before - timedelta(weeks=26)
    recent = [d for d in dates if d >= window_start]
    weeks_with_absence = {_week_start(d) for d in recent}
    return round(min(1.0, len(weeks_with_absence) / 26.0), 4)


def _recent_shift_count(medecin_id: int, before: date, shifts_by_doctor: Dict[int, List[date]]) -> int:
    window_start = before - timedelta(days=28)
    dates = shifts_by_doctor.get(medecin_id, [])
    return sum(1 for d in dates if window_start <= d < before)


def _features(
    medecin,
    week_start: date,
    *,
    absence_rate: float,
    recent_shifts: int,
) -> List[float]:
    return [
        float(week_start.month),
        float(week_start.weekday()),
        absence_rate,
        float(recent_shifts),
        float(getattr(medecin, "anciennete", None) or 0),
    ]


def _bootstrap_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    X = np.array(
        [
            [1, 0, 0.30, 8, 5],
            [7, 0, 0.05, 10, 15],
            [12, 4, 0.40, 12, 2],
            [8, 2, 0.02, 6, 20],
            [2, 0, 0.35, 14, 3],
            [6, 3, 0.08, 9, 10],
        ],
        dtype=float,
    )
    y = np.array([1, 0, 1, 0, 1, 0], dtype=int)
    return X, y, "bootstrap_insufficient_history"


def _build_training_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    medecins = list(Medecin.objects.all())
    if not medecins:
        return _bootstrap_dataset()

    indispo_by_doctor: Dict[int, List[date]] = {}
    for indispo in Indisponibilite.objects.all().only("medecin_id", "date_debut"):
        indispo_by_doctor.setdefault(indispo.medecin_id, []).append(indispo.date_debut)

    shifts_by_doctor: Dict[int, List[date]] = {}
    for aff in Affectation.objects.select_related("id_jour").only("id_medecin_id", "id_jour"):
        if aff.id_jour and aff.id_jour.date:
            shifts_by_doctor.setdefault(aff.id_medecin_id, []).append(aff.id_jour.date)

    # Une ligne d'entraînement par (médecin, semaine ayant une indisponibilité
    # connue OU tirée aléatoirement parmi les semaines "actives" du médecin).
    X: List[List[float]] = []
    y: List[int] = []

    for medecin in medecins:
        absence_weeks = {_week_start(d) for d in indispo_by_doctor.get(medecin.id_medecin, [])}
        active_weeks = {_week_start(d) for d in shifts_by_doctor.get(medecin.id_medecin, [])}
        all_weeks = sorted(absence_weeks | active_weeks)

        for week_start in all_weeks:
            absence_rate = _historical_absence_rate(medecin.id_medecin, week_start, indispo_by_doctor)
            recent_shifts = _recent_shift_count(medecin.id_medecin, week_start, shifts_by_doctor)

            X.append(_features(medecin, week_start, absence_rate=absence_rate, recent_shifts=recent_shifts))
            y.append(1 if week_start in absence_weeks else 0)

    if not X:
        return _bootstrap_dataset()

    y_array = np.array(y, dtype=int)
    n_positive = int((y_array == 1).sum())
    n_negative = int((y_array == 0).sum())

    if n_positive < MIN_EXAMPLES_PER_CLASS or n_negative < MIN_EXAMPLES_PER_CLASS:
        return _bootstrap_dataset()

    return np.array(X, dtype=float), y_array, "real_history"


def train_model() -> Dict[str, Any]:
    """Entraîne le modèle de prédiction d'absentéisme (non persisté sur
    disque, contrairement à history_predictor : ce modèle est moins
    critique et se ré-entraîne rapidement ; à appeler depuis la commande
    `predict_absences` ou périodiquement via une tâche planifiée)."""
    global _MODEL_CACHE

    if RandomForestClassifier is None:
        raise RuntimeError("scikit-learn n'est pas disponible dans cet environnement.")

    X, y, mode = _build_training_dataset()
    metrics: Dict[str, Any] = {"mode": mode}

    if len(set(y.tolist())) < 2:
        X, y, mode = _bootstrap_dataset()
        metrics = {"mode": mode}

    model = RandomForestClassifier(
        n_estimators=200, max_depth=6, min_samples_leaf=2,
        random_state=42, class_weight="balanced",
    )

    can_hold_out = (
        train_test_split is not None and len(y) >= 10
        and min(int((y == 0).sum()), int((y == 1).sum())) >= 3
    )

    if can_hold_out:
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=0.25, random_state=42, stratify=y
        )
        model.fit(X_train, y_train)
        predictions = model.predict(X_test)
        metrics["accuracy"] = round(float(accuracy_score(y_test, predictions)), 4)
        try:
            probabilities = model.predict_proba(X_test)[:, list(model.classes_).index(1)]
            metrics["roc_auc"] = round(float(roc_auc_score(y_test, probabilities)), 4)
        except Exception:
            metrics["roc_auc"] = None
        model.fit(X, y)
    else:
        model.fit(X, y)
        metrics["accuracy"] = None
        metrics["roc_auc"] = None
        metrics["note"] = "Historique insuffisant pour une évaluation train/test fiable."

    _MODEL_CACHE = model
    return {"rows": len(y), "metrics": metrics}


def load_model():
    global _MODEL_CACHE
    if _MODEL_CACHE is not None:
        return _MODEL_CACHE
    try:
        train_model()
    except Exception:
        return None
    return _MODEL_CACHE


def predict_absence_risk(medecin, target_week_start: date) -> Dict[str, Any]:
    """Prédit le risque qu'un médecin déclare une indisponibilité durant la
    semaine ciblée. Retourne une probabilité 0-1 et le niveau de confiance
    (basé sur le volume d'historique disponible pour ce médecin)."""
    model = load_model()

    indispo_dates = list(
        Indisponibilite.objects.filter(medecin=medecin, date_debut__lt=target_week_start)
        .values_list("date_debut", flat=True)
    )
    shift_dates = list(
        Affectation.objects.filter(id_medecin=medecin, id_jour__date__lt=target_week_start)
        .select_related("id_jour")
        .values_list("id_jour__date", flat=True)
    )

    indispo_by_doctor = {medecin.id_medecin: indispo_dates}
    shifts_by_doctor = {medecin.id_medecin: [d for d in shift_dates if d]}

    absence_rate = _historical_absence_rate(medecin.id_medecin, target_week_start, indispo_by_doctor)
    recent_shifts = _recent_shift_count(medecin.id_medecin, target_week_start, shifts_by_doctor)

    if model is None:
        return {
            "risk_percent": 50.0,
            "confidence": "faible",
            "historical_absence_rate_percent": round(absence_rate * 100, 1),
        }

    features = np.array(
        [_features(medecin, target_week_start, absence_rate=absence_rate, recent_shifts=recent_shifts)],
        dtype=float,
    )

    try:
        proba = model.predict_proba(features)[0]
        classes = list(model.classes_)
        risk = float(proba[classes.index(1)]) if 1 in classes else float(max(proba))
    except Exception:
        risk = 0.5

    confidence = "élevée" if len(shift_dates) >= 20 else ("moyenne" if len(shift_dates) >= 8 else "faible")

    return {
        "risk_percent": round(risk * 100, 1),
        "confidence": confidence,
        "historical_absence_rate_percent": round(absence_rate * 100, 1),
        "recent_shift_count_28d": recent_shifts,
    }
