from datetime import date, time

from django.core.management.base import BaseCommand
from django.db import transaction

from planning.models import Affectation, Jour, Medecin, Poste


AUTO_STATUS = "AUTO_JUIN_FORCE"


SHIFTS = [
    ("Nuit", time(0, 0), time(8, 0)),
    ("Jour", time(8, 0), time(16, 0)),
    ("Soir", time(16, 0), time(0, 0)),
]


class Command(BaseCommand):
    help = "Génère un planning disponible pour juin 2026."

    def get_or_create_jour(self, d):
        jour = Jour.objects.filter(date=d).first()
        if jour:
            return jour
        return Jour.objects.create(date=d)

    def get_poste(self, label, start, end):
        poste = Poste.objects.filter(heure_debut=start, heure_fin=end).first()
        if poste:
            return poste

        poste = Poste.objects.filter(nom__icontains=label).first()
        if poste:
            return poste

        poste = Poste.objects.first()
        if poste:
            return poste

        raise RuntimeError("Aucun poste trouvé. Crée au moins un poste avant de générer juin.")

    @transaction.atomic
    def handle(self, *args, **options):
        year = 2026
        month = 6

        medecins = list(Medecin.objects.all().order_by("id_medecin"))

        if len(medecins) < 3:
            raise RuntimeError("Il faut au moins 3 médecins pour générer le planning.")

        Affectation.objects.filter(
            id_jour__date__year=year,
            id_jour__date__month=month,
        ).delete()

        created = 0
        index = 0

        for day in range(1, 31):
            current_date = date(year, month, day)
            jour = self.get_or_create_jour(current_date)

            used_today = set()

            for label, start, end in SHIFTS:
                poste = self.get_poste(label, start, end)

                selected = None

                for _ in range(len(medecins)):
                    medecin = medecins[index % len(medecins)]
                    index += 1

                    if medecin.id_medecin not in used_today:
                        selected = medecin
                        break

                if selected is None:
                    selected = medecins[index % len(medecins)]
                    index += 1

                used_today.add(selected.id_medecin)

                Affectation.objects.create(
                    id_jour=jour,
                    id_poste=poste,
                    id_medecin=selected,
                    heure_debut_effective=start,
                    heure_fin_effective=end,
                    statut=AUTO_STATUS,
                )

                created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Planning juin 2026 généré avec succès : {created} affectations créées."
            )
        )