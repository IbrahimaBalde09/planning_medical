"""Prédiction du risque de burnout (épuisement professionnel).

Distinct de planning.ai.fatigue_simulator.FatigueSimulator, qui calcule une
fatigue instantanée à partir de la charge en cours de génération (utile
comme pénalité de score pendant la construction du planning, mais sans
mémoire au-delà d'une exécution). Ce module apprend, sur l'historique
réel, la relation entre INTENSITÉ DE CHARGE PASSÉE et ARRÊT MALADIE
SUBSÉQUENT — un signal de burnout réel plutôt qu'une heuristique fixe.

Label : le médecin a-t-il déclaré une indisponibilité de type MALADIE dans
les 21 jours suivant la date d'observation ? Features : charge cumulée sur
7/28/90 jours glissants, fréquence de nuits et de week-ends récents,
ancienneté. Un médecin qui enchaîne une charge élevée juste avant un arrêt
maladie répété fournit le signal d'apprentissage.
"""

from __future__ import annotations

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
    "hours_last_7d",
    "hours_last_28d",
    "hours_last_90d",
    "night_shifts_28d",
    "weekend_shifts_28d",
    "doctor_seniority_years",
]

LOOKAHEAD_DAYS = 21  # fenêtre "arrêt maladie à venir" considérée pour le label
MIN_EXAMPLES_PER_CLASS = 5
_MODEL_CACHE = None

BURNOUT_ALERT_THRESHOLD = 0.65


def _hours_between(start_hour, end_hour) -> int:
    if start_hour is None or end_hour is None:
        return 4
    delta = (end_hour.hour - start_hour.hour) % 24
    return delta or 24


def _build_doctor_timeline(medecin_id: int, affectations: List[dict]) -> List[dict]:
    return [a for a in affectations if a["medecin_id"] == medecin_id]


def _windowed_hours(timeline: List[dict], as_of: date, days: int) -> int:
    window_start = as_of - timedelta(days=days)
    return sum(a["hours"] for a in timeline if window_start <= a["day"] < as_of)


def _windowed_count(timeline: List[dict], as_of: date, days: int, predicate) -> int:
    window_start = as_of - timedelta(days=days)
    return sum(1 for a in timeline if window_start <= a["day"] < as_of and predicate(a))


def _features_for(timeline: List[dict], as_of: date, seniority: float) -> List[float]:
    return [
        float(_windowed_hours(timeline, as_of, 7)),
        float(_windowed_hours(timeline, as_of, 28)),
        float(_windowed_hours(timeline, as_of, 90)),
        float(_windowed_count(timeline, as_of, 28, lambda a: a["is_night"])),
        float(_windowed_count(timeline, as_of, 28, lambda a: a["is_weekend"])),
        seniority,
    ]


def _bootstrap_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    X = np.array(
        [
            [56, 190, 520, 10, 6, 3],
            [12, 60, 180, 2, 1, 15],
            [64, 210, 560, 12, 7, 1],
            [8, 40, 140, 1, 0, 20],
            [48, 175, 490, 9, 5, 4],
            [16, 70, 200, 3, 1, 12],
        ],
        dtype=float,
    )
    y = np.array([1, 0, 1, 0, 1, 0], dtype=int)
    return X, y, "bootstrap_insufficient_history"


def _load_all_affectations() -> List[dict]:
    rows = []
    for aff in Affectation.objects.select_related("id_jour", "id_poste").only(
        "id_medecin_id", "id_jour", "id_poste", "heure_debut_effective", "heure_fin_effective"
    ):
        if not aff.id_jour or not aff.id_jour.date:
            continue
        d = aff.id_jour.date
        start = aff.heure_debut_effective
        poste_name = (aff.id_poste.nom or "").lower() if aff.id_poste else ""
        is_night = bool(start and (start.hour >= 20 or start.hour < 8)) or "nuit" in poste_name
        rows.append({
            "medecin_id": aff.id_medecin_id,
            "day": d,
            "hours": _hours_between(aff.heure_debut_effective, aff.heure_fin_effective),
            "is_night": is_night,
            "is_weekend": d.weekday() >= 5,
        })
    return rows


