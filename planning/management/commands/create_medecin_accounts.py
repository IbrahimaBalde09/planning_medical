from django.core.management.base import BaseCommand
from django.contrib.auth.models import User

from scheduler.models import Medecin, MedecinAccount


class Command(BaseCommand):
    help = "Crée un compte Django pour chaque médecin et le lie via MedecinAccount."

    def add_arguments(self, parser):
        parser.add_argument(
            "--default-password",
            default="Medecin2026!",
            help="Mot de passe par défaut pour les comptes médecins.",
        )
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Réinitialise aussi le mot de passe si le compte existe déjà.",
        )
        parser.add_argument(
            "--create-admin",
            action="store_true",
            help="Crée aussi un compte admin si absent.",
        )
        parser.add_argument(
            "--admin-username",
            default="admin",
            help="Nom du compte admin à créer.",
        )
        parser.add_argument(
            "--admin-password",
            default="Admin2026!",
            help="Mot de passe du compte admin à créer.",
        )

    def handle(self, *args, **options):
        default_password = options["default_password"]
        reset_passwords = options["reset_passwords"]
        create_admin = options["create_admin"]
        admin_username = options["admin_username"]
        admin_password = options["admin_password"]

        created_count = 0
        linked_count = 0

        for med in Medecin.objects.all().order_by("id_medecin"):
            username = f"2026{med.id_medecin:04d}"

            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": med.prenom or "",
                    "last_name": med.nom or "",
                    "is_staff": False,
                    "is_superuser": False,
                    "is_active": True,
                },
            )

            if created:
                user.set_password(default_password)
                user.save()
                created_count += 1
            elif reset_passwords:
                user.set_password(default_password)
                user.first_name = med.prenom or user.first_name
                user.last_name = med.nom or user.last_name
                user.save()

            _, linked = MedecinAccount.objects.get_or_create(
                user=user,
                defaults={"medecin": med},
            )

            if not linked:
                account = MedecinAccount.objects.get(user=user)
                if account.medecin_id != med.id_medecin:
                    account.medecin = med
                    account.save(update_fields=["medecin"])

            linked_count += 1
            self.stdout.write(
                self.style.SUCCESS(
                    f"{username} -> {med.nom} {med.prenom} / {default_password}"
                )
            )

        if create_admin:
            admin_user, admin_created = User.objects.get_or_create(
                username=admin_username,
                defaults={
                    "is_staff": True,
                    "is_superuser": True,
                    "is_active": True,
                    "first_name": "Super",
                    "last_name": "Admin",
                },
            )
            admin_user.is_staff = True
            admin_user.is_superuser = True
            admin_user.set_password(admin_password)
            admin_user.save()

            if admin_created:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Admin créé -> {admin_username} / {admin_password}"
                    )
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f"Admin mis à jour -> {admin_username} / {admin_password}"
                    )
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Terminé : {created_count} compte(s) créé(s), {linked_count} liaison(s) médecin-compte."
            )
        )