from django.core.management.base import BaseCommand

from planning.ai.auto_scheduler_v3 import generate_schedule_for_month_v3


class Command(BaseCommand):
    help = "Génère le planning (V3) avec contraintes hard/soft + score + log."

    def add_arguments(self, parser):
        parser.add_argument("--y", type=int, required=True)
        parser.add_argument("--m", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--explain", action="store_true")

    def handle(self, *args, **options):
        y = options["y"]
        m = options["m"]
        dry = bool(options["dry_run"])
        explain = bool(options["explain"])

        result = generate_schedule_for_month_v3(y, m, dry_run=dry, explain=explain)

        if dry:
            self.stdout.write(self.style.WARNING(
                f"[DRY RUN] Créations simulées: {result['created']} | Ignorés: {result['ignored']}"
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"✅ Créés: {result['created']} | Ignorés: {result['ignored']}"
            ))

        self.stdout.write(
            f"Score: {result['score']:.2f} | Hard violations: {result['hard_violations']}"
        )