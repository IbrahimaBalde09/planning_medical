from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import IntegrityError, transaction

from planning.models import Affectation, Indisponibilite, Jour, Medecin, Poste


class Command(BaseCommand):
    help = "Génère rapidement le planning du mois prochain, automatiquement le 15 du mois."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--no-ai", action="store_true")

    def _next_month(self):
        today = date.today()
        if today.month == 12:
            return today.year + 1, 1
        return today.year, today.month + 1

    def _month_bounds(self, year, month):
        start = date(year, month, 1)
        end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        return start, end

    def _ensure_days(self, year, month):
        start, end = self._month_bounds(year, month)
        current = start

        while current < end:
            Jour.objects.get_or_create(date=current)
            current += timedelta(days=1)

    def _is_unavailable(self, medecin, current_date):
        return Indisponibilite.objects.filter(
            medecin=medecin,
            is_active=True,
            date_debut__lte=current_date,
            date_fin__gte=current_date,
        ).exists()

    def _already_exists(self, jour, poste, medecin):
        return Affectation.objects.filter(
            id_jour=jour,
            id_poste=poste,
            id_medecin=medecin,
            heure_debut_effective=poste.heure_debut,
            heure_fin_effective=poste.heure_fin,
        ).exists()

    def _speciality_score(self, medecin, poste):
        specialite = (medecin.specialite or "").lower()
        poste_nom = (poste.nom or "").lower()

        rules = {
            "bloc": ["chirurgien", "anesthésiste", "anesthesiste"],
            "opératoire": ["chirurgien", "anesthésiste", "anesthesiste"],
            "operatoire": ["chirurgien", "anesthésiste", "anesthesiste"],
            "urgence": ["urgentiste", "réanimateur", "reanimateur", "traumatologue", "cardiologue"],
            "nuit": ["urgentiste", "réanimateur", "reanimateur", "généraliste", "generaliste"],
            "soins intensifs": ["réanimateur", "reanimateur", "anesthésiste", "anesthesiste"],
            "pédiatrie": ["pédiatre", "pediatre"],
            "pediatrie": ["pédiatre", "pediatre"],
        }

        for key, accepted_specs in rules.items():
            if key in poste_nom:
                return 100 if any(spec in specialite for spec in accepted_specs) else 20

        return 70

    @transaction.atomic
    def handle(self, *args, **options):
        today = date.today()

        if today.day != 15 and not options["force"]:
            self.stdout.write(
                self.style.WARNING(
                    "Aujourd'hui n'est pas le 15. Aucune génération automatique lancée."
                )
            )
            return

        year, month = self._next_month()
        start, end = self._month_bounds(year, month)

        self.stdout.write(
            self.style.NOTICE(
                f"Génération automatique du planning pour {month:02d}/{year}..."
            )
        )

        self._ensure_days(year, month)

        Affectation.objects.filter(
            id_jour__date__gte=start,
            id_jour__date__lt=end,
        ).delete()

        jours = list(Jour.objects.filter(date__gte=start, date__lt=end).order_by("date"))
        postes = list(
            Poste.objects.filter(
                heure_debut__isnull=False,
                heure_fin__isnull=False,
            ).order_by("nom")
        )
        medecins = list(Medecin.objects.all().order_by("nom", "prenom"))

        if not postes:
            self.stdout.write(self.style.ERROR("Aucun poste avec horaires trouvé."))
            return

        if not medecins:
            self.stdout.write(self.style.ERROR("Aucun médecin trouvé."))
            return

        created = 0
        skipped = 0
        load = {med.id_medecin: 0 for med in medecins}

        for jour in jours:
            used_today = set()

            for poste in postes:
                besoin = int(poste.min_personnel or 1)

                for _ in range(besoin):
                    candidates = []

                    for medecin in medecins:
                        if medecin.id_medecin in used_today:
                            continue

                        if self._is_unavailable(medecin, jour.date):
                            continue

                        if self._already_exists(jour, poste, medecin):
                            continue

                        score = self._speciality_score(medecin, poste) - load[medecin.id_medecin]
                        candidates.append((score, medecin))

                    if not candidates:
                        skipped += 1
                        continue

                    candidates.sort(key=lambda row: (-row[0], row[1].nom, row[1].prenom))
                    selected = candidates[0][1]

                    try:
                        Affectation.objects.create(
                            id_jour=jour,
                            id_poste=poste,
                            id_medecin=selected,
                            heure_debut_effective=poste.heure_debut,
                            heure_fin_effective=poste.heure_fin,
                            statut="AUTO",
                        )
                        used_today.add(selected.id_medecin)
                        load[selected.id_medecin] += 1
                        created += 1

                    except IntegrityError:
                        skipped += 1
                        continue

        self.stdout.write(
            self.style.SUCCESS(
                f"Planning disponible pour {month:02d}/{year}. "
                f"{created} affectation(s) créées, {skipped} créneau(x) non couvert(s)."
            )
        )