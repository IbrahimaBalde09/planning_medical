from django.core.management.base import BaseCommand
from django.contrib.auth.models import User


class Command(BaseCommand):
    help = "Créer admin + médecins"

    def handle(self, *args, **kwargs):

        # ADMIN
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser(
                username="admin",
                password="Admin2026!",
                email=""
            )
            self.stdout.write(self.style.SUCCESS("Admin créé"))

        # MEDECINS (20)
        for i in range(1, 21):
            username = f"medecin{i:02d}"
            password = f"Med2026{i:02d}!"

            if not User.objects.filter(username=username).exists():
                User.objects.create_user(
                    username=username,
                    password=password
                )
                self.stdout.write(self.style.SUCCESS(f"{username} créé"))

        self.stdout.write(self.style.SUCCESS("Tous les comptes sont prêts"))