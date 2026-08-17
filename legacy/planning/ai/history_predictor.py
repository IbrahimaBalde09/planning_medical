from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Tuple

import hashlib
import numpy as np

try:
    from sklearn.ensemble import RandomForestClassifier
except Exception:
    RandomForestClassifier = None

try:
    from planning.models import Affectation
except Exception:
    from scheduler.models import Affectation

from planning.ai.skill_matrix import (
    compatibility_score_for_doctor,
    doctor_groups,
    is_doctor_compatible_with_poste,
    required_groups_for_poste,
)


_MODEL_CACHE = None


def _safe_text(value: Any) -> str:
    return str(value or "").strip().lower()


def _weekday(d: date) -> int:
    return d.weekday() if d else 0


def _is_weekend(d: date) -> int:
    return 1 if d and d.weekday() >= 5 else 0


def _doctor_specialite(medecin) -> str:
    return _safe_text(getattr(medecin, "specialite", ""))


def _poste_nom(poste) -> str:
    return _safe_text(getattr(poste, "nom", ""))


def _doctor_identity(medecin) -> str:
    return "|".join(
        [
            str(getattr(medecin, "id_medecin", "")),
            str(getattr(medecin, "nom", "")),
            str(getattr(medecin, "prenom", "")),
            str(getattr(medecin, "specialite", "")),
        ]
    )


def _stable_variation(*values: Any) -> float:
    raw = "|".join(str(v) for v in values)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    number = int(digest[:8], 16)
    return (number % 1000) / 1000.0


def _features(medecin, poste, d: date) -> List[float]:
    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    doctor_skill_groups = doctor_groups(specialite)
    required_groups = set(required_groups_for_poste(poste_nom))

    compatibility = compatibility_score_for_doctor(
        specialite,
        poste_nom,
    )

    variation = _stable_variation(
        _doctor_identity(medecin),
        poste_nom,
        d.isoformat() if d else "",
    )

    return [
        float(_weekday(d)),
        float(_is_weekend(d)),
        float(len(doctor_skill_groups)),
        float(len(required_groups)),
        float(compatibility),
        float(variation),
    ]


def _build_training_dataset() -> Tuple[np.ndarray, np.ndarray]:
    X: List[List[float]] = []
    y: List[int] = []

    qs = (
        Affectation.objects
        .select_related("id_medecin", "id_poste", "id_jour")
        .filter(
            id_medecin__isnull=False,
            id_poste__isnull=False,
            id_jour__isnull=False,
        )
        .order_by("-id_affectation")[:5000]
    )

    for aff in qs:
        medecin = aff.id_medecin
        poste = aff.id_poste
        jour = aff.id_jour

        if not getattr(jour, "date", None):
            continue

        X.append(_features(medecin, poste, jour.date))

        statut = _safe_text(getattr(aff, "statut", ""))

        compatibility = compatibility_score_for_doctor(
            _doctor_specialite(medecin),
            _poste_nom(poste),
        )

        valid_status = statut not in {
            "annule",
            "annulé",
            "refuse",
            "refusé",
            "rejeté",
            "rejete",
        }

        y.append(1 if compatibility >= 0.75 and valid_status else 0)

    if not X:
        X = [
            [0, 0, 2, 2, 1.00, 0.12],
            [1, 0, 1, 2, 0.85, 0.32],
            [2, 0, 1, 3, 0.55, 0.45],
            [5, 1, 1, 3, 0.45, 0.65],
            [6, 1, 1, 3, 0.00, 0.88],
        ]
        y = [1, 1, 1, 0, 0]

    return np.array(X, dtype=float), np.array(y, dtype=int)


def load_model():
    global _MODEL_CACHE

    if _MODEL_CACHE is not None:
        return _MODEL_CACHE

    if RandomForestClassifier is None:
        _MODEL_CACHE = None
        return None

    X, y = _build_training_dataset()

    if len(set(y.tolist())) < 2:
        X = np.array(
            [
                [0, 0, 2, 2, 1.00, 0.12],
                [1, 0, 1, 2, 0.85, 0.32],
                [2, 0, 1, 3, 0.55, 0.45],
                [5, 1, 1, 3, 0.45, 0.65],
                [6, 1, 1, 3, 0.00, 0.88],
            ],
            dtype=float,
        )
        y = np.array([1, 1, 1, 0, 0], dtype=int)

    model = RandomForestClassifier(
        n_estimators=350,
        max_depth=9,
        min_samples_leaf=2,
        random_state=42,
        class_weight="balanced",
    )

    model.fit(X, y)

    _MODEL_CACHE = model
    return model


def _ml_probability(model, medecin, poste, d: date) -> float:
    if model is None:
        return 0.65

    try:
        features = np.array([_features(medecin, poste, d)], dtype=float)
        proba = model.predict_proba(features)[0]
        classes = list(model.classes_)

        if 1 in classes:
            return float(proba[classes.index(1)])

        return float(max(proba))

    except Exception:
        return 0.65


def predict_score(model, medecin, poste, d: date) -> float:
    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    compatibility = compatibility_score_for_doctor(
        specialite,
        poste_nom,
    )

    ml_score = _ml_probability(model, medecin, poste, d)

    variation = _stable_variation(
        _doctor_identity(medecin),
        poste_nom,
        d.isoformat() if d else "",
    )

    variation_adjustment = (variation - 0.5) * 0.08

    if compatibility >= 0.95:
        final_score = 0.82 + (ml_score * 0.10) + variation_adjustment
        return round(max(0.78, min(final_score, 0.94)), 4)

    if compatibility >= 0.75:
        final_score = 0.70 + (ml_score * 0.10) + variation_adjustment
        return round(max(0.64, min(final_score, 0.84)), 4)

    if compatibility >= 0.50:
        final_score = 0.48 + (ml_score * 0.10) + variation_adjustment
        return round(max(0.42, min(final_score, 0.64)), 4)

    if compatibility > 0:
        final_score = 0.30 + (ml_score * 0.08) + variation_adjustment
        return round(max(0.24, min(final_score, 0.45)), 4)

    final_score = 0.12 + (ml_score * 0.06) + variation_adjustment
    return round(max(0.08, min(final_score, 0.25)), 4)


def explain_prediction(medecin, poste, d: date) -> Dict[str, Any]:
    model = load_model()
    score = predict_score(model, medecin, poste, d)

    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    compatibility = compatibility_score_for_doctor(
        specialite,
        poste_nom,
    )

    compatible = is_doctor_compatible_with_poste(
        specialite,
        poste_nom,
    )

    return {
        "score": round(score, 4),
        "score_percent": round(score * 100, 1),
        "compatibilite_metier": round(compatibility, 4),
        "compatibilite_metier_percent": round(compatibility * 100, 1),
        "compatibilite_garantie": compatible,
        "medecin_specialite": specialite,
        "poste": poste_nom,
        "competences_medecin": sorted(doctor_groups(specialite)),
        "competences_requises": sorted(required_groups_for_poste(poste_nom)),
    }