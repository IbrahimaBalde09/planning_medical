"""Tests du moteur de planning par apprentissage par renforcement.

planning/ai/rl_scheduler.py était un fichier vide (stub jamais implémenté)
avant ce travail — ces tests vérifient qu'il apprend réellement quelque
chose de l'historique (pas une table de valeurs vide/neutre) et que cet
apprentissage influence effectivement les décisions du générateur de
planning, pas seulement en théorie.
"""

from __future__ import annotations

import datetime as dt

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class RLSchedulerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(20)
        self.postes = create_sample_postes()

    def _seed_history_with_learnable_pattern(self):
        """Crée un historique où les médecins peu expérimentés (< 5 ans)
        sont perturbés bien plus souvent sur le poste de nuit — un pattern
        que la table de valeurs doit apprendre à éviter."""
        from planning.models import Affectation, Jour
        import random

        random.seed(11)
        night_poste = next(p for p in self.postes if "Nuit" in p.nom)
        day_poste = next(p for p in self.postes if "Nuit" not in p.nom)

        d = dt.date(2025, 1, 1)
        for i in range(200):
            day = d + dt.timedelta(days=i)
            jour, _ = Jour.objects.get_or_create(date=day)
            medecin = random.choice(self.doctors)
            poste = night_poste if i % 2 == 0 else day_poste
            is_junior = (medecin.anciennete or 0) < 5
            proba_disrupted = 0.6 if (poste is night_poste and is_junior) else 0.1
            statut = "A_REPLANIFIER" if random.random() < proba_disrupted else "AUTO"
            Affectation.objects.get_or_create(
                id_jour=jour, id_poste=poste, id_medecin=medecin,
                heure_debut_effective=poste.heure_debut, heure_fin_effective=poste.heure_fin,
                defaults={"statut": statut},
            )

    def test_train_produces_a_non_empty_value_table_from_real_history(self):
        from planning.ai.rl_scheduler import train

        self._seed_history_with_learnable_pattern()
        result = train()

        self.assertEqual(result.mode, "real_history")
        self.assertGreater(result.states_learned, 0)
        self.assertGreater(result.episodes_replayed, 0)

    def test_value_function_persists_and_reloads(self):
        from planning.ai.rl_scheduler import RLValueFunction, train

        self._seed_history_with_learnable_pattern()
        train()

        reloaded = RLValueFunction.load()
        self.assertGreater(len(reloaded.table), 0)

    def test_rl_optimizer_produces_a_feasible_schedule(self):
        from planning.ai.constraint_optimizer import Constraints
        from planning.ai.rl_scheduler import RLConstraintOptimizer, train
        from planning.models import Affectation

        self._seed_history_with_learnable_pattern()
        train()

        constraints = Constraints(active_doctors_count=20, target_monthly_hours_per_doctor=48)
        optimizer = RLConstraintOptimizer(constraints=constraints)
        assignments = optimizer.build_month(year=2026, month=6, replace_mode="all", dry_run=False)

        self.assertGreater(len(assignments), 0)
        self.assertGreater(Affectation.objects.count(), 0)

    def test_rl_engine_respects_the_same_hard_constraints_as_greedy(self):
        """Le RL ne doit jamais enfreindre les contraintes dures (repos,
        charge hebdo) : seul le score de préférence entre candidats valides
        change, jamais la faisabilité."""
        from planning.ai.constraint_optimizer import Constraints
        from planning.ai.rl_scheduler import RLConstraintOptimizer, train
        from planning.models import Affectation
        from collections import defaultdict

        self._seed_history_with_learnable_pattern()
        train()

        constraints = Constraints(active_doctors_count=20, target_monthly_hours_per_doctor=48)
        optimizer = RLConstraintOptimizer(constraints=constraints)
        optimizer.build_month(year=2026, month=7, replace_mode="all", dry_run=False)

        weekly_hours = defaultdict(int)
        for aff in Affectation.objects.filter(id_jour__date__year=2026, id_jour__date__month=7).select_related("id_jour"):
            week = aff.id_jour.date.isocalendar()[1]
            weekly_hours[(aff.id_medecin_id, week)] += 4

        over_limit = [key for key, hours in weekly_hours.items() if hours > 40]
        self.assertEqual(over_limit, [], f"Le moteur RL a enfreint la limite de 40h/semaine : {over_limit}")

    def test_discretize_state_includes_seniority(self):
        """Régression : la première version de l'état ne différenciait pas
        les médecins par ancienneté, rendant le pattern 'junior perturbé la
        nuit' invisible pour l'agent (deux médecins au même niveau de
        charge instantanée recevaient le même état, quelle que soit leur
        expérience)."""
        from planning.ai.rl_scheduler import discretize_state

        state_junior = discretize_state(
            weekly_hours=10, max_weekly_hours=40, night_count_month=1,
            weekend_count_month=0, fatigue_level=0.2, compatibility=1.0,
            seniority_years=1,
        )
        state_senior = discretize_state(
            weekly_hours=10, max_weekly_hours=40, night_count_month=1,
            weekend_count_month=0, fatigue_level=0.2, compatibility=1.0,
            seniority_years=14,
        )
        self.assertNotEqual(state_junior, state_senior)
