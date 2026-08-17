from django.core.management.base import BaseCommand
from scheduler.ai.auto_scheduler_v2 import generate_month


class Command(BaseCommand):
    help = "Génère le planning 2h basé sur les postes existants (12 blocs) + 3 médecins/bloc + règles de spécialité."

    def add_arguments(self, parser):
        parser.add_argument("--y", type=int, required=True)
        parser.add_argument("--m", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        y = options["y"]
        m = options["m"]
        dry = options["dry_run"]

        stats = generate_month(y, m, dry_run=dry)

        if dry:
            self.stdout.write(self.style.WARNING(
                f"[DRY RUN] Créations simulées: {stats['created']} | Déjà existants: {stats['skipped']}"
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"✅ Créés: {stats['created']} | Ignorés (déjà existants): {stats['skipped']}"
            ))