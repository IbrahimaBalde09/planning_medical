from django.contrib import admin

from .models import (
    Affectation,
    Indisponibilite,
    Jour,
    Medecin,
    MedecinAccount,
    Notification,
    PlanningLog,
    Poste,
)


@admin.register(Medecin)
class MedecinAdmin(admin.ModelAdmin):
    list_display = ("id_medecin", "nom", "prenom", "specialite", "anciennete")
    search_fields = ("nom", "prenom", "specialite")
    ordering = ("nom", "prenom")


@admin.register(MedecinAccount)
class MedecinAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "medecin")
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "medecin__nom",
        "medecin__prenom",
    )


@admin.register(Jour)
class JourAdmin(admin.ModelAdmin):
    list_display = ("id_jour", "date")
    ordering = ("date",)


@admin.register(Poste)
class PosteAdmin(admin.ModelAdmin):
    list_display = ("id_poste", "nom")
    search_fields = ("nom",)
    ordering = ("nom",)


@admin.register(Affectation)
class AffectationAdmin(admin.ModelAdmin):
    list_display = (
        "id_affectation",
        "id_jour",
        "id_poste",
        "id_medecin",
        "heure_debut_effective",
        "heure_fin_effective",
        "statut",
    )
    list_filter = ("statut", "id_poste", "id_medecin")
    search_fields = (
        "id_medecin__nom",
        "id_medecin__prenom",
        "id_poste__nom",
    )


@admin.register(Indisponibilite)
class IndisponibiliteAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "medecin",
        "date_debut",
        "date_fin",
        "type_indisponibilite",
        "raison",
        "is_active",
    )
    list_filter = (
        "type_indisponibilite",
        "is_active",
        "date_debut",
        "date_fin",
    )
    search_fields = (
        "medecin__nom",
        "medecin__prenom",
        "raison",
        "commentaire",
    )


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "recipient_user",
        "medecin",
        "titre",
        "type_notification",
        "is_read",
        "created_at",
    )
    list_filter = ("type_notification", "is_read", "created_at")
    search_fields = (
        "recipient_user__username",
        "medecin__nom",
        "medecin__prenom",
        "titre",
        "message",
    )


@admin.register(PlanningLog)
class PlanningLogAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "action",
        "actor_user",
        "medecin",
        "target_type",
        "target_id",
        "created_at",
    )
    list_filter = ("action", "target_type", "created_at")
    search_fields = (
        "action",
        "description",
        "actor_user__username",
        "medecin__nom",
        "medecin__prenom",
    )