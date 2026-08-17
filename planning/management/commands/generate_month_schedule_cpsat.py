"""Génère le planning mensuel via le solveur d'optimisation CP-SAT (OR-Tools).

Alternative au générateur glouton par défaut (generate_month_schedule_specialites) :
toutes les affectations du mois sont décidées simultanément par un vrai
solveur de programmation par contraintes, avec une équité mensuelle
prouvée mathématiquement (écart minimal entre le médecin le plus chargé et
le moins chargé), plutôt qu'approchée par une heuristique jour par jour.

Voir planning/ai/cpsat_optimizer.py pour le détail du modèle et la
comparaison avec le moteur glouton.

Exemple :
    python manage.py generate_month_schedule_cpsat --y 2026 --m 6 --replace all
    python manage.py generate_month_schedule_cpsat --y 2026 --m 6 --dry-run --time-limit 60
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from planning.ai.cpsat_optimizer import build_month_cpsat
from planning.ai.constraint_optimizer import AUTO_STATUSES
from planning.models import Affectation, Jour, Medecin, Poste

CPSAT_STATUS = "AUTO_CPSAT"


class Command(BaseCommand):
    help = (
        "Génère le planning médical via un solveur d'optimisation combinatoire "
        "(OR-Tools CP-SAT) au lieu de l'algorithme glouton par défaut."
    )

    def add_arguments(self, parser):
        parser.add_argument("--y", type=int, required=True)
        parser.add_argument("--m", type=int, required=True)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--replace",
            type=str,
            default="auto_only",
            choices=["none", "auto_only", "all"],
        )
        parser.add_argument(
            "--time-limit",
            type=int,
            default=30,
            help="Temps maximal accordé au solveur, en secondes (défaut : 30).",
        )

    def handle(self, *args, **options):
        year = options["y"]
        month = options["m"]
        dry_run = options["dry_run"]
        replace_mode = options["replace"]
        time_limit = options["time_limit"]

        self.stdout.write("🧮 Résolution CP-SAT en cours (peut prendre jusqu'à "
                           f"{time_limit}s)...")

        try:
            result = build_month_cpsat(
                year=year, month=month, time_limit_seconds=time_limit
            )
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(f"Statut du solveur : {result.status_name}")
        self.stdout.write(f"Temps de résolution : {result.wall_time_seconds:.2f}s")

        if not result.is_feasible:
            raise CommandError(
                "Aucune solution trouvée dans le temps imparti. "
                "Essayez --time-limit plus élevé ou vérifiez les contraintes "
                "(effectifs, indisponibilités)."
            )

        if result.equity_spread_hours is not None:
            self.stdout.write(
                f"Écart d'équité (max - min heures/médecin) : "
                f"{result.equity_spread_hours:.1f}h"
            )

        if result.unmet_min_personnel:
            self.stdout.write(self.style.WARNING(
                f"⚠ {len(result.unmet_min_personnel)} créneau(x) sous l'effectif "
                "minimum requis (voir détail avec --dry-run)."
            ))
            if dry_run:
                for poste_nom, day, shortfall in result.unmet_min_personnel[:20]:
                    self.stdout.write(f"  - {poste_nom} le {day} : {shortfall} manquant(s)")

        self.stdout.write(f"{len(result.assignments)} affectation(s) calculée(s).")

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry-run : rien n'a été écrit en base."))
            return

        self._write_assignments(result.assignments, year, month, replace_mode)
        self.stdout.write(self.style.SUCCESS(
            f"✅ Planning CP-SAT écrit en base pour {month:02d}/{year}."
        ))

    @transaction.atomic
    def _write_assignments(self, assignments, year, month, replace_mode):
        if not assignments:
            return

        days = sorted({day for _, _, day in assignments})
        first, last = days[0], days[-1]

        if replace_mode != "none":
            qs = Affectation.objects.filter(id_jour__date__gte=first, id_jour__date__lte=last)
            if replace_mode == "all":
                qs.delete()
            elif replace_mode == "auto_only":
                qs.filter(statut__in=AUTO_STATUSES | {CPSAT_STATUS}).delete()

        jour_cache: dict = {}
        poste_cache = {p.id_poste: p for p in Poste.objects.all()}

        for medecin_id, poste_id, day in assignments:
            if day not in jour_cache:
                jour_cache[day], _ = Jour.objects.get_or_create(date=day)
            jour = jour_cache[day]
            poste = poste_cache[poste_id]

            obj, created = Affectation.objects.get_or_create(
                id_jour=jour,
                id_poste=poste,
                id_medecin_id=medecin_id,
                heure_debut_effective=poste.heure_debut,
                heure_fin_effective=poste.heure_fin,
                defaults={"statut": CPSAT_STATUS},
            )

            if not created and (obj.statut or "") in (AUTO_STATUSES | {CPSAT_STATUS}):
                obj.statut = CPSAT_STATUS
                obj.save(update_fields=["statut"])
