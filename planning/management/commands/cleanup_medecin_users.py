from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from planning.models import MedecinAccount


class Command(BaseCommand):
    help = "Supprime les comptes 2026XXXX non liés à un MedecinAccount."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Affiche ce qui serait supprimé sans rien supprimer.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        User = get_user_model()

        linked_user_ids = set(
            MedecinAccount.objects.exclude(user__isnull=True).values_list("user_id", flat=True)
        )

        candidats = User.objects.filter(username__regex=r"^2026\d{4}$").order_by("username")

        a_supprimer = [u for u in candidats if u.id not in linked_user_ids]

        if not a_supprimer:
            self.stdout.write(self.style.SUCCESS("Aucun compte médecin orphelin à supprimer."))
            return

        self.stdout.write(f"{len(a_supprimer)} compte(s) orphelin(s) trouvé(s) :")
        for user in a_supprimer:
            self.stdout.write(f"- {user.username}")

        if dry_run:
            self.stdout.write(self.style.WARNING("Mode dry-run : aucune suppression effectuée."))
            return

        count = len(a_supprimer)
        for user in a_supprimer:
            user.delete()

        self.stdout.write(self.style.SUCCESS(f"{count} compte(s) supprimé(s)."))