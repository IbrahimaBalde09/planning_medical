"""Recalcule les scores d'aversion appris (nuit/week-end) de tous les médecins.

À relancer périodiquement (ex: tâche planifiée hebdomadaire) pour que les
scores restent à jour avec l'historique récent.

Exemple :
    python manage.py update_medecin_preferences
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from planning.ai.preference_model import update_all_learned_scores


class Command(BaseCommand):
    help = "Recalcule les scores d'aversion nuit/week-end appris pour tous les médecins."

    def handle(self, *args, **options):
        count = update_all_learned_scores()
        self.stdout.write(self.style.SUCCESS(
            f"✅ Scores de préférences recalculés pour {count} médecin(s)."
        ))
