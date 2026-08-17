"""Génère le planning mensuel via le moteur d'apprentissage par renforcement.

3e moteur de génération, aux côtés de generate_month_schedule_specialites
(glouton) et generate_month_schedule_cpsat (solveur combinatoire). Réutilise
toutes les contraintes dures du moteur glouton (voir
planning.ai.constraint_optimizer.ConstraintOptimizer) ; seule la préférence
entre candidats valides est ajustée par la valeur apprise sur l'historique
réel (planning.ai.rl_scheduler).

Exemple :
    python manage.py train_rl_scheduler          # entraîne d'abord la table de valeurs
    python manage.py generate_month_schedule_rl --y 2026 --m 6 --replace all
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from planning.ai.constraint_optimizer import Constraints
from planning.ai.rl_scheduler import RLConstraintOptimizer, get_value_function


class Command(BaseCommand):
    help = "Génère le planning médical via le moteur d'apprentissage par renforcement (TD-learning)."

    def add_arguments(self, parser):
        parser.add_argument("--y", type=int, required=True)
        parser.add_argument("--m", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--replace",
            type=str,
            default="auto_only",
            choices=["none", "auto_only", "all"],
        )

    def handle(self, *args, **options):
        value_fn = get_value_function()
        if not value_fn.table:
            self.stdout.write(self.style.WARNING(
                "⚠ Aucune table de valeurs apprise trouvée. Lancez d'abord : "
                "python manage.py train_rl_scheduler\n"
                "Génération avec des valeurs neutres (équivalent au moteur glouton standard)."
            ))

        optimizer = RLConstraintOptimizer(constraints=Constraints())

        try:
            assignments = optimizer.build_month(
                year=options["y"],
                month=options["m"],
                replace_mode=options["replace"],
                dry_run=options["dry_run"],
            )
        except Exception as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS(
            f"✅ {len(assignments)} jour(s) planifié(s) via le moteur RL "
            f"({len(value_fn.table)} états appris)."
        ))
