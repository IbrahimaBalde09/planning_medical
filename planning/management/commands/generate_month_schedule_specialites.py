from django.core.management.base import BaseCommand, CommandError

from planning.ai.constraint_optimizer import ConstraintOptimizer, Constraints


class Command(BaseCommand):
    help = (
        "Génère automatiquement le planning médical : "
        "20 médecins actifs, objectif 160h/mois, 40h/semaine maximum."
    )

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
        parser.add_argument(
            "--no-ai",
            action="store_true",
            help="Désactive l'influence du modèle IA si disponible.",
        )

    def handle(self, *args, **options):
        y = options["y"]
        m = options["m"]
        dry = options["dry_run"]
        replace = options["replace"]
        use_ai = not options["no_ai"]

        constraints = Constraints(
            min_rest_hours=11,
            max_weekly_hours=40,
            max_consecutive_night_days=2,
            max_consecutive_work_days=6,
            max_work_days_per_week=5,
            active_doctors_count=20,
            target_monthly_hours_per_doctor=160,
            hours_per_doctor_per_day=8,
            block_hours=4,
            strict_specialty=False,
        )

        optimizer = ConstraintOptimizer(
            constraints=constraints,
            max_trio_candidates=9999,
            use_ai=use_ai,
        )

        try:
            assignments = optimizer.build_month(
                year=y,
                month=m,
                replace_mode=replace,
                dry_run=dry,
            )
        except Exception as exc:
            raise CommandError(str(exc))

        total_affectations_4h = sum(
            len(med_ids)
            for day in assignments
            for med_ids in day.blocks.values()
        )
        total_gardes_8h = sum(len(day.shifts) for day in assignments)
        total_heures = total_affectations_4h * constraints.block_hours

        if dry:
            self.stdout.write(
                self.style.WARNING(
                    f"[DRY RUN] {len(assignments)} jours simulés | "
                    f"{total_gardes_8h} gardes de 8h | "
                    f"{total_affectations_4h} créneaux de 4h | "
                    f"{total_heures}h."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"✅ Planning généré : {len(assignments)} jours | "
                    f"{total_gardes_8h} gardes de 8h | "
                    f"{total_affectations_4h} créneaux de 4h | "
                    f"{total_heures}h."
                )
            )