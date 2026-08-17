# PythonProject/scheduler/management/commands/export_medecins_accounts.py

from __future__ import annotations

import csv
import secrets
import string
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User


def generate_password(length: int = 10) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class Command(BaseCommand):
    help = (
        "Export des comptes médecins (identifiants). "
        "Optionnel: reset des mots de passe (nouveaux mots de passe exportés en CSV). "
        "Sécurisé: les mots de passe existants ne peuvent pas être affichés."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Réinitialise les mots de passe (nouveaux mots de passe exportés).",
        )
        parser.add_argument(
            "--length",
            type=int,
            default=10,
            help="Longueur du nouveau mot de passe (si --reset). Défaut=10",
        )
        parser.add_argument(
            "--out",
            type=str,
            default="medecins_accounts.csv",
            help="Nom/chemin du fichier CSV de sortie. Défaut=medecins_accounts.csv",
        )
        parser.add_argument(
            "--only-2026",
            action="store_true",
            help="Export uniquement des utilisateurs dont l'identifiant commence par 2026.",
        )
        parser.add_argument(
            "--print",
            action="store_true",
            help="Affiche aussi dans le terminal (attention: montre les nouveaux mots de passe si --reset).",
        )

    def handle(self, *args, **options):
        reset = options["reset"]
        length = int(options["length"])
        out_path = Path(options["out"]).resolve()
        only_2026 = options["only_2026"]
        do_print = options["print"]

        if reset and length < 8:
            raise CommandError("Pour la sécurité, mets --length >= 8.")

        qs = User.objects.all().order_by("username")
        if only_2026:
            qs = qs.filter(username__startswith="2026")

        if not qs.exists():
            raise CommandError("Aucun utilisateur trouvé pour l'export.")

        # Crée dossier parent si nécessaire
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Export CSV
        with out_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if reset:
                writer.writerow(["identifiant", "nouveau_mot_de_passe"])
            else:
                writer.writerow(["identifiant"])

            count = 0
            for user in qs:
                if reset:
                    new_pw = generate_password(length=length)
                    user.set_password(new_pw)
                    user.save(update_fields=["password"])

                    writer.writerow([user.username, new_pw])

                    if do_print:
                        self.stdout.write(f"{user.username}  |  {new_pw}")
                else:
                    writer.writerow([user.username])
                    if do_print:
                        self.stdout.write(user.username)

                count += 1

        self.stdout.write(self.style.SUCCESS(f"✅ Export terminé: {count} comptes"))
        self.stdout.write(self.style.SUCCESS(f"📄 Fichier créé: {out_path}"))

        if reset:
            self.stdout.write(self.style.WARNING(
                "⚠️ Les anciens mots de passe ne peuvent pas être affichés (hashés par Django). "
                "Le CSV contient les NOUVEAUX mots de passe générés."
            ))