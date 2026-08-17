"""Explicabilité fine (SHAP) du modèle RandomForest de risque de perturbation.

Complète planning.ai.history_predictor.explain_prediction(), qui donne déjà
une explication basée sur des règles simples (compatibilité + score IA
séparés). Ici, on utilise de vraies valeurs SHAP (SHapley Additive
exPlanations) pour quantifier la contribution EXACTE de chaque feature
d'entrée à la prédiction d'UN candidat précis — la référence de l'industrie
pour l'explicabilité des modèles d'arbres, particulièrement adaptée à un
contexte sensible (santé, ressources humaines) où une décision algorithmique
doit pouvoir être justifiée factuellement.

TreeExplainer est utilisé (et non KernelExplainer, plus lent et approximatif)
car RandomForestClassifier est un modèle à base d'arbres — SHAP calcule alors
les contributions exactement, sans approximation.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

import numpy as np

try:
    import shap
except Exception:  # pragma: no cover
    shap = None

from planning.ai.history_predictor import FEATURE_NAMES, _features, load_model

FEATURE_LABELS_FR = {
    "weekday": "Jour de la semaine",
    "is_weekend": "Week-end",
    "doctor_skill_group_count": "Nombre de compétences du médecin",
    "required_group_count": "Compétences requises par le poste",
    "compatibility_score": "Compatibilité métier",
    "doctor_seniority_years": "Ancienneté",
    "doctor_month_shift_count": "Charge du mois en cours",
}


def is_available() -> bool:
    return shap is not None


def explain_with_shap(medecin, poste, d: date) -> Dict[str, Any]:
    """Retourne la contribution de chaque feature à la prédiction du
    modèle pour ce médecin/poste/date précis, triée par importance
    absolue décroissante.

    Le signe indique le sens de l'effet : positif = pousse vers "stable/
    fiable" (classe 1), négatif = pousse vers "risque de perturbation"
    (classe 0). La somme des contributions + la valeur de base du modèle
    (expected_value) redonne exactement la prédiction brute du modèle.
    """
    if shap is None:
        return {
            "available": False,
            "reason": "Le paquet shap n'est pas installé dans cet environnement.",
        }

    model = load_model()
    if model is None:
        return {"available": False, "reason": "Modèle IA indisponible."}

    feature_vector = np.array([_features(medecin, poste, d)], dtype=float)

    explainer = shap.TreeExplainer(model)
    shap_values = explainer.shap_values(feature_vector)

    # Selon la version de shap / la forme du modèle, shap_values peut être
    # une liste (une entrée par classe) ou un array 3D (n_samples, n_features, n_classes).
    classes = list(model.classes_)
    class_1_index = classes.index(1) if 1 in classes else 0

    if isinstance(shap_values, list):
        contributions = shap_values[class_1_index][0]
        base_value = explainer.expected_value[class_1_index]
    elif shap_values.ndim == 3:
        contributions = shap_values[0, :, class_1_index]
        base_value = explainer.expected_value[class_1_index]
    else:
        contributions = shap_values[0]
        base_value = explainer.expected_value

    factors: List[Dict[str, Any]] = []
    for name, value, contribution in zip(FEATURE_NAMES, feature_vector[0], contributions):
        factors.append({
            "feature": name,
            "label": FEATURE_LABELS_FR.get(name, name),
            "value": round(float(value), 3),
            "contribution": round(float(contribution), 4),
            "direction": "favorise la fiabilité" if contribution > 0 else "augmente le risque",
        })

    factors.sort(key=lambda f: abs(f["contribution"]), reverse=True)

    return {
        "available": True,
        "base_value": round(float(base_value), 4),
        "predicted_value": round(float(base_value) + float(sum(contributions)), 4),
        "factors": factors,
    }
