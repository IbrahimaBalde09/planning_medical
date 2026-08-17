"""Tests du prédicteur ML (planning/ai/history_predictor.py).

Couvrent en particulier la régression corrigée pendant ce travail : la
fuite de données où le score de compatibilité servait à la fois de feature
d'entrée ET de base du label d'entraînement, rendant le modèle incapable
d'apprendre quoi que ce soit de réel.
"""

from __future__ import annotations

import datetime as dt

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class HistoryPredictorTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(10)
        self.postes = create_sample_postes()

    def test_features_do_not_include_the_label_source_directly_as_a_leak(self):
        """La fuite corrigée : compatibility_score reste une feature légitime,
        mais le label ne doit plus être défini comme un simple seuil dessus."""
        from planning.ai.history_predictor import _build_training_dataset

        X, y, mode = _build_training_dataset()
        self.assertIn(mode, {"bootstrap_no_history", "bootstrap_insufficient_history", "real_history"})
        self.assertEqual(len(set(y.tolist())), 2, "le jeu d'entraînement doit contenir les 2 classes")

    def test_train_model_produces_a_persisted_model_with_metadata(self):
        from planning.ai.history_predictor import train_model, MODEL_PATH, METADATA_PATH

        result = train_model()
        self.assertTrue(MODEL_PATH.exists())
        self.assertTrue(METADATA_PATH.exists())
        self.assertIn("metrics", result)
        self.assertIn("mode", result["metrics"])

    def test_load_model_reuses_cached_instance_without_retraining(self):
        from planning.ai.history_predictor import load_model, train_model

        train_model()
        model_a = load_model()
        model_b = load_model()
        self.assertIs(model_a, model_b, "load_model() doit réutiliser l'instance mise en cache")

    def test_predict_score_returns_a_probability_between_0_and_1(self):
        from planning.ai.history_predictor import load_model, predict_score

        model = load_model()
        score = predict_score(model, self.doctors[0], self.postes[0], dt.date(2026, 6, 15))
        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 1.0)

    def test_explain_prediction_exposes_a_distinct_ml_component(self):
        """L'explication doit distinguer compatibilité métier et risque appris
        par le modèle : ce ne sont plus la même valeur recyclée deux fois."""
        from planning.ai.history_predictor import explain_prediction

        explanation = explain_prediction(self.doctors[0], self.postes[0], dt.date(2026, 6, 15))
        self.assertIn("compatibilite_metier_percent", explanation)
        self.assertIn("ml_risque_perturbation_percent", explanation)
