"""Prédicteur de risque de perturbation d'affectation (RandomForest).

Réécriture complète. L'ancienne version (voir legacy/planning/ai/history_predictor.py)
construisait son label d'entraînement directement à partir du score de
compatibilité spécialité/poste — un score qui était AUSSI fourni au modèle
comme feature d'entrée. Le modèle n'apprenait donc rien de réel : il
ré-apprenait une règle qu'on lui donnait déjà (fuite de données / data
leakage), tout en affichant des métriques (accuracy, ROC AUC) artificiellement
excellentes mais trompeuses.

Cette version prédit un signal métier réel et actionnable : la probabilité
qu'une affectation doive être perturbée (remplacée ou replanifiée) avant sa
réalisation. Le label est construit à partir de faits historiques déjà
enregistrés par l'application elle-même :

- planning.services.replacement_engine.AUTO_REPLACEMENT_STATUS ("REMPLACEMENT")
  et REPLAN_STATUS ("A_REPLANIFIER") : statuts posés sur une affectation
  réellement perturbée ;
- planning.models.PlanningLog (action="AFFECTATION_STATUS") : trace d'un
  changement de médecin sur une affectation déjà existante.

Tant qu'un établissement démarre l'outil (peu ou pas de perturbations
enregistrées), l'historique réel est insuffisant pour apprendre quoi que ce
soit de fiable. Dans ce cas, le module bascule explicitement en mode
"amorçage" (bootstrap) sur un jeu synthétique clairement identifié comme tel
(voir metrics["mode"]) plutôt que de prétendre apprendre sur des données
inexistantes — c'est la différence entre un vrai signal et un signal fabriqué.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

try:
    import joblib
except Exception:  # pragma: no cover - joblib est une dépendance de scikit-learn
    joblib = None

try:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, roc_auc_score
    from sklearn.model_selection import train_test_split
except Exception:  # pragma: no cover
    RandomForestClassifier = None
    accuracy_score = roc_auc_score = train_test_split = None

try:
    from planning.models import Affectation, PlanningLog
except Exception:  # pragma: no cover
    from scheduler.models import Affectation, PlanningLog

from planning.ai.skill_matrix import (
    compatibility_score_for_doctor,
    doctor_groups,
    is_doctor_compatible_with_poste,
    required_groups_for_poste,
)

# Statuts posés par le moteur de remplacement (planning/services/replacement_engine.py)
# sur une affectation réellement perturbée. Dupliqués ici en constantes plutôt
# qu'importés directement pour éviter un cycle d'imports entre planning.ai et
# planning.services ; à garder synchronisé si ces valeurs changent côté
# replacement_engine.
DISRUPTED_STATUSES = {"REMPLACEMENT", "A_REPLANIFIER"}

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_PATH = MODEL_DIR / "schedule_model.pkl"
METADATA_PATH = MODEL_DIR / "schedule_model_metadata.json"

MIN_EXAMPLES_PER_CLASS = 5

_MODEL_CACHE = None
_MODEL_CACHE_MTIME: float | None = None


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


FEATURE_NAMES = [
    "weekday",
    "is_weekend",
    "doctor_skill_group_count",
    "required_group_count",
    "compatibility_score",
    "doctor_seniority_years",
    "doctor_month_shift_count",
]


def _month_shift_count(medecin_id: int, d: date, cache: Dict[int, int] | None) -> int:
    """Nombre d'affectations déjà comptées pour ce médecin ce mois-ci (charge)."""
    if cache is not None and medecin_id in cache:
        return cache[medecin_id]

    if not d:
        return 0

    count = Affectation.objects.filter(
        id_medecin_id=medecin_id,
        id_jour__date__year=d.year,
        id_jour__date__month=d.month,
    ).count()

    if cache is not None:
        cache[medecin_id] = count

    return count


def _features(medecin, poste, d: date, *, month_load_cache: Dict[int, int] | None = None) -> List[float]:
    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    doctor_skill_groups = doctor_groups(specialite)
    required_groups = set(required_groups_for_poste(poste_nom))

    compatibility = compatibility_score_for_doctor(specialite, poste_nom)
    seniority = float(getattr(medecin, "anciennete", None) or 0)
    medecin_id = getattr(medecin, "id_medecin", None)
    month_load = _month_shift_count(medecin_id, d, month_load_cache) if medecin_id else 0

    return [
        float(_weekday(d)),
        float(_is_weekend(d)),
        float(len(doctor_skill_groups)),
        float(len(required_groups)),
        float(compatibility),
        seniority,
        float(month_load),
    ]


