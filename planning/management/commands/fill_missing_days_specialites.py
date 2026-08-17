import calendar
import datetime as dt

from django.core.management.base import BaseCommand

from planning.models import Jour


class Command(BaseCommand):
    help = "Crée les jours manquants pour un mois donné."

    def add_arguments(self, parser):
        parser.add_argument("--y", type=int, required=True)
        parser.add_argument("--m", type=int, required=True)

    def handle(self, *args, **options):
        y = options["y"]
        m = options["m"]

        nb_days = calendar.monthrange(y, m)[1]
        created = 0

        for day in range(1, nb_days + 1):
            d = dt.date(y, m, day)
            _, was_created = Jour.objects.get_or_create(date=d)
            if was_created:
                created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"✅ Jours créés pour {m:02d}/{y} : {created}"
            )
        )