from django.core.management.base import BaseCommand
from planning.models import Medecin
from planning.ai.constraint_optimizer import ConstraintOptimizer


class Command(BaseCommand):
    help = "Diagnostic des contraintes bloquant une journée"

    def add_arguments(self, parser):
        parser.add_argument("--date", type=str, required=True)

    def handle(self, *args, **options):
        date_str = options["date"]

        optimizer = ConstraintOptimizer(
            use_ai=False
        )

        med_ids = list(
            Medecin.objects.values_list(
                "id_medecin",
                flat=True
            )
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"\nDiagnostic du {date_str}\n"
            )
        )

        self.stdout.write(
            f"Nombre médecins disponibles : {len(med_ids)}"
        )

        for med_id in med_ids:
            try:
                med = optimizer._get_medecin(med_id)

                self.stdout.write(
                    f"""
Médecin: {med.nom} {med.prenom}
Spécialité: {med.specialite}
Évite nuit: {optimizer._doctor_avoid_night(med_id)}
Évite weekend: {optimizer._doctor_avoid_weekend(med_id)}
"""
                )

            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(
                        str(e)
                    )
                )