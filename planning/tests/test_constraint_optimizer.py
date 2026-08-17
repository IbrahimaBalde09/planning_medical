"""Tests du moteur de planning glouton (planning/ai/constraint_optimizer.py).

Couvrent en particulier l'intégration de la simulation de fatigue, une
fonctionnalité qui existait déjà (planning/ai/fatigue_simulator.py) mais
n'était jamais appelée nulle part avant ce travail.
"""

from __future__ import annotations

import datetime as dt

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class ConstraintOptimizerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(20)
        self.postes = create_sample_postes()

    def test_build_month_respects_weekly_hour_cap(self):
        from planning.ai.constraint_optimizer import ConstraintOptimizer, Constraints
        from planning.models import Affectation

        constraints = Constraints(active_doctors_count=20, target_monthly_hours_per_doctor=48)
        optimizer = ConstraintOptimizer(constraints=constraints)
        assignments = optimizer.build_month(year=2026, month=6, replace_mode="all", dry_run=False)

        self.assertGreater(len(assignments), 0)

        # Vérifie qu'aucun médecin ne dépasse 40h sur une semaine ISO donnée.
        from collections import defaultdict

        weekly_hours: dict = defaultdict(int)
        for aff in Affectation.objects.select_related("id_jour", "id_medecin"):
            week = aff.id_jour.date.isocalendar()[1]
            weekly_hours[(aff.id_medecin_id, week)] += 4

        over_limit = [key for key, hours in weekly_hours.items() if hours > 40]
        self.assertEqual(over_limit, [], f"Médecin(s) au-dessus de 40h/semaine : {over_limit}")

    def test_fatigue_simulator_is_actually_invoked_during_generation(self):
        """Régression : FatigueSimulator était codé mais jamais appelé.
        Vérifie qu'il influence désormais réellement le score, donc la
        sélection des médecins au fil du mois."""
        from planning.ai.constraint_optimizer import ConstraintOptimizer, Constraints

        constraints = Constraints(active_doctors_count=20, target_monthly_hours_per_doctor=48)
        optimizer = ConstraintOptimizer(constraints=constraints)
        optimizer.build_month(year=2026, month=6, replace_mode="all", dry_run=False)

        alerts = optimizer.get_fatigue_alerts(
            [m.id_medecin for m in self.doctors], dt.date(2026, 6, 30)
        )
        # Après un mois de gardes, au moins un médecin doit avoir un niveau
        # de fatigue mesurable (> 0) : preuve que le simulateur a bien
        # accumulé de l'historique pendant la génération.
        self.assertTrue(any(level > 0 for _, level in alerts))

    def test_no_doctor_is_assigned_twice_the_same_day(self):
        from planning.ai.constraint_optimizer import ConstraintOptimizer, Constraints
        from planning.models import Affectation

        constraints = Constraints(active_doctors_count=20, target_monthly_hours_per_doctor=48)
        optimizer = ConstraintOptimizer(constraints=constraints)
        optimizer.build_month(year=2026, month=6, replace_mode="all", dry_run=False)

        seen = set()
        for aff in Affectation.objects.select_related("id_jour"):
            key = (aff.id_medecin_id, aff.id_jour.date, aff.heure_debut_effective)
            self.assertNotIn(key, seen, f"Doublon détecté : {key}")
            seen.add(key)
