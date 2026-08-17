"""Entraîne (ou met à jour) la table de valeurs du moteur RL sur l'historique réel.

Exemple :
    python manage.py train_rl_scheduler
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from planning.ai.rl_scheduler import train


class Command(BaseCommand):
    help = "Entraîne la table de valeurs (TD-learning) du moteur de planning RL."

    def add_arguments(self, parser):
        parser.add_argument("--alpha", type=float, default=0.3, help="Taux d'apprentissage")
        parser.add_argument("--gamma", type=float, default=0.85, help="Facteur d'actualisation")

    def handle(self, *args, **options):
        result = train(alpha=options["alpha"], gamma=options["gamma"])

        self.stdout.write(f"Mode : {result.mode}")
        self.stdout.write(f"Transitions rejouées : {result.episodes_replayed}")
        self.stdout.write(f"États appris : {result.states_learned}")
        self.stdout.write(f"Valeur moyenne des états : {result.mean_value}")

        if result.mode == "insufficient_history":
            self.stdout.write(self.style.WARNING(
                "⚠ Historique encore limité : la table de valeurs restera "
                "peu discriminante tant que davantage d'affectations réelles "
                "ne seront pas enregistrées."
            ))
        else:
            self.stdout.write(self.style.SUCCESS("✅ Table de valeurs RL mise à jour."))
