# planning/management/commands/generate_month_schedule_constraints.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Set

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from planning.ai.constraint_optimizer import ConstraintOptimizer, Constraints


class Command(BaseCommand):
    help = (
        "Génère un planning mensuel robuste avec contraintes : repos 11h, "
        "48h/semaine, indisponibilités, équité, nuits et week-ends. "
        "Le planning couvre 24h avec 3 médecins/jour, 8h par médecin, découpées en deux créneaux de 4h."
    )

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=None, help="Année, ex: 2026")
        parser.add_argument("--month", type=int, default=None, help="Mois 1-12, ex: 2")

        parser.add_argument(
            "--replace",
            type=str,
            default="auto_only",
            choices=["none", "auto_only", "all"],
            help=(
                "none: n'efface rien | "
                "auto_only: efface seulement les affectations AUTO_EQUITE_8H_4H | "
                "all: efface toutes les affectations du jour"
            ),
        )

        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Calcule le planning sans écrire en base",
        )

        parser.add_argument(
            "--config",
            type=str,
            default=None,
            help=(
                "Chemin vers un fichier JSON optionnel pour les indisponibilités "
                "et préférences.\n"
                "Exemple:\n"
                "{\n"
                '  "unavailable": {\n'
                '    "12": {\n'
                '      "2026-02-03": ["08-10", "10-12"]\n'
                "    }\n"
                "  },\n"
                '  "avoid_night": [12, 15]\n'
                "}"
            ),
        )

        parser.add_argument(
            "--trio-candidates",
            type=int,
            default=9999,
            help=(
                "Nombre de médecins candidats utilisés pour former les trios. "
                "9999 = tous les médecins, plus robuste."
            ),
        )

    def handle(self, *args, **options):
        today = timezone.localdate()

        year = options["year"] or today.year
        month = options["month"] or today.month

        if month < 1 or month > 12:
            raise CommandError("month doit être entre 1 et 12")

        unavailable: Dict[int, Dict[str, Any]] = {}
        avoid_night: Set[int] = set()

        cfg_path = options.get("config")

        if cfg_path:
            path = Path(cfg_path)

            if not path.exists():
                raise CommandError(f"Fichier config introuvable: {cfg_path}")

            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception as e:
                raise CommandError(f"Config JSON invalide: {e}")

            unavailable_raw = data.get("unavailable", {}) or {}

            for k, v in unavailable_raw.items():
                try:
                    unavailable[int(k)] = v
                except ValueError:
                    continue

            avoid_raw = data.get("avoid_night", []) or []
            avoid_night = set(int(x) for x in avoid_raw if str(x).isdigit())

        constraints = Constraints(
            min_rest_hours=11,
            max_weekly_hours=48,
            max_consecutive_night_days=2,
            max_consecutive_work_days=2,
            max_work_days_per_week=5,
            doctors_per_day=3,
            hours_per_doctor_per_day=8,
            block_hours=4,
        )

        opt = ConstraintOptimizer(
            constraints=constraints,
            unavailable=unavailable,
            avoid_night=avoid_night,
            max_trio_candidates=int(options["trio_candidates"]),
        )

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"📅 Génération planning robuste : {month:02d}/{year}"
            )
        )

        self.stdout.write(
            f"replace={options['replace']} | "
            f"dry_run={options['dry_run']} | "
            f"trio_candidates={options['trio_candidates']}"
        )

        try:
            assigns = opt.build_month(
                year=year,
                month=month,
                replace_mode=options["replace"],
                dry_run=options["dry_run"],
            )
        except Exception as e:
            raise CommandError(str(e))

        self.stdout.write(self.style.SUCCESS(f"✅ OK : {len(assigns)} jours planifiés."))

        if options["dry_run"]:
            for a in assigns[:2]:
                self.stdout.write(f"- {a.day.isoformat()} : {a.blocks}")

            self.stdout.write(
                self.style.WARNING("Dry-run : aucune écriture en base.")
            )
        else:
            self.stdout.write(
                self.style.SUCCESS("Planning écrit en base avec statut='AUTO_EQUITE_8H_4H'.")
            )