def _disrupted_affectation_ids() -> set[int]:
    """Affectations réellement perturbées (remplacement ou replanification)."""
    from_status = set(
        Affectation.objects.filter(statut__in=DISRUPTED_STATUSES)
        .values_list("id_affectation", flat=True)
    )

    from_logs = set(
        PlanningLog.objects.filter(
            action="AFFECTATION_STATUS",
            target_type="Affectation",
        )
        .exclude(target_id__isnull=True)
        .values_list("target_id", flat=True)
    )

    return from_status | from_logs


def _bootstrap_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    """Jeu synthétique minimal, utilisé UNIQUEMENT quand l'historique réel est
    insuffisant pour entraîner quoi que ce soit de fiable. Explicitement
    marqué comme tel dans les métriques retournées par train_model()."""
    X = np.array(
        [
            [0, 0, 2, 2, 1.00, 15, 10],
            [1, 0, 1, 2, 0.85, 8, 14],
            [2, 0, 1, 3, 0.55, 3, 18],
            [5, 1, 1, 3, 0.45, 1, 20],
            [6, 1, 1, 3, 0.10, 0, 22],
            [3, 0, 2, 2, 0.95, 20, 8],
        ],
        dtype=float,
    )
    y = np.array([1, 1, 1, 0, 0, 1], dtype=int)
    return X, y, "bootstrap_insufficient_history"


def _build_training_dataset() -> Tuple[np.ndarray, np.ndarray, str]:
    disrupted_ids = _disrupted_affectation_ids()

    qs = (
        Affectation.objects
        .select_related("id_medecin", "id_poste", "id_jour")
        .filter(id_medecin__isnull=False, id_poste__isnull=False, id_jour__isnull=False)
        .order_by("-id_affectation")[:8000]
    )

    month_load_cache: Dict[int, int] = {}
    X: List[List[float]] = []
    y: List[int] = []

    for aff in qs:
        jour = aff.id_jour
        if not getattr(jour, "date", None):
            continue

        X.append(_features(aff.id_medecin, aff.id_poste, jour.date, month_load_cache=month_load_cache))
        # Label RÉEL : 1 = affectation stable/non perturbée, 0 = perturbée
        # (remplacée ou marquée à replanifier). Aucune dépendance au score de
        # compatibilité, qui reste une simple feature parmi d'autres.
        y.append(0 if aff.id_affectation in disrupted_ids else 1)

    if not X:
        return _bootstrap_dataset()

    y_array = np.array(y, dtype=int)
    n_positive = int((y_array == 1).sum())
    n_negative = int((y_array == 0).sum())

    if n_positive < MIN_EXAMPLES_PER_CLASS or n_negative < MIN_EXAMPLES_PER_CLASS:
        # Historique réel trop pauvre en exemples de perturbation (ou trop
        # peu d'affectations stables) pour distinguer un vrai pattern d'un
        # simple bruit statistique : on est encore en phase d'amorçage.
        return _bootstrap_dataset()

    return np.array(X, dtype=float), y_array, "real_history"


@dataclass
class TrainingResult:
    rows: int
    positives: int
    negatives: int
    metrics: Dict[str, Any]
    model_path: str


def train_model() -> Dict[str, Any]:
    """Entraîne (ou ré-entraîne) le modèle et le persiste sur disque.

    Utilisé par la commande `python manage.py train_schedule_ai` (voir
    planning/management/commands/train_schedule_ai.py) — auparavant cette
    commande importait une fonction `train_model` qui n'existait pas du tout
    dans ce module et plantait systématiquement.
    """
    if RandomForestClassifier is None:
        raise RuntimeError("scikit-learn n'est pas disponible dans cet environnement.")

    X, y, mode = _build_training_dataset()

    metrics: Dict[str, Any] = {"mode": mode}

    if len(set(y.tolist())) < 2:
        # Filet de sécurité ultime : même le bootstrap doit avoir 2 classes.
        X, y, mode = _bootstrap_dataset()
        metrics = {"mode": mode}

    can_hold_out = (
        train_test_split is not None
        and len(y) >= 10
        and min(int((y == 0).sum()), int((y == 1).sum())) >= 3
    )

    model = RandomForestClassifier(
        n_estimators=300,
        max_depth=8,
        min_samples_leaf=2,
        random_state=42,
        class_weight="balanced",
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

        # Ré-entraîne ensuite sur l'intégralité des données pour le modèle
        # réellement déployé (les métriques ci-dessus restent, elles,
        # honnêtement mesurées sur les données tenues à l'écart de l'entraînement).
        model.fit(X, y)
    else:
        model.fit(X, y)
        metrics["accuracy"] = None
        metrics["roc_auc"] = None
        metrics["note"] = "Historique insuffisant pour une évaluation train/test fiable."

    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    if joblib is not None:
        joblib.dump(model, MODEL_PATH)
    else:  # pragma: no cover - joblib est normalement toujours présent avec sklearn
        import pickle

        with open(MODEL_PATH, "wb") as f:
            pickle.dump(model, f)

    metadata = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "rows": len(y),
        "positives": int((y == 1).sum()),
        "negatives": int((y == 0).sum()),
        "feature_names": FEATURE_NAMES,
        "metrics": metrics,
    }
    METADATA_PATH.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    global _MODEL_CACHE, _MODEL_CACHE_MTIME
    _MODEL_CACHE = model
    _MODEL_CACHE_MTIME = MODEL_PATH.stat().st_mtime if MODEL_PATH.exists() else None

    return {
        "rows": len(y),
        "positives": int((y == 1).sum()),
        "negatives": int((y == 0).sum()),
        "metrics": metrics,
        "model_path": str(MODEL_PATH),
    }


