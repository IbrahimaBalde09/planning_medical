import random

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from planning.models import Medecin, MedecinAccount


PASSWORD_COMMUN = "Medcin2026!"


class Command(BaseCommand):
    help = (
        "Crée les comptes utilisateur des médecins non encore liés à un compte, "
        "avec un login unique au format 2026XXXX."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help=(
                "Nombre maximum de médecins sans compte à traiter. "
                "Par défaut : tous les médecins sans compte."
            ),
        )
        parser.add_argument(
            "--reset-existing",
            action="store_true",
            help=(
                "Réinitialise aussi les comptes déjà existants "
                "(nouveau username + mot de passe commun)."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Affiche ce qui serait créé/modifié sans enregistrer en base.",
        )

    def _generate_unique_username(self, UserModel, current_user=None):
        for _ in range(10000):
            suffixe = f"{random.randint(0, 9999):04d}"
            username = f"2026{suffixe}"

            qs = UserModel.objects.filter(username=username)
            if current_user is not None:
                qs = qs.exclude(pk=current_user.pk)

            if not qs.exists():
                return username

        raise RuntimeError("Impossible de générer un username unique au format 2026XXXX.")

    @transaction.atomic
    def handle(self, *args, **options):
        limit = options.get("limit")
        reset_existing = bool(options.get("reset_existing"))
        dry_run = bool(options.get("dry_run"))

        UserModel = get_user_model()

        medecins = list(Medecin.objects.order_by("id_medecin"))

        if not medecins:
            self.stdout.write(self.style.ERROR("Aucun médecin trouvé."))
            return

        self.stdout.write(self.style.WARNING(f"{len(medecins)} médecin(s) trouvé(s) au total."))
        self.stdout.write(self.style.WARNING("Le compte admin ne sera jamais modifié."))
        self.stdout.write("")

        medecins_sans_compte = []
        medecins_avec_compte = []

        for med in medecins:
            try:
                account = med.account_link
                if account and account.user_id:
                    medecins_avec_compte.append(med)
                else:
                    medecins_sans_compte.append(med)
            except MedecinAccount.DoesNotExist:
                medecins_sans_compte.append(med)

        if reset_existing:
            a_traiter = medecins_sans_compte + medecins_avec_compte
        else:
            a_traiter = medecins_sans_compte

        if limit is not None:
            a_traiter = a_traiter[:limit]

        if not a_traiter:
            self.stdout.write(self.style.SUCCESS(
                "Aucun nouveau compte à créer. Tous les médecins ont déjà un compte."
            ))
            return

        resultats = []
        nb_crees = 0
        nb_mis_a_jour = 0
        nb_ignores = 0

        for med in a_traiter:
            nom = (med.nom or "").strip()
            prenom = (med.prenom or "").strip()
            nom_complet = f"{nom} {prenom}".strip()

            try:
                account = med.account_link
            except MedecinAccount.DoesNotExist:
                account = None

            user = account.user if account and account.user_id else None

            if user is not None and user.username == "admin":
                nb_ignores += 1
                resultats.append({
                    "medecin": nom_complet,
                    "username": "admin",
                    "password": "(inchangé)",
                    "action": "ignoré (admin)",
                })
                continue

            if user is None:
                username = self._generate_unique_username(UserModel)
                action = "créé"
                nb_crees += 1

                if not dry_run:
                    user = UserModel.objects.create_user(
                        username=username,
                        password=PASSWORD_COMMUN,
                    )
            else:
                if not reset_existing:
                    nb_ignores += 1
                    resultats.append({
                        "medecin": nom_complet,
                        "username": user.username,
                        "password": "(inchangé)",
                        "action": "déjà lié",
                    })
                    continue

                username = self._generate_unique_username(UserModel, current_user=user)
                action = "mis à jour"
                nb_mis_a_jour += 1

                if not dry_run:
                    user.username = username
                    user.set_password(PASSWORD_COMMUN)

            if not dry_run:
                user.first_name = prenom
                user.last_name = nom
                user.is_active = True
                user.is_staff = False
                user.is_superuser = False
                user.save()

                if account is None:
                    account = MedecinAccount.objects.create(
                        user=user,
                        medecin=med,
                    )
                else:
                    account.user = user
                    account.medecin = med
                    account.save()

            resultats.append({
                "medecin": nom_complet,
                "username": username,
                "password": PASSWORD_COMMUN,
                "action": action,
            })

        if dry_run:
            transaction.set_rollback(True)
            self.stdout.write(self.style.WARNING("Mode dry-run : aucune modification enregistrée."))
            self.stdout.write("")

        self.stdout.write(self.style.SUCCESS("Résultats :"))
        self.stdout.write("")

        for item in resultats:
            self.stdout.write(
                f"- {item['medecin']} -> {item['username']} / {item['password']} ({item['action']})"
            )

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(
            f"Comptes créés : {nb_crees} | Comptes mis à jour : {nb_mis_a_jour} | Ignorés : {nb_ignores}"
        ))
        self.stdout.write(self.style.SUCCESS("Terminé."))