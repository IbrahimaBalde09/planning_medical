from django.db import models
from django.contrib.auth.models import User


# ============================================================
# TABLES EXISTANTES (référencées par Affectation)
# ============================================================

class Jour(models.Model):
    id_jour = models.AutoField(primary_key=True)
    date = models.DateField()

    class Meta:
        db_table = "jour"
        managed = False  # ✅ ne touche pas à la table existante

    def __str__(self):
        return f"{self.date}"


class Poste(models.Model):
    id_poste = models.AutoField(primary_key=True)
    nom = models.CharField(max_length=255)

    # certains postes planifiables ont des horaires et min_personnel
    heure_debut = models.TimeField(null=True, blank=True)
    heure_fin = models.TimeField(null=True, blank=True)
    min_personnel = models.IntegerField(null=True, blank=True)

    class Meta:
        db_table = "poste"
        managed = False  # ✅ ne touche pas à la table existante

    def __str__(self):
        return self.nom


class Medecin(models.Model):
    id_medecin = models.AutoField(primary_key=True)
    nom = models.CharField(max_length=255)
    prenom = models.CharField(max_length=255)
    specialite = models.CharField(max_length=255, null=True, blank=True)
    anciennete = models.IntegerField(null=True, blank=True)

    class Meta:
        db_table = "medecin"
        managed = False  # ✅ ne touche pas à la table existante

    def __str__(self):
        return f"{self.nom} {self.prenom}"


# ============================================================
# TABLE DE LIAISON COMPTE <-> MEDECIN
# ============================================================

class MedecinAccount(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="medecin_account",
    )
    medecin = models.OneToOneField(
        Medecin,
        on_delete=models.CASCADE,
        related_name="account_link",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "scheduler_medecin_account"
        verbose_name = "Compte médecin"
        verbose_name_plural = "Comptes médecins"

    def __str__(self):
        return f"{self.user.username} ↔ {self.medecin}"


# ============================================================
# INDISPONIBILITES
# ============================================================

class Indisponibilite(models.Model):
    TYPE_CHOICES = [
        ("CONGE", "Congé"),
        ("MALADIE", "Maladie"),
        ("FORMATION", "Formation"),
        ("MISSION", "Mission"),
        ("AUTRE", "Autre"),
    ]

    medecin = models.ForeignKey(
        Medecin,
        on_delete=models.CASCADE,
        related_name="indisponibilites",
    )
    date_debut = models.DateField()
    date_fin = models.DateField()
    type_indisponibilite = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default="AUTRE",
    )
    raison = models.CharField(max_length=255, blank=True, default="")
    commentaire = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "scheduler_indisponibilite"
        verbose_name = "Indisponibilité"
        verbose_name_plural = "Indisponibilités"
        ordering = ("-date_debut", "-created_at")

    def __str__(self):
        return f"{self.medecin} indisponible du {self.date_debut} au {self.date_fin}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.date_fin < self.date_debut:
            raise ValidationError("La date de fin doit être supérieure ou égale à la date de début.")

    @property
    def nb_jours(self):
        return (self.date_fin - self.date_debut).days + 1


# ============================================================
# LOGS DE PLANNING
# ============================================================

class PlanningLog(models.Model):
    ACTION_CHOICES = [
        ("AFFECTATION_STATUS", "Changement de statut"),
        ("INDISPO_CREATE", "Création indisponibilité"),
        ("INDISPO_UPDATE", "Modification indisponibilité"),
        ("INDISPO_DELETE", "Suppression indisponibilité"),
        ("AUTO_GENERATE", "Auto-génération"),
    ]

    actor_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="planning_logs",
    )
    medecin = models.ForeignKey(
        Medecin,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="planning_logs",
    )
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    target_type = models.CharField(max_length=50, blank=True, default="")
    target_id = models.IntegerField(null=True, blank=True)
    description = models.TextField()
    before_data = models.JSONField(null=True, blank=True)
    after_data = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "scheduler_planning_log"
        verbose_name = "Log planning"
        verbose_name_plural = "Logs planning"
        ordering = ("-created_at", "-id")

    def __str__(self):
        actor = self.actor_user.username if self.actor_user else "system"
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {actor} - {self.action}"