def load_model():
    """Charge le modèle persisté sur disque ; l'entraîne s'il n'existe pas encore.

    Contrairement à l'ancienne version, qui ré-entraînait silencieusement un
    modèle en mémoire à chaque appel (aucune trace, aucune reproductibilité),
    celle-ci recharge un artefact versionné (schedule_model.pkl +
    schedule_model_metadata.json) et ne ré-entraîne que si le fichier est
    absent — l'entraînement explicite reste piloté par
    `python manage.py train_schedule_ai`.
    """
    global _MODEL_CACHE, _MODEL_CACHE_MTIME

    if RandomForestClassifier is None:
        return None

    if MODEL_PATH.exists():
        current_mtime = MODEL_PATH.stat().st_mtime
        if _MODEL_CACHE is not None and _MODEL_CACHE_MTIME == current_mtime:
            return _MODEL_CACHE

        try:
            if joblib is not None:
                model = joblib.load(MODEL_PATH)
            else:  # pragma: no cover
                import pickle

                with open(MODEL_PATH, "rb") as f:
                    model = pickle.load(f)

            _MODEL_CACHE = model
            _MODEL_CACHE_MTIME = current_mtime
            return model
        except Exception:
            pass  # fichier corrompu/incompatible -> on retombe sur un entraînement frais

    if _MODEL_CACHE is not None:
        return _MODEL_CACHE

    try:
        train_model()
        return _MODEL_CACHE
    except Exception:
        return None


def _ml_probability(model, medecin, poste, d: date) -> float:
    if model is None:
        return 0.5

    try:
        features = np.array([_features(medecin, poste, d)], dtype=float)
        proba = model.predict_proba(features)[0]
        classes = list(model.classes_)

        if 1 in classes:
            return float(proba[classes.index(1)])

        return float(max(proba))
    except Exception:
        return 0.5


# Poids réel du modèle ML dans le score final. Historiquement fixé très bas
# (6-10%) dans l'ancienne version — ce qui rendait la qualité du modèle
# presque sans effet sur les recommandations. Porté à 30% maintenant que le
# label appris est un signal métier réel (risque de perturbation) plutôt
# qu'une redite du score de compatibilité. Reste volontairement minoritaire
# face à la compatibilité métier, qui agit comme garde-fou : le ML affine le
# classement, il ne doit jamais pouvoir faire remonter un médecin
# structurellement incompatible.
ML_SCORE_WEIGHT = 0.30


def predict_score(model, medecin, poste, d: date) -> float:
    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    compatibility = compatibility_score_for_doctor(specialite, poste_nom)
    ml_score = _ml_probability(model, medecin, poste, d)

    blended = (compatibility * (1 - ML_SCORE_WEIGHT)) + (ml_score * ML_SCORE_WEIGHT)

    return round(max(0.0, min(blended, 1.0)), 4)


def explain_prediction(medecin, poste, d: date) -> Dict[str, Any]:
    model = load_model()
    score = predict_score(model, medecin, poste, d)

    specialite = _doctor_specialite(medecin)
    poste_nom = _poste_nom(poste)

    compatibility = compatibility_score_for_doctor(specialite, poste_nom)
    compatible = is_doctor_compatible_with_poste(specialite, poste_nom)
    ml_score = _ml_probability(model, medecin, poste, d)

    return {
        "score": round(score, 4),
        "score_percent": round(score * 100, 1),
        "compatibilite_metier": round(compatibility, 4),
        "compatibilite_metier_percent": round(compatibility * 100, 1),
        "compatibilite_garantie": compatible,
        "ml_risque_perturbation_percent": round((1 - ml_score) * 100, 1),
        "ml_poids_dans_score": ML_SCORE_WEIGHT,
        "medecin_specialite": specialite,
        "poste": poste_nom,
        "competences_medecin": sorted(doctor_groups(specialite)),
        "competences_requises": sorted(required_groups_for_poste(poste_nom)),
    }