def _build_training_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    medecins = {m.id_medecin: m for m in Medecin.objects.all()}
    if not medecins:
        return _bootstrap_dataset()

    affectations = _load_all_affectations()
    if not affectations:
        return _bootstrap_dataset()

    sick_leaves_by_doctor: Dict[int, List[date]] = {}
    for indispo in Indisponibilite.objects.filter(type_indisponibilite="MALADIE").only("medecin_id", "date_debut"):
        sick_leaves_by_doctor.setdefault(indispo.medecin_id, []).append(indispo.date_debut)

    X: List[List[float]] = []
    y: List[int] = []

    for medecin_id, medecin in medecins.items():
        timeline = _build_doctor_timeline(medecin_id, affectations)
        if not timeline:
            continue

        seniority = float(getattr(medecin, "anciennete", None) or 0)
        observation_days = sorted({a["day"] for a in timeline})
        sick_dates = sick_leaves_by_doctor.get(medecin_id, [])

        for as_of in observation_days:
            label = 1 if any(as_of <= sick < as_of + timedelta(days=LOOKAHEAD_DAYS) for sick in sick_dates) else 0
            X.append(_features_for(timeline, as_of, seniority))
            y.append(label)

    if not X:
        return _bootstrap_dataset()

    y_array = np.array(y, dtype=int)
    if int((y_array == 1).sum()) < MIN_EXAMPLES_PER_CLASS or int((y_array == 0).sum()) < MIN_EXAMPLES_PER_CLASS:
        return _bootstrap_dataset()

    return np.array(X, dtype=float), y_array, "real_history"


def train_model() -> Dict[str, Any]:
    global _MODEL_CACHE

    if RandomForestClassifier is None:
        raise RuntimeError("scikit-learn n'est pas disponible dans cet environnement.")

    X, y, mode = _build_training_dataset()
    metrics: Dict[str, Any] = {"mode": mode}

    if len(set(y.tolist())) < 2:
        X, y, mode = _bootstrap_dataset()
        metrics = {"mode": mode}

    model = RandomForestClassifier(
        n_estimators=250, max_depth=7, min_samples_leaf=2,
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


def predict_burnout_risk(medecin, as_of: date) -> Dict[str, Any]:
    """Prédit le risque qu'un médecin déclare un arrêt maladie dans les 3
    semaines suivant `as_of`, à partir de sa charge de travail récente."""
    model = load_model()

    affectations = list(
        Affectation.objects.filter(id_medecin=medecin, id_jour__date__lt=as_of)
        .select_related("id_jour", "id_poste")
        .only("id_jour", "id_poste", "heure_debut_effective", "heure_fin_effective")
    )

    timeline = []
    for aff in affectations:
        if not aff.id_jour or not aff.id_jour.date:
            continue
        d = aff.id_jour.date
        start = aff.heure_debut_effective
        poste_name = (aff.id_poste.nom or "").lower() if aff.id_poste else ""
        is_night = bool(start and (start.hour >= 20 or start.hour < 8)) or "nuit" in poste_name
        timeline.append({
            "day": d,
            "hours": _hours_between(aff.heure_debut_effective, aff.heure_fin_effective),
            "is_night": is_night,
            "is_weekend": d.weekday() >= 5,
        })

    seniority = float(getattr(medecin, "anciennete", None) or 0)
    features_row = _features_for(timeline, as_of, seniority)

    result = {
        "hours_last_7d": features_row[0],
        "hours_last_28d": features_row[1],
        "hours_last_90d": features_row[2],
        "night_shifts_28d": int(features_row[3]),
        "weekend_shifts_28d": int(features_row[4]),
    }

    if model is None:
        result["risk_percent"] = 50.0
        result["alert"] = False
        return result

    try:
        proba = model.predict_proba(np.array([features_row], dtype=float))[0]
        classes = list(model.classes_)
        risk = float(proba[classes.index(1)]) if 1 in classes else float(max(proba))
    except Exception:
        risk = 0.5

    result["risk_percent"] = round(risk * 100, 1)
    result["alert"] = risk >= BURNOUT_ALERT_THRESHOLD
    return result


def team_burnout_alerts(medecins, as_of: date) -> List[Dict[str, Any]]:
    """Risque de burnout pour toute une équipe, triée par risque décroissant."""
    results = []
    for medecin in medecins:
        prediction = predict_burnout_risk(medecin, as_of)
        results.append({"medecin": medecin, **prediction})
    results.sort(key=lambda row: row["risk_percent"], reverse=True)
    return results
