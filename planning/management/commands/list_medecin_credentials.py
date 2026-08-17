from django.core.management.base import BaseCommand
from planning.models import Medecin, MedecinAccount


PASSWORD_COMMUN = "Medcin2026!"


class Command(BaseCommand):
    help = "Affiche la liste des identifiants des médecins avec leur id_medecin, username et mot de passe initial commun."

    def handle(self, *args, **options):
        medecins = Medecin.objects.order_by("id_medecin")

        if not medecins.exists():
            self.stdout.write(self.style.ERROR("Aucun médecin trouvé."))
            return

        self.stdout.write(self.style.SUCCESS("Liste des comptes médecins :"))
        self.stdout.write("")

        total = 0
        sans_compte = 0

        for med in medecins:
            total += 1
            try:
                account = med.account_link
                user = account.user if account else None
            except MedecinAccount.DoesNotExist:
                account = None
                user = None

            if user is None:
                sans_compte += 1
                self.stdout.write(
                    f"ID médecin: {med.id_medecin} | "
                    f"Nom: {med.nom} {med.prenom} | "
                    f"Username: (aucun compte) | "
                    f"Mot de passe: (aucun compte)"
                )
            else:
                self.stdout.write(
                    f"ID médecin: {med.id_medecin} | "
                    f"Nom: {med.nom} {med.prenom} | "
                    f"Username: {user.username} | "
                    f"Mot de passe initial: {PASSWORD_COMMUN}"
                )

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(f"Total médecins: {total}"))
        self.stdout.write(self.style.WARNING(f"Sans compte: {sans_compte}"))
        self.stdout.write(
            self.style.WARNING(
                "Attention: Django ne permet pas d'afficher le vrai mot de passe enregistré, seulement le mot de passe initial connu."
            )
        )