"""Prévision de la charge (besoin en effectif) à venir, par poste.

Le projet ne modélise pas directement le flux patients (aucun modèle
Patient), donc la prévision s'appuie sur l'historique réel du nombre
d'affectations par jour et par poste — un proxy réaliste de la charge
opérationnelle passée, qui reflète déjà les pics saisonniers, les jours de
la semaine plus chargés, etc. Utilisable pour ajuster l'effectif cible
avant de lancer generate_month_schedule_specialites/_cpsat, ou pour
alerter l'administration sur des périodes de tension prévisibles
(épidémies hivernales, ponts, etc.).

Modèle : régression (statsmodels OLS) sur des variables jour-de-semaine +
mois + tendance temporelle linéaire — un choix volontairement plus robuste
et rapide à ajuster qu'un ARIMA classique sur un historique parfois court,
tout en capturant la saisonnalité hebdomadaire et mensuelle réelle.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List

import numpy as np
import pandas as pd

try:
    import statsmodels.api as sm
except Exception:  # pragma: no cover
    sm = None

try:
    from planning.models import Affectation
except Exception:  # pragma: no cover
    from scheduler.models import Affectation

MIN_DAYS_OF_HISTORY = 21


def _daily_counts(poste_id: int | None = None) -> pd.DataFrame:
    qs = Affectation.objects.select_related("id_jour")
    if poste_id is not None:
        qs = qs.filter(id_poste_id=poste_id)

    rows = [
        {"day": aff.id_jour.date}
        for aff in qs.only("id_jour", "id_poste")
        if aff.id_jour and aff.id_jour.date
    ]

    if not rows:
        return pd.DataFrame(columns=["day", "count"])

    df = pd.DataFrame(rows)
    daily = df.groupby("day").size().reset_index(name="count")
    daily = daily.sort_values("day")
    return daily


ALL_WEEKDAYS = list(range(7))
ALL_MONTHS = list(range(1, 13))


def _design_matrix(days: pd.Series, t0: date) -> pd.DataFrame:
    """Construit la matrice de features (tendance + jour de semaine + mois).

    Les catégories jour-de-semaine et mois sont fixées explicitement
    (pd.Categorical avec `categories=` complet) plutôt que déduites des
    valeurs présentes dans `days` : sinon, une fenêtre future ne couvrant
    qu'un seul mois produirait un encodage différent de celui utilisé à
    l'entraînement (get_dummies sur une seule catégorie ne produit aucune
    colonne avec drop_first=True), et annulerait silencieusement tout effet
    saisonnier appris.
    """
    weekday_series = pd.Categorical([d.weekday() for d in days], categories=ALL_WEEKDAYS)
    month_series = pd.Categorical([d.month for d in days], categories=ALL_MONTHS)

    weekday_dummies = pd.get_dummies(weekday_series, prefix="wd", drop_first=True)
    month_dummies = pd.get_dummies(month_series, prefix="m", drop_first=True)
    trend = pd.Series([(d - t0).days for d in days], name="trend")

    X = pd.concat([
        trend.reset_index(drop=True),
        weekday_dummies.reset_index(drop=True),
        month_dummies.reset_index(drop=True),
    ], axis=1)
    X = sm.add_constant(X, has_constant="add")
    return X.astype(float)


def forecast_staffing_needs(poste_id: int | None, start_date: date, days_ahead: int = 30) -> Dict[str, Any]:
    """Prévoit le nombre d'affectations attendues par jour sur les
    `days_ahead` prochains jours à partir de `start_date`.

    Retourne un mode explicite ("regression" ou "fallback_weekday_average")
    selon que l'historique est suffisant pour une vraie régression.
    """
    daily = _daily_counts(poste_id)

    target_days = [start_date + timedelta(days=i) for i in range(days_ahead)]

    if sm is None or len(daily) < MIN_DAYS_OF_HISTORY:
        # Repli honnête : moyenne par jour de semaine plutôt qu'une régression
        # non fiable sur un historique trop court.
        if daily.empty:
            weekday_avg = {i: 0.0 for i in range(7)}
        else:
            daily["weekday"] = daily["day"].apply(lambda d: d.weekday())
            weekday_avg = daily.groupby("weekday")["count"].mean().to_dict()

        predictions = [
            {"date": d.isoformat(), "predicted_count": round(float(weekday_avg.get(d.weekday(), 0.0)), 2)}
            for d in target_days
        ]
        return {
            "mode": "fallback_weekday_average",
            "history_days": len(daily),
            "predictions": predictions,
        }

    t0 = daily["day"].min()
    X_train = _design_matrix(daily["day"], t0)
    y_train = daily["count"].astype(float).reset_index(drop=True)

    model = sm.OLS(y_train, X_train).fit()

    X_future = _design_matrix(pd.Series(target_days), t0)
    # Aligne les colonnes (certaines modalités jour/mois peuvent être absentes
    # de l'historique d'entraînement ou de la fenêtre future).
    X_future = X_future.reindex(columns=X_train.columns, fill_value=0.0)

    raw_predictions = model.predict(X_future)
    predictions = [
        {"date": d.isoformat(), "predicted_count": round(max(0.0, float(p)), 2)}
        for d, p in zip(target_days, raw_predictions)
    ]

    return {
        "mode": "regression",
        "history_days": len(daily),
        "r_squared": round(float(model.rsquared), 4),
        "predictions": predictions,
    }


def detect_high_tension_periods(poste_id: int | None, start_date: date, days_ahead: int = 60, threshold_ratio: float = 1.3) -> List[Dict[str, Any]]:
    """Identifie les jours à venir où la charge prévue dépasse sensiblement
    la moyenne historique (utile pour alerter l'administration en amont)."""
    forecast = forecast_staffing_needs(poste_id, start_date, days_ahead)
    predictions = forecast["predictions"]

    if not predictions:
        return []

    values = [p["predicted_count"] for p in predictions]
    average = sum(values) / len(values) if values else 0.0
    if average == 0:
        return []

    return [
        p for p in predictions
        if p["predicted_count"] >= average * threshold_ratio
    ]
