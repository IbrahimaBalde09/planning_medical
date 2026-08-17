# PythonProject/scheduler/management/commands/list_medecins_accounts.py

from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
import secrets
import string


class Command(BaseCommand):
    help = "Affiche la liste des identifiants médecins. Option --reset pour générer de nouveaux mots de passe."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Réinitialise les mots de passe et les affiche"
        )

    def handle(self, *args, **options):
        users = User.objects.all().order_by("username")

        if not users.exists():
            self.stdout.write(self.style.WARNING("Aucun utilisateur trouvé."))
            return

        self.stdout.write(self.style.SUCCESS("\n=== LISTE DES MÉDECINS ===\n"))

        for user in users:
            if options["reset"]:
                # Génère un mot de passe sécurisé
                alphabet = string.ascii_letters + string.digits
                new_password = ''.join(secrets.choice(alphabet) for _ in range(10))

                user.set_password(new_password)
                user.save()

                self.stdout.write(
                    f"Identifiant: {user.username}  |  Nouveau mot de passe: {new_password}"
                )
            else:
                self.stdout.write(f"Identifiant: {user.username}")

        self.stdout.write(self.style.SUCCESS("\n=== FIN ==="))