"""Tests des 5 nouveaux modules IA (préférences, absentéisme, burnout,
prévision de charge, explicabilité SHAP), en complément des tests dédiés
au moteur RL (voir test_rl_scheduler.py).
"""

from __future__ import annotations

import datetime as dt

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class MedecinPreferenceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(5)
        self.postes = create_sample_postes()

    def test_learned_confidence_stays_low_with_little_history(self):
        from planning.ai.preference_model import compute_aversion_scores

        scores = compute_aversion_scores(self.doctors[0])
        self.assertEqual(scores["confidence"], 0.0)

    def test_learned_aversion_rises_with_sufficient_disrupted_history(self):
        from planning.models import Affectation, Jour
        from planning.ai.preference_model import compute_aversion_scores, update_learned_scores

        night_poste = next(p for p in self.postes if "Nuit" in p.nom)
        d = dt.date(2026, 1, 1)
        for i in range(45):
            jour, _ = Jour.objects.get_or_create(date=d + dt.timedelta(days=i * 2))
            statut = "A_REPLANIFIER" if i % 5 < 3 else "AUTO"
            Affectation.objects.create(
                id_jour=jour, id_poste=night_poste, id_medecin=self.doctors[0],
                heure_debut_effective=night_poste.heure_debut, heure_fin_effective=night_poste.heure_fin,
                statut=statut,
            )

        scores = compute_aversion_scores(self.doctors[0])
        self.assertGreater(scores["confidence"], 0.9)
        self.assertGreater(scores["night_aversion"], 0.4)

        preference = update_learned_scores(self.doctors[0])
        self.assertGreater(preference.effective_night_aversion, 0.4)

    def test_effective_aversion_combines_declared_and_learned(self):
        from planning.models import MedecinPreference

        preference, _ = MedecinPreference.objects.get_or_create(medecin=self.doctors[1])
        preference.avoid_night = True
        preference.save()

        self.assertEqual(preference.effective_night_aversion, 1.0)


class AbsencePredictorTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(10)
        self.postes = create_sample_postes()

    def test_predict_absence_risk_returns_a_percentage(self):
        from planning.ai.absence_predictor import predict_absence_risk

        result = predict_absence_risk(self.doctors[0], dt.date(2026, 6, 1))
        self.assertIn("risk_percent", result)
        self.assertGreaterEqual(result["risk_percent"], 0.0)
        self.assertLessEqual(result["risk_percent"], 100.0)


class BurnoutPredictorTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(6)
        self.postes = create_sample_postes()

    def test_high_recent_workload_increases_predicted_risk(self):
        from planning.models import Affectation, Jour
        from planning.ai.burnout_predictor import predict_burnout_risk, train_model

        night_poste = next(p for p in self.postes if "Nuit" in p.nom)
        overworked, rested = self.doctors[0], self.doctors[1]

        d = dt.date(2025, 1, 1)
        for week in range(40):
            week_start = d + dt.timedelta(weeks=week)
            for i in range(5):
                jour, _ = Jour.objects.get_or_create(date=week_start + dt.timedelta(days=i))
                Affectation.objects.get_or_create(
                    id_jour=jour, id_poste=night_poste, id_medecin=overworked,
                    heure_debut_effective=night_poste.heure_debut, heure_fin_effective=night_poste.heure_fin,
                    defaults={"statut": "AUTO"},
                )
            jour2, _ = Jour.objects.get_or_create(date=week_start)
            Affectation.objects.get_or_create(
                id_jour=jour2, id_poste=night_poste, id_medecin=rested,
                heure_debut_effective=night_poste.heure_debut, heure_fin_effective=night_poste.heure_fin,
                defaults={"statut": "AUTO"},
            )
            if week % 8 == 7:
                from planning.models import Indisponibilite
                Indisponibilite.objects.create(
                    medecin=overworked, date_debut=week_start + dt.timedelta(days=6),
                    date_fin=week_start + dt.timedelta(days=9), type_indisponibilite="MALADIE",
                )

        train_model()
        target_date = d + dt.timedelta(weeks=35)

        risk_overworked = predict_burnout_risk(overworked, target_date)
        risk_rested = predict_burnout_risk(rested, target_date)

        self.assertGreater(risk_overworked["risk_percent"], risk_rested["risk_percent"])


class DemandForecasterTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(3)
        self.postes = create_sample_postes()

    def test_fallback_mode_used_with_insufficient_history(self):
        from planning.ai.demand_forecaster import forecast_staffing_needs

        result = forecast_staffing_needs(self.postes[0].id_poste, dt.date(2026, 6, 1), days_ahead=7)
        self.assertEqual(result["mode"], "fallback_weekday_average")
        self.assertEqual(len(result["predictions"]), 7)

    def test_regression_mode_used_with_sufficient_history(self):
        from planning.models import Affectation, Jour
        from planning.ai.demand_forecaster import forecast_staffing_needs

        poste = self.postes[0]
        d = dt.date(2025, 1, 1)
        for i in range(60):
            day = d + dt.timedelta(days=i)
            jour, _ = Jour.objects.get_or_create(date=day)
            Affectation.objects.create(
                id_jour=jour, id_poste=poste, id_medecin=self.doctors[0],
                heure_debut_effective=poste.heure_debut, heure_fin_effective=poste.heure_fin,
                statut="AUTO",
            )

        result = forecast_staffing_needs(poste.id_poste, dt.date(2026, 6, 1), days_ahead=7)
        self.assertEqual(result["mode"], "regression")
        self.assertIn("r_squared", result)


class ShapExplainerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(15)
        self.postes = create_sample_postes()

    def test_shap_contributions_sum_to_predicted_value(self):
        from planning.ai.history_predictor import train_model
        from planning.ai.shap_explainer import explain_with_shap, is_available

        if not is_available():
            self.skipTest("shap non installé dans cet environnement")

        train_model()
        explanation = explain_with_shap(self.doctors[0], self.postes[0], dt.date(2026, 6, 1))

        self.assertTrue(explanation["available"])
        total_contributions = sum(f["contribution"] for f in explanation["factors"])
        reconstructed = explanation["base_value"] + total_contributions
        self.assertAlmostEqual(reconstructed, explanation["predicted_value"], places=3)
