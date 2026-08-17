from django.core.management.base import BaseCommand
from django.db import transaction

from planning.models import Medecin


NOUVEAUX_MEDECINS = [
    {"nom": "Lambert", "prenom": "Sarah", "specialite": "Cardiologue", "anciennete": 9},
    {"nom": "Bonnet", "prenom": "Yanis", "specialite": "Réanimateur", "anciennete": 7},
    {"nom": "Francois", "prenom": "Nora", "specialite": "Pneumologue", "anciennete": 11},
    {"nom": "Martinez", "prenom": "Rayan", "specialite": "Neurologue", "anciennete": 6},
    {"nom": "Legrand", "prenom": "Eva", "specialite": "Traumatologue", "anciennete": 13},
    {"nom": "Perrin", "prenom": "Adam", "specialite": "Chirurgien orthopédique", "anciennete": 8},
    {"nom": "Garcia", "prenom": "Lina", "specialite": "Chirurgien viscéral", "anciennete": 10},
    {"nom": "Faure", "prenom": "Mehdi", "specialite": "Anesthésiste-réanimateur", "anciennete": 12},
    {"nom": "Mercier", "prenom": "Salome", "specialite": "Pédiatre", "anciennete": 5},
    {"nom": "Henry", "prenom": "Ilyes", "specialite": "Infectiologue", "anciennete": 14},
    {"nom": "Renaud", "prenom": "Inaya", "specialite": "Radiologue", "anciennete": 9},
    {"nom": "Garnier", "prenom": "Noah", "specialite": "Oncologue", "anciennete": 15},
    {"nom": "Marchand", "prenom": "Aya", "specialite": "Gastro-entérologue", "anciennete": 7},
    {"nom": "Bailly", "prenom": "Sofiane", "specialite": "Urologue", "anciennete": 10},
    {"nom": "Moulin", "prenom": "Jade", "specialite": "Néphrologue", "anciennete": 4},
    {"nom": "Philippe", "prenom": "Milo", "specialite": "Dermatologue", "anciennete": 6},
    {"nom": "Barbier", "prenom": "Louna", "specialite": "ORL", "anciennete": 8},
    {"nom": "Arnaud", "prenom": "Kylian", "specialite": "Endocrinologue", "anciennete": 9},
    {"nom": "Colin", "prenom": "Zoé", "specialite": "Médecin généraliste", "anciennete": 3},
    {"nom": "Guillot", "prenom": "Nassim", "specialite": "Rhumatologue", "anciennete": 12},
]


class Command(BaseCommand):
    help = "Ajoute automatiquement des médecins pour atteindre 40 au total."

    def add_arguments(self, parser):
        parser.add_argument(
            "--target",
            type=int,
            default=40,
            help="Nombre total de médecins souhaité (par défaut: 40).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Affiche ce qui serait ajouté sans écrire en base.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        target = int(options["target"])
        dry_run = bool(options["dry_run"])

        existants = list(Medecin.objects.all().order_by("id_medecin"))
        total_actuel = len(existants)

        if total_actuel >= target:
            self.stdout.write(
                self.style.WARNING(
                    f"Il y a déjà {total_actuel} médecin(s). Aucun ajout nécessaire pour atteindre {target}."
                )
            )
            return

        a_ajouter = target - total_actuel
        catalogue = NOUVEAUX_MEDECINS[:a_ajouter]

        if len(catalogue) < a_ajouter:
            self.stdout.write(
                self.style.ERROR(
                    f"Catalogue insuffisant: {len(catalogue)} disponible(s) pour {a_ajouter} création(s)."
                )
            )
            return

        deja_presents = {
            ((m.nom or "").strip().lower(), (m.prenom or "").strip().lower())
            for m in existants
        }

        creees = []
        for item in catalogue:
            cle = (item["nom"].strip().lower(), item["prenom"].strip().lower())
            if cle in deja_presents:
                self.stdout.write(
                    self.style.WARNING(
                        f"Doublon ignoré: {item['nom']} {item['prenom']}"
                    )
                )
                continue

            if dry_run:
                creees.append(item)
                continue

            med = Medecin.objects.create(
                nom=item["nom"],
                prenom=item["prenom"],
                specialite=item["specialite"],
                anciennete=item["anciennete"],
            )
            creees.append(
                {
                    "id_medecin": med.id_medecin,
                    **item,
                }
            )
            deja_presents.add(cle)

        if dry_run:
            self.stdout.write(self.style.WARNING("Mode dry-run : aucune insertion effectuée."))
        else:
            self.stdout.write(self.style.SUCCESS(f"{len(creees)} médecin(s) ajouté(s)."))

        for item in creees:
            med_id = item.get("id_medecin", "N/A")
            self.stdout.write(
                f"- [{med_id}] Dr {item['nom']} {item['prenom']} | {item['specialite']} | {item['anciennete']} an(s)"
            )

        total_final = total_actuel + len(creees)
        self.stdout.write(self.style.SUCCESS(f"Total final visé/obtenu : {total_final} médecin(s)."))