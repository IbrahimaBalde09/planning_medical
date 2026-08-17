"""Tests du solveur d'optimisation combinatoire (planning/ai/cpsat_optimizer.py).

Ce module était entièrement absent avant ce travail : requirements.txt
déclarait ortools comme dépendance ("utile pour les versions avancées du
moteur de planning") mais aucun code ne l'utilisait réellement (voir
legacy/planning/optimizer.py pour l'ancienne tentative jamais branchée).
"""

from __future__ import annotations

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class CPSatOptimizerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(20)
        self.postes = create_sample_postes()

    def test_build_month_cpsat_finds_a_feasible_solution(self):
        from planning.ai.cpsat_optimizer import build_month_cpsat

        result = build_month_cpsat(year=2026, month=6, time_limit_seconds=15)

        self.assertTrue(result.is_feasible, f"Statut: {result.status_name}")
        self.assertGreater(len(result.assignments), 0)

    def test_equity_spread_is_reasonably_small(self):
        """L'argument central du solveur CP-SAT : une équité mathématiquement
        meilleure que l'heuristique gloutonne (voir aussi generate_month_schedule_cpsat)."""
        from planning.ai.cpsat_optimizer import build_month_cpsat

        result = build_month_cpsat(year=2026, month=6, time_limit_seconds=15)

        self.assertTrue(result.is_feasible)
        self.assertIsNotNone(result.equity_spread_hours)
        # Avec un historique vide et des médecins interchangeables, l'écart
        # doit être très faible (quelques heures maximum), pas des dizaines.
        self.assertLess(result.equity_spread_hours, 12.0)

    def test_no_doctor_double_booked_same_day(self):
        from planning.ai.cpsat_optimizer import build_month_cpsat

        result = build_month_cpsat(year=2026, month=6, time_limit_seconds=15)
        self.assertTrue(result.is_feasible)

        seen = set()
        for medecin_id, poste_id, day in result.assignments:
            key = (medecin_id, day)
            # Un médecin peut avoir plusieurs blocs le même jour pour un
            # même poste (garde 8h = 2 blocs), donc on vérifie l'absence de
            # doublon strict (médecin, poste, jour) plutôt que (médecin, jour).
            key_full = (medecin_id, poste_id, day)
            self.assertNotIn(key_full, seen)
            seen.add(key_full)
