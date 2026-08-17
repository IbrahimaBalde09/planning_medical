# planning/management/commands/train_schedule_ai.py
from django.core.management.base import BaseCommand

from planning.ai.history_predictor import train_model


class Command(BaseCommand):
    help = "Entraîne le modèle IA robuste de prédiction des créneaux futurs."

    def handle(self, *args, **options):
        self.stdout.write("🚀 Entraînement du modèle IA robuste...")

        try:
            result = train_model()
            metrics = result.get("metrics", {})

            self.stdout.write(self.style.SUCCESS(
                "\n✅ Modèle IA entraîné avec succès.\n"
                f"- Lignes totales : {result['rows']}\n"
                f"- Exemples positifs : {result['positives']}\n"
                f"- Exemples négatifs : {result['negatives']}\n"
                f"- Mode : {metrics.get('mode')}\n"
                f"- Accuracy : {metrics.get('accuracy', 'N/A')}\n"
                f"- ROC AUC : {metrics.get('roc_auc', 'N/A')}\n"
                f"- Fichier modèle : {result['model_path']}\n"
            ))

        except Exception as e:
            self.stderr.write(self.style.ERROR(
                f"\n❌ Erreur pendant l'entraînement IA : {str(e)}\n"
            ))