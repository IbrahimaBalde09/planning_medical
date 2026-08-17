"""Tests de _get_available_replacement_candidates (planning/views.py).

Couvrent la régression la plus importante trouvée pendant ce travail : la
fonction réellement utilisée par les vues de remplacement (contrairement à
planning/services/replacement_engine.py, jamais importé nulle part malgré
son nom) calculait la compatibilité de spécialité de façon binaire
("même spécialité = 100%, sinon 65%") et n'utilisait jamais le modèle IA.
"""

from __future__ import annotations

import datetime as dt

from django.test import TestCase

from planning.tests.conftest_helpers import (
    create_sample_doctors,
    create_sample_postes,
    ensure_unmanaged_tables,
)


class ReplacementCandidatesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ensure_unmanaged_tables()

    def setUp(self):
        self.doctors = create_sample_doctors(20)
        self.postes = create_sample_postes()

        from planning.models import Affectation, Jour

        self.jour, _ = Jour.objects.get_or_create(date=dt.date(2026, 6, 15))
        self.affectation = Affectation.objects.create(
            id_jour=self.jour,
            id_poste=self.postes[0],
            id_medecin=self.doctors[0],
            heure_debut_effective=self.postes[0].heure_debut,
            heure_fin_effective=self.postes[0].heure_fin,
            statut="AUTO",
        )

    def test_candidates_use_nuanced_compatibility_not_binary(self):
        """Régression : deux médecins de spécialités différentes mais toutes
        deux pertinentes pour le poste ne doivent plus recevoir le même
        65% générique qu'un médecin réellement incompatible."""
        from planning.views import _get_available_replacement_candidates

        candidates = _get_available_replacement_candidates(self.affectation)
        self.assertGreater(len(candidates), 0)

        compat_values = {c["compatibility_percent"] for c in candidates}
        # Avec 9 spécialités différentes dans le jeu de test, on doit
        # observer plus de deux valeurs distinctes de compatibilité si la
        # matrice nuancée est bien utilisée (l'ancien code n'en produisait
        # que deux : 100 et 65).
        self.assertGreater(
            len(compat_values), 2,
            "La compatibilité semble toujours binaire (100/65) : la matrice "
            "nuancée planning.ai.skill_matrix n'est peut-être pas utilisée.",
        )

    def test_candidates_include_ai_score_when_model_available(self):
        from planning.ai.history_predictor import train_model
        from planning.views import _get_available_replacement_candidates

        train_model()  # garantit qu'un modèle est disponible pour ce test

        candidates = _get_available_replacement_candidates(self.affectation)
        self.assertGreater(len(candidates), 0)
        self.assertTrue(
            any(c["ai_score_percent"] is not None for c in candidates),
            "Aucun candidat n'a de score IA alors qu'un modèle est disponible.",
        )

    def test_source_doctor_is_excluded_from_candidates(self):
        from planning.views import _get_available_replacement_candidates

        candidates = _get_available_replacement_candidates(self.affectation)
        candidate_ids = {c["medecin"].id_medecin for c in candidates}
        self.assertNotIn(self.doctors[0].id_medecin, candidate_ids)