# ============================================================
# NOTIFICATIONS
# ============================================================

class Notification(models.Model):
    TYPE_CHOICES = [
        ("PLANNING_CHANGE", "Changement de planning"),
        ("INDISPO", "Indisponibilité"),
        ("SYSTEM", "Système"),
    ]

    recipient_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="scheduler_notifications",
    )
    medecin = models.ForeignKey(
        Medecin,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    type_notification = models.CharField(
        max_length=30,
        choices=TYPE_CHOICES,
        default="SYSTEM",
    )
    titre = models.CharField(max_length=255)
    message = models.TextField()
    link = models.CharField(max_length=255, blank=True, default="")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "scheduler_notification"
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"
        ordering = ("-created_at", "-id")

    def __str__(self):
        return f"{self.recipient_user.username} - {self.titre}"


# ============================================================
# PRÉFÉRENCES MÉDECIN (explicites + apprises)
# ============================================================

class MedecinPreference(models.Model):
    """Préférences déclarées par un médecin, complétées par un score
    d'aversion appris implicitement à partir de son historique
    d'indisponibilités (voir planning.ai.preference_model).

    Un score élevé (proche de 1.0) signifie une forte aversion apprise pour
    ce type de créneau, indépendamment de ce que le médecin a explicitement
    déclaré — utile quand un médecin n'a jamais rempli ses préférences mais
    que son historique révèle un motif clair (ex. systématiquement absent
    les week-ends où il est planifié).
    """

    medecin = models.OneToOneField(
        Medecin,
        on_delete=models.CASCADE,
        related_name="preference",
    )

    # Préférences déclarées explicitement (formulaire médecin).
    avoid_night = models.BooleanField(default=False)
    avoid_weekend = models.BooleanField(default=False)
    preferred_days = models.JSONField(default=list, blank=True)  # ex: ["lundi", "mardi"]
    notes = models.TextField(blank=True, default="")

    # Scores d'aversion appris (0.0 = aucune aversion détectée, 1.0 = très forte),
    # recalculés périodiquement par planning.ai.preference_model.update_learned_scores().
    learned_night_aversion = models.FloatField(default=0.0)
    learned_weekend_aversion = models.FloatField(default=0.0)
    learned_confidence = models.FloatField(default=0.0)  # volume d'historique disponible
    learned_updated_at = models.DateTimeField(null=True, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "scheduler_medecin_preference"
        verbose_name = "Préférence médecin"
        verbose_name_plural = "Préférences médecin"

    def __str__(self):
        return f"Préférences de {self.medecin}"

    @property
    def effective_night_aversion(self) -> float:
        """Combine préférence déclarée et aversion apprise (le max des deux,
        pondéré par la confiance de l'apprentissage)."""
        declared = 1.0 if self.avoid_night else 0.0
        return max(declared, self.learned_night_aversion * self.learned_confidence)

    @property
    def effective_weekend_aversion(self) -> float:
        declared = 1.0 if self.avoid_weekend else 0.0
        return max(declared, self.learned_weekend_aversion * self.learned_confidence)


class Affectation(models.Model):
    id_affectation = models.AutoField(primary_key=True)

    id_jour = models.ForeignKey(Jour, on_delete=models.CASCADE, db_column="id_jour")
    id_poste = models.ForeignKey(Poste, on_delete=models.CASCADE, db_column="id_poste")
    id_medecin = models.ForeignKey(Medecin, on_delete=models.CASCADE, db_column="id_medecin")

    heure_debut_effective = models.TimeField(null=True, blank=True)
    heure_fin_effective = models.TimeField(null=True, blank=True)

    statut = models.CharField(max_length=30, null=True, blank=True)

    class Meta:
        db_table = "affectation"
        managed = False  # ✅ table existante en DB
        constraints = [
            models.UniqueConstraint(
                fields=["id_jour", "id_poste", "id_medecin", "heure_debut_effective", "heure_fin_effective"],
                name="uniq_affectation_slot",
            )
        ]

    def __str__(self):
        return (
            f"Affectation(jour={self.id_jour_id}, poste={self.id_poste_id}, medecin={self.id_medecin_id}, "
            f"{self.heure_debut_effective}-{self.heure_fin_effective})"
        